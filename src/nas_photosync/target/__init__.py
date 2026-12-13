"""
目标后端模块

为账本同步和照片上传提供统一的目标访问抽象：

- ``SSHBackend``：通过 SSH/SFTP 访问 NAS
- ``LocalBackend``：把本地目录当作目标根，供测试使用

所有目标路径都使用 POSIX 风格字符串。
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
from typing import Protocol

logger = logging.getLogger(__name__)

# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"

# 照片根目录下的内部临时文件目录；对账、审计和导入必须跳过
TEMP_DIR_NAME = ".temp"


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
class RemoteFile:
    """远程文件信息"""

    path: str
    """相对于 ``list_files`` 所给目录的路径"""

    size: int
    """文件大小（字节）"""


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


class RemoteBackend(Protocol):
    """远程后端协议"""

    def ensure_dir(self, remote_dir: str) -> None:
        """确保远程目录存在"""

    def list_files(self, remote_dir: str, suffix: str = "") -> list[RemoteFile]:
        """列出目录下的文件（路径相对 remote_dir）"""

    def read_text(self, remote_path: str) -> str:
        """读取远程文本文件"""

    def write_text_atomic(self, remote_path: str, content: str) -> None:
        """原子写入远程文本文件（临时文件 + rename）"""

    def delete_file(self, remote_path: str) -> None:
        """删除远程文件"""

    def exists(self, remote_path: str) -> bool:
        """判断远程路径是否存在"""

    def run_shell(self, command: str, timeout: int = 60) -> str:
        """在远程执行 shell 命令并返回 stdout"""

    def hash_files(
        self,
        remote_dir: str,
        nice: int | None = None,
        ionice_class: int | None = None,
    ) -> dict[str, str]:
        """计算目录下所有文件的 SHA-256，返回相对路径 -> 哈希"""


class SSHBackend:
    """通过 SSH 访问 NAS 的远程后端"""

    def __init__(self, config: SSHConfig) -> None:
        """保存 SSH 连接参数"""
        self.config = config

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
        command += " -printf '%P\\t%s\\n'"

        result = self._run(command)
        files: list[RemoteFile] = []
        for line in result.stdout.splitlines():
            if not line:
                continue
            path, _, size_text = line.partition("\t")
            if not path:
                continue
            try:
                size = int(size_text)
            except ValueError:
                size = 0
            files.append(RemoteFile(path=path, size=size))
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


class LocalBackend:
    """把本地目录当作远程根的后端，主要用于测试

    绝对远程路径会被映射到 ``root`` 下：``/ledger/a.jsonl``
    对应 ``<root>/ledger/a.jsonl``。
    """

    def __init__(self, root: str | Path) -> None:
        """保存本地根目录并确保其存在"""
        self.root = Path(root).expanduser()
        self.root.mkdir(parents=True, exist_ok=True)

    def _local_path(self, remote_path: str) -> Path:
        """把远程绝对路径映射到本地根目录下"""
        return self.root / str(remote_path).lstrip("/")

    def ensure_dir(self, remote_dir: str) -> None:
        """确保本地映射目录存在"""
        self._local_path(remote_dir).mkdir(parents=True, exist_ok=True)

    def list_files(self, remote_dir: str, suffix: str = "") -> list[RemoteFile]:
        """列出本地映射目录下的文件，跳过内部 ``.temp`` 目录"""
        base = self._local_path(remote_dir)
        if not base.exists():
            return []
        pattern = f"*{suffix}" if suffix else "*"
        files: list[RemoteFile] = []
        for path in sorted(base.rglob(pattern)):
            if not path.is_file():
                continue
            relative = path.relative_to(base)
            if relative.parts and relative.parts[0] == TEMP_DIR_NAME:
                continue
            files.append(
                RemoteFile(
                    path=relative.as_posix(),
                    size=path.stat().st_size,
                )
            )
        return files

    def read_text(self, remote_path: str) -> str:
        """读取本地映射文件"""
        return self._local_path(remote_path).read_text(encoding="utf-8")

    def write_text_atomic(self, remote_path: str, content: str) -> None:
        """原子写入本地映射文件"""
        path = self._local_path(remote_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}")
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, path)

    def delete_file(self, remote_path: str) -> None:
        """删除本地映射文件"""
        self._local_path(remote_path).unlink(missing_ok=True)

    def exists(self, remote_path: str) -> bool:
        """判断本地映射路径是否存在"""
        return self._local_path(remote_path).exists()

    def run_shell(self, command: str, timeout: int = 60) -> str:
        """在本地执行 shell 命令（测试用）"""
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"Local command failed ({result.returncode}): {command}\n"
                f"{result.stderr}"
            )
        return result.stdout

    def hash_files(
        self,
        remote_dir: str,
        nice: int | None = None,
        ionice_class: int | None = None,
    ) -> dict[str, str]:
        """计算本地映射目录下所有文件的 SHA-256（忽略 nice/ionice）"""
        import hashlib

        base = self._local_path(remote_dir)
        hashes: dict[str, str] = {}
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(base)
            if relative.parts and relative.parts[0] == TEMP_DIR_NAME:
                continue
            digest = hashlib.sha256()
            with open(path, "rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            hashes[relative.as_posix()] = digest.hexdigest()
        return hashes
