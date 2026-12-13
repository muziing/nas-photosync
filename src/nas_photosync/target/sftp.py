"""
SSH/SFTP 目标后端

把 NAS 的 SSH 连接参数与文件操作封装在 ``SSHBackend`` 中：

- 使用 OpenSSH 的 ``ssh`` / ``scp`` / ``sftp``，不要求 NAS 安装 Python；
- 所有远端路径使用 POSIX 风格字符串；
- 默认校验主机密钥，不在自动化流程中关闭 ``StrictHostKeyChecking``。

上传器仍然复用本模块的 ``SSHConfig`` 构造命令；后续会把传输原语也收敛到
这里，使 ``target/uploader.py`` 与具体协议解耦。
"""

from __future__ import annotations

import logging
import os
import posixpath
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from nas_photosync.target.contracts import (
    TEMP_DIR_NAME,
    RemoteFile,
    TargetCapabilities,
)

logger = logging.getLogger(__name__)

# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"


def _default_control_path() -> str:
    """
    计算 SSH 连接复用的控制套接字路径

    使用跨平台临时目录，避免在非 Linux 系统上硬编码 ``/tmp``。
    Windows 不会使用该路径（连接复用已禁用）。

    Returns:
        形如 ``<临时目录>/nas-photosync-ssh-%r@%h:%p`` 的字符串
    """
    return str(Path(tempfile.gettempdir()) / "nas-photosync-ssh-%r@%h:%p")


@dataclass(frozen=True)
class SSHConfig:
    """SSH 连接配置

    默认使用固定 known_hosts，不再关闭主机密钥校验。
    """

    host: str
    port: int
    username: str
    key_path: str
    known_hosts: str = "~/.ssh/known_hosts"
    strict_host_key_checking: bool = True
    batch_mode: bool = True
    connect_timeout: int = 10
    control_path: str = field(default_factory=_default_control_path)
    control_persist: int = 60

    @property
    def target(self) -> str:
        """SSH 目标字符串，例如 ``user@host``"""
        return f"{self.username}@{self.host}"

    @property
    def known_hosts_path(self) -> Path:
        """展开后的 known_hosts 路径"""
        return Path(self.known_hosts).expanduser()

    def _common_options(self) -> list[str]:
        """ssh/scp/sftp 共用的连接选项"""
        options = [
            "-o",
            f"ConnectTimeout={self.connect_timeout}",
            "-o",
            f"UserKnownHostsFile={self.known_hosts_path}",
            "-o",
            "StrictHostKeyChecking="
            + ("yes" if self.strict_host_key_checking else "no"),
            # 大文件传输可能持续数小时；保活用于尽快发现链路假死，避免等到
            # 单文件超时才失败。60 秒无响应即认为连接已失效。
            "-o",
            "ServerAliveInterval=15",
            "-o",
            "ServerAliveCountMax=4",
        ]
        # Windows 上的 OpenSSH 对 ControlMaster/ControlPath 支持不稳定，
        # 且盘符路径与套接字路径容易产生歧义，因此只在 POSIX 平台启用连接复用。
        if not IS_WINDOWS:
            options.extend(
                [
                    "-o",
                    "ControlMaster=auto",
                    "-o",
                    f"ControlPath={self.control_path}",
                    "-o",
                    f"ControlPersist={self.control_persist}",
                ]
            )
        if self.batch_mode:
            options.extend(["-o", "BatchMode=yes"])
        return options

    def ssh_base_cmd(self) -> list[str]:
        """构建 SSH 基础命令"""
        return [
            "ssh",
            "-p",
            str(self.port),
            "-i",
            str(Path(self.key_path).expanduser()),
            *self._common_options(),
            self.target,
        ]

    def scp_base_cmd(self) -> list[str]:
        """构建 SCP 基础命令"""
        return [
            "scp",
            "-P",
            str(self.port),
            "-i",
            str(Path(self.key_path).expanduser()),
            *self._common_options(),
        ]

    def sftp_base_cmd(self) -> list[str]:
        """构建 SFTP 基础命令"""
        return [
            "sftp",
            "-P",
            str(self.port),
            "-i",
            str(Path(self.key_path).expanduser()),
            *self._common_options(),
        ]

    def check_known_host(self) -> bool:
        """检查 known_hosts 中是否存在当前主机密钥

        Returns:
            True 表示存在，False 表示缺失（或被禁用校验）
        """
        if not self.strict_host_key_checking:
            return True

        # OpenSSH 对默认端口 22 使用纯主机名记录，只有非默认端口才使用
        # ``[host]:port`` 形式；这里必须与 known_hosts 的实际写法一致。
        host_key = self.host if self.port == 22 else f"[{self.host}]:{self.port}"
        try:
            result = subprocess.run(
                [
                    "ssh-keygen",
                    "-F",
                    host_key,
                    "-f",
                    str(self.known_hosts_path),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
        except FileNotFoundError:
            # ssh-keygen 通常随 OpenSSH Client 一起安装；此处给出可操作提示，
            # 而不是笼统的“检查失败”。
            logger.error(
                "ssh-keygen not found; cannot verify known_hosts. Install the "
                "OpenSSH Client (on Windows: Settings → Apps → Optional features). "
                "Target host: %s",
                host_key,
            )
            return False
        except Exception as exc:  # pragma: no cover - 防御性分支
            logger.warning("Failed to check known_hosts: %s", exc)
            return False

        return result.returncode == 0 and bool(result.stdout.strip())


class SSHBackend:
    """通过 SSH 访问 NAS 的目标后端"""

    def __init__(self, config: SSHConfig) -> None:
        """保存 SSH 连接参数"""
        self.config = config

    @property
    def capabilities(self) -> TargetCapabilities:
        """SSH/SFTP 后端能力声明"""
        return TargetCapabilities(
            atomic_no_overwrite=True,
            atomic_replace=True,
            remote_hash=True,
            remote_fsync=True,
            recursive_list=True,
            mtime=True,
            remote_shell=True,
            case_sensitive=True,
        )

    def _run(
        self,
        command: str,
        *,
        timeout: int = 60,
        input_text: str | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        """执行远程 shell 命令"""
        result = subprocess.run(
            self.config.ssh_base_cmd() + [command],
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if check and result.returncode != 0:
            stderr = (result.stderr or "").strip()
            raise RuntimeError(
                f"Remote command failed ({result.returncode}): {command}\n{stderr}"
            )
        return result

    def run_shell(self, command: str, timeout: int = 60) -> str:
        """在远程执行 shell 命令并返回 stdout"""
        return self._run(command, timeout=timeout).stdout

    def ensure_dir(self, remote_dir: str) -> None:
        """确保远程目录存在"""
        self._run(f"mkdir -p {shlex.quote(remote_dir)}")

    def list_files(self, remote_dir: str, suffix: str = "") -> list[RemoteFile]:
        """列出目录下递归的文件，跳过内部 ``.temp`` 目录"""
        root = posixpath.normpath(remote_dir)
        temp_dir = posixpath.join(root, TEMP_DIR_NAME)
        command = (
            f"find {shlex.quote(root)} -path {shlex.quote(temp_dir)} -prune -o -type f"
        )
        if suffix:
            command += f" -name {shlex.quote('*' + suffix)}"
        command += " -printf '%P\\t%s\\t%T@\\n'"

        result = self._run(command)
        files: list[RemoteFile] = []
        for line in result.stdout.splitlines():
            if not line:
                continue
            parts = line.split("\t")
            if not parts[0]:
                continue
            try:
                size = int(parts[1]) if len(parts) > 1 else 0
            except ValueError:
                size = 0
            mtime: float | None = None
            if len(parts) > 2:
                try:
                    mtime = float(parts[2])
                except ValueError:
                    mtime = None
            files.append(RemoteFile(path=parts[0], size=size, mtime=mtime))
        return files

    def read_text(self, remote_path: str) -> str:
        """读取远程文本文件"""
        return self._run(f"cat -- {shlex.quote(remote_path)}").stdout

    def write_text_atomic(self, remote_path: str, content: str) -> None:
        """原子写入远程文本文件"""
        parent = posixpath.dirname(remote_path)
        if parent:
            self.ensure_dir(parent)

        tmp_path = f"{remote_path}.tmp.{os.getpid()}"
        self._run(
            f"cat > {shlex.quote(tmp_path)}",
            input_text=content,
        )
        self._run(f"mv -f {shlex.quote(tmp_path)} {shlex.quote(remote_path)}")

    def delete_file(self, remote_path: str) -> None:
        """删除远程文件"""
        self._run(f"rm -f {shlex.quote(remote_path)}")

    def exists(self, remote_path: str) -> bool:
        """判断远程路径是否存在"""
        result = self._run(
            f"test -e {shlex.quote(remote_path)}",
            check=False,
        )
        return result.returncode == 0

    def hash_files(
        self,
        remote_dir: str,
        nice: int | None = None,
        ionice_class: int | None = None,
    ) -> dict[str, str]:
        """在 NAS 本地计算 SHA-256，避免把照片拉回本地

        使用 ``sha256sum -z``，以 NUL 分隔，兼容包含空格/中文的文件名。
        """
        prefix = ""
        if ionice_class is not None:
            prefix += f"ionice -c {int(ionice_class)} "
        if nice is not None:
            prefix += f"nice -n {int(nice)} "
        root = posixpath.normpath(remote_dir)
        temp_dir = posixpath.join(root, TEMP_DIR_NAME)
        command = (
            prefix + f"find {shlex.quote(root)} -path {shlex.quote(temp_dir)} "
            f"-prune -o -type f -exec sha256sum -z {{}} +"
        )
        result = self._run(command, timeout=3600)
        hashes: dict[str, str] = {}
        for entry in result.stdout.split("\0"):
            entry = entry.strip("\n")
            if not entry:
                continue
            hash_value, separator, path = entry.partition("  ")
            if not separator:
                continue
            relative = posixpath.relpath(path, remote_dir)
            hashes[relative] = hash_value.strip()
        return hashes
