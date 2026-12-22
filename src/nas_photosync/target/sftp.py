"""
SSH/SFTP 目标后端

把 NAS 的 SSH 连接参数与文件操作封装在 ``SSHBackend`` 中：

- 使用 OpenSSH 的 ``ssh`` / ``sftp``，不要求 NAS 安装 Python；文件上传统一走
  ``sftp put`` 批处理（不再用 ``scp``），避免旧版 OpenSSH 把远端路径交给远端
  shell 解释；
- 所有远端路径使用 POSIX 风格字符串；SFTP 批处理参数拒绝控制字符、双引号、
  反斜杠、通配符与 ``..`` 段，并用双引号安全引用；
- 始终校验主机密钥并启用 ``BatchMode=yes``，构造配置时拒绝关闭
  ``StrictHostKeyChecking`` 或交互式提示。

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
import threading
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO

from nas_photosync.core.filenames import contains_control_character
from nas_photosync.core.fsutil import ensure_private_dir, open_regular_file
from nas_photosync.target.contracts import (
    TEMP_DIR_NAME,
    RemoteFile,
    TargetCapabilities,
    TargetUnavailableError,
)

logger = logging.getLogger(__name__)

# SFTP 批处理路径参数中额外拒绝的字符：双引号会破坏引用；反斜杠在不同
# OpenSSH 版本中的转义行为不一致；通配符会触发 glob 展开导致一次命令
# 操作多个文件。控制字符（含换行）由统一控制字符检查拒绝。
_SFTP_FORBIDDEN_PATH_CHARS = frozenset('"\\*?[]')


class SftpPathError(ValueError):
    """SFTP 批处理路径或命令包含不安全的字符或结构"""


# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"

# 远端 mv 是元数据操作，正常情况下很快；慢 NAS 或网络抖动时 10 秒过短，
# 会导致文件已重命名成功但命令超时，从而误报上传失败。
REMOTE_MOVE_TIMEOUT_SECONDS = 60

# 超时后检查最终文件是否存在时使用的较短超时
REMOTE_EXISTS_TIMEOUT_SECONDS = 10

# 远端 stat / sha256sum 等查询命令的默认超时
REMOTE_QUERY_TIMEOUT_SECONDS = 60

# 远端文件下载的默认超时；大文件持续有进展时由 SFTP 自身控制传输
REMOTE_DOWNLOAD_TIMEOUT_SECONDS = 3600

# 远端尽力 fsync 的超时；不支持时快速放弃，不影响上传结果
REMOTE_SYNC_TIMEOUT_SECONDS = 30

# 单次 rm 命令允许的最大参数长度，避免超过远端 shell 限制
REMOVE_TEMP_CHUNK_CHARS = 30000

# 远端文本/边车读取的统一字节上限（与账本段上限对齐）
MAX_TEXT_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_SIDECAR_RESPONSE_BYTES = 4096

# 流式命令本地读取块大小与 stderr 捕获上限
_STREAM_CHUNK_SIZE = 64 * 1024
_MAX_STDERR_CAPTURE_BYTES = 64 * 1024


def _terminate_process(process: Any) -> None:
    """
    尽力终止子进程并忽略已退出等错误

    Args:
        process: ``subprocess.Popen`` 兼容对象
    """
    try:
        process.kill()
    except OSError:
        pass


def _close_stream(stream: Any) -> None:
    """
    尽力关闭子进程流

    Args:
        stream: 具有可选 ``close`` 方法的流对象
    """
    close = getattr(stream, "close", None)
    if callable(close):
        try:
            close()
        except OSError:
            pass


def _read_stderr_bounded(
    stream: Any,
    chunks: list[bytes],
    *,
    max_bytes: int = _MAX_STDERR_CAPTURE_BYTES,
) -> None:
    """
    后台持续排空 stderr，但只保留前 ``max_bytes`` 字节

    防止被攻陷的远端向 stderr 写入大量数据造成管道阻塞或本地内存放大。

    Args:
        stream: stderr 流
        chunks: 收集截断后 stderr 字节的列表
        max_bytes: 最多保留的字节数
    """
    if stream is None:
        return
    total = 0
    try:
        while True:
            chunk = stream.read(_STREAM_CHUNK_SIZE)
            if not chunk:
                break
            if total < max_bytes:
                keep = chunk[: max_bytes - total]
                if keep:
                    chunks.append(keep)
                    total += len(keep)
    except (OSError, ValueError):
        return


def _run_process_bounded(
    argv: Sequence[str],
    *,
    timeout: float,
    max_bytes: int,
    sink: BinaryIO | None = None,
) -> tuple[int, bytes, bytes, int, bool, bool]:
    """
    启动子进程并流式读取 stdout，限制实际读取字节与总超时

    支持直接写入本地 sink（下载大文件）或收集 stdout（读取文本）。超过
    ``max_bytes`` 时立即终止子进程，不把超限内容写入 sink；超时由看门狗线程
    终止子进程。返回 ``(returncode, stdout, stderr, total_bytes, exceeded,
    timed_out)``。

    Args:
        argv: 完整命令行参数列表
        timeout: 总超时秒数
        max_bytes: 允许从 stdout 读取的最大字节数
        sink: 可选的本地二进制写入目标；为 ``None`` 时收集 stdout

    Returns:
        ``(returncode, stdout_bytes, stderr_bytes, total_bytes, exceeded, timed_out)``

    Raises:
        OSError: 无法启动子进程
    """
    limit = max(0, int(max_bytes))
    process = subprocess.Popen(
        list(argv),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    stdout_stream = getattr(process, "stdout", None)
    stderr_stream = getattr(process, "stderr", None)
    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []

    stderr_thread = threading.Thread(
        target=_read_stderr_bounded,
        args=(stderr_stream, stderr_chunks),
        daemon=True,
    )
    stderr_thread.start()
    done = False
    timed_out = False

    def on_timeout() -> None:
        """超时后终止仍在运行的子进程"""
        nonlocal timed_out
        if done:
            return
        poll = getattr(process, "poll", None)
        if callable(poll):
            try:
                if poll() is not None:
                    return
            except OSError:
                pass
        timed_out = True
        _terminate_process(process)

    timer = threading.Timer(timeout, on_timeout)
    timer.daemon = True
    timer.start()
    total = 0
    exceeded = False
    returncode = -1
    try:
        if stdout_stream is not None:
            while True:
                chunk = stdout_stream.read(_STREAM_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    exceeded = True
                    logger.error(
                        "Remote command output exceeded size limit of %s bytes",
                        limit,
                    )
                    _terminate_process(process)
                    break
                if sink is not None:
                    sink.write(chunk)
                else:
                    stdout_chunks.append(chunk)
        returncode = process.wait()
        done = True
    except BaseException:
        _terminate_process(process)
        raise
    finally:
        timer.cancel()
        stderr_thread.join(timeout=5)
        _close_stream(stdout_stream)
        _close_stream(stderr_stream)
    return (
        returncode,
        b"".join(stdout_chunks),
        b"".join(stderr_chunks),
        total,
        exceeded,
        timed_out,
    )


def _validate_sftp_batch_path(path: str) -> str:
    """
    校验 SFTP 批处理 put/get 参数路径

    拒绝空路径、控制字符（换行/回车/NUL/ESC 等）、代理项（POSIX 非法 UTF-8
    字节的 surrogateescape 表示，防止批处理文件 UTF-8 编码崩溃）、双引号、
    反斜杠、通配符以及 ``..`` 路径段，确保批处理文件中的一行只会包含预期
    的单条命令，不会被拆行注入、glob 展开或越界访问。

    Args:
        path: 本地或远端路径字符串

    Returns:
        原样返回通过校验的路径

    Raises:
        SftpPathError: 路径包含不安全字符、空路径或父目录段
    """
    if not path:
        raise SftpPathError("SFTP path is empty")
    if contains_control_character(path):
        raise SftpPathError(
            f"SFTP path contains control character or surrogate: {path!r}"
        )
    for char in path:
        if char in _SFTP_FORBIDDEN_PATH_CHARS:
            raise SftpPathError(
                f"SFTP path contains forbidden character {char!r}: {path!r}"
            )
    if ".." in path.split("/"):
        raise SftpPathError(f"SFTP path contains parent directory segment: {path!r}")
    return path


def _quote_sftp_path(path: str) -> str:
    """
    对已校验的 SFTP 批处理路径做双引号引用

    Args:
        path: 本地或远端路径

    Returns:
        形如 ``"/path/with space.JPG"`` 的安全批处理参数

    Raises:
        SftpPathError: 路径未通过 :func:`_validate_sftp_batch_path` 校验
    """
    return f'"{_validate_sftp_batch_path(path)}"'


def _validate_remote_shell_path(path: str, *, label: str = "remote path") -> str:
    """
    校验远程 shell 命令使用的路径

    要求为非空绝对 POSIX 路径、不含控制字符/代理项或 NUL，并拒绝空段、
    ``.`` 与 ``..`` 等非规范路径段。绝对路径前缀配合命令中的 ``--`` 可
    防止配置路径以 ``-`` 开头时被远端命令解析为选项。

    Args:
        path: 待校验的远端路径
        label: 错误信息中的字段名称

    Returns:
        原样返回通过校验的路径

    Raises:
        SftpPathError: 路径为空、非绝对、含控制字符或非规范路径段
    """
    if not isinstance(path, str) or not path:
        raise SftpPathError(f"{label} must not be empty")
    if contains_control_character(path):
        raise SftpPathError(
            f"{label} contains control character or surrogate: {path!r}"
        )
    if not path.startswith("/"):
        raise SftpPathError(f"{label} must be an absolute POSIX path: {path!r}")
    if path != "/" and any(part in {"", ".", ".."} for part in path.split("/")[1:]):
        raise SftpPathError(f"{label} contains non-canonical path segment: {path!r}")
    return path


def _normalize_quoted_remote_paths(paths: Sequence[str]) -> list[str]:
    """
    解析已引用或原始远端路径列表并统一重新引用

    兼容调用方传入 ``shlex.quote`` 结果或原始绝对路径：逐项解析为单个
    参数后校验为绝对 POSIX 路径，再使用 :func:`shlex.quote` 重新引用。

    Args:
        paths: 已引用或原始路径列表

    Returns:
        安全引用的路径列表

    Raises:
        SftpPathError: 任一元素无法解析为单个绝对 POSIX 路径
    """
    quoted: list[str] = []
    for entry in paths:
        try:
            tokens = shlex.split(entry)
        except ValueError as exc:
            raise SftpPathError(f"invalid quoted remote path: {entry!r}") from exc
        if len(tokens) != 1:
            raise SftpPathError(f"invalid quoted remote path: {entry!r}")
        validated = _validate_remote_shell_path(tokens[0])
        quoted.append(shlex.quote(validated))
    return quoted


def _sftp_transfer_command(verb: str, source: str, destination: str) -> str:
    """
    构造单条 SFTP put/get 批处理命令

    路径先经过严格校验再用双引号引用；由于双引号、反斜杠与控制字符已被
    拒绝，引用结果不会产生额外行、转义歧义或额外命令。

    Args:
        verb: ``put`` 或 ``get``
        source: 源路径
        destination: 目标路径

    Returns:
        单行 SFTP 批处理命令

    Raises:
        SftpPathError: 任一参数路径不安全
    """
    return f"{verb} {_quote_sftp_path(source)} {_quote_sftp_path(destination)}"


def _validate_ssh_field(
    value: str,
    label: str,
    *,
    forbidden: str,
) -> None:
    """
    校验 SSH 连接字段并拒绝选项注入与不可信字符

    OpenSSH 会把以 ``-`` 开头的目标/用户参数当作命令行选项，因此这里拒绝
    以 ``-`` 开头的字段、空值、空白、控制字符/代理项以及分隔符等特殊字符；
    验证失败时抛出 :class:`ValueError`。

    Args:
        value: 待校验的字段值
        label: 字段名称，用于错误信息
        forbidden: 额外禁止出现的字符集合

    Raises:
        ValueError: 字段类型、取值或字符集不合法
    """
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string, got {type(value).__name__}")
    if not value:
        raise ValueError(f"{label} must not be empty")
    if value.startswith("-"):
        raise ValueError(f"{label} must not start with '-': {value!r}")
    if contains_control_character(value) or any(char.isspace() for char in value):
        raise ValueError(
            f"{label} must not contain whitespace or control characters: {value!r}"
        )
    for char in forbidden:
        if char in value:
            raise ValueError(
                f"{label} contains forbidden character {char!r}: {value!r}"
            )


def _default_control_path() -> str:
    """
    计算 SSH 连接复用的用户专属控制套接字路径

    POSIX 下优先使用 ``$XDG_RUNTIME_DIR`` 下的私有目录（权限 ``0700``），
    缺失或不可用时回退到临时目录下按用户 UID 隔离的私有目录；路径包含
    OpenSSH ``%C`` 哈希占位符，避免可预测的共享套接字路径。Windows 不使用
    该路径（连接复用已禁用），只返回临时目录下的占位路径，不创建目录。

    Returns:
        形如 ``<私有目录>/ssh-%C`` 的字符串

    Raises:
        OSError: 所有候选目录都无法创建为安全的私有目录
    """
    if IS_WINDOWS:
        return str(Path(tempfile.gettempdir()) / "nas-photosync-ssh-%C")
    candidates: list[Path] = []
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if runtime_dir:
        runtime_path = Path(runtime_dir)
        if runtime_path.is_absolute():
            candidates.append(runtime_path / "nas-photosync")
        else:
            logger.warning(
                "Ignoring non-absolute XDG_RUNTIME_DIR for SSH control socket: %r",
                runtime_dir,
            )
    uid = getattr(os, "getuid", lambda: "user")()
    candidates.append(Path(tempfile.gettempdir()) / f"nas-photosync-{uid}")
    last_error: OSError | None = None
    for directory in candidates:
        try:
            ensure_private_dir(
                directory,
                mode=0o700,
                purpose="SSH control socket",
            )
        except OSError as exc:
            last_error = exc
            logger.warning(
                "Cannot use SSH control path directory %s: %s; trying fallback",
                directory,
                exc,
            )
            continue
        return str(directory / "ssh-%C")
    raise OSError(f"cannot create private SSH control path directory: {last_error}")


def _validate_find_relative_path(relative: str) -> str:
    """
    校验远端 ``find %P`` 输出的相对路径

    拒绝空路径、绝对路径、反斜杠、控制字符/代理项以及空段、``.``、
    ``..`` 等非规范路径，避免被攻陷的远端服务端伪造列表项或路径穿越。

    Args:
        relative: ``find`` 输出的相对路径

    Returns:
        原样返回合法相对路径

    Raises:
        TargetUnavailableError: 路径为空、越界、包含控制字符/代理项或非法字节
    """
    if not relative:
        raise TargetUnavailableError("SFTP find output contains an empty path")
    if relative.startswith("/"):
        raise TargetUnavailableError(
            f"SFTP find output contains an absolute path: {relative!r}"
        )
    if "\\" in relative:
        raise TargetUnavailableError(
            f"SFTP find output contains a backslash path: {relative!r}"
        )
    if contains_control_character(relative):
        raise TargetUnavailableError(
            f"SFTP find output contains control character or surrogate in path: "
            f"{relative!r}"
        )
    if "\ufffd" in relative:
        raise TargetUnavailableError(
            f"SFTP find output contains undecodable replacement character in path: "
            f"{relative!r}"
        )
    if any(part in {"", ".", ".."} for part in relative.split("/")):
        raise TargetUnavailableError(
            f"SFTP find output contains non-canonical or escaping path: {relative!r}"
        )
    return relative


def _parse_find_nul_entries(stdout: str) -> list[RemoteFile]:
    """
    严格解析 NUL 分隔的 ``find -printf '%P\\\\0%s\\\\0%T@\\\\0'`` 输出

    每个条目固定由路径、大小、修改时间三个字段组成；缺少结尾 NUL、字段数
    不是 3 的倍数或路径不合法时整体拒绝，避免按行/制表符拆分被换行、制表符
    文件名或伪造输出污染。大小/修改时间无法解析时保持原有的容错语义
    （大小按 0、mtime 按 ``None``）。

    Args:
        stdout: ``find`` 命令的标准输出

    Returns:
        解析后的远端文件列表

    Raises:
        TargetUnavailableError: 输出结构异常或包含越界/非法路径
    """
    if not stdout:
        return []
    if not stdout.endswith("\0"):
        raise TargetUnavailableError("SFTP find output is not NUL-terminated")
    tokens = stdout[:-1].split("\0")
    if len(tokens) % 3 != 0:
        raise TargetUnavailableError(
            f"SFTP find output contains incomplete entry ({len(tokens)} fields)"
        )
    files: list[RemoteFile] = []
    for index in range(0, len(tokens), 3):
        relative = _validate_find_relative_path(tokens[index])
        try:
            size = int(tokens[index + 1])
        except ValueError:
            size = 0
        try:
            mtime: float | None = float(tokens[index + 2])
        except ValueError:
            mtime = None
        files.append(RemoteFile(path=relative, size=size, mtime=mtime))
    return files


@dataclass(frozen=True)
class SSHConfig:
    """SSH 连接配置

    始终使用固定 known_hosts 并校验主机密钥；``strict_host_key_checking`` 与
    ``batch_mode`` 必须为 ``True``，直接构造也会拒绝关闭，作为配置层校验之外
    的纵深防御。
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

    def __post_init__(self) -> None:
        """
        校验主机、用户名与 SSH 安全开关

        禁止以 ``-`` 开头（避免被 OpenSSH 当作选项）、空值、空白/控制字符
        与路径/目标分隔符，防止配置注入命令行选项或构造异常目标字符串；
        ``strict_host_key_checking`` 或 ``batch_mode`` 不是 ``True`` 时直接
        拒绝，避免绕过 ``build_ssh_config`` 的配置校验关闭安全保护。

        Raises:
            ValueError: 主机/用户名不合法，或主机密钥校验/批量模式被关闭
        """
        _validate_ssh_field(self.host, "SSH host", forbidden="/\\@")
        _validate_ssh_field(self.username, "SSH username", forbidden="/\\@:")
        if self.strict_host_key_checking is not True:
            raise ValueError(
                "SSH strict_host_key_checking must remain true; "
                "host key verification cannot be disabled"
            )
        if self.batch_mode is not True:
            raise ValueError(
                "SSH batch_mode must remain true; interactive SSH prompts are "
                "not supported"
            )

    @property
    def target(self) -> str:
        """SSH 目标字符串，例如 ``user@host``"""
        return f"{self.username}@{self.host}"

    @property
    def known_hosts_path(self) -> Path:
        """展开后的 known_hosts 路径"""
        return Path(self.known_hosts).expanduser()

    def _common_options(self) -> list[str]:
        """ssh/sftp 共用的连接选项"""
        options = [
            "-o",
            f"ConnectTimeout={self.connect_timeout}",
            "-o",
            f"UserKnownHostsFile={self.known_hosts_path}",
            "-o",
            "StrictHostKeyChecking=yes",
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
        """构建 SCP 基础命令（保留兼容；文件上传已统一改用 SFTP put）"""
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
            True 表示存在，False 表示缺失
        """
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
                encoding="utf-8",
                errors="replace",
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
        # 测试或特殊部署可以替换 ssh 基础命令；生产环境使用配置生成
        self._ssh_base_cmd_override: list[str] | None = None
        # 远端是否支持 ``sync -f``；None 表示尚未探测
        self.remote_sync_available: bool | None = None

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
        errors: str = "replace",
    ) -> subprocess.CompletedProcess[str]:
        """
        执行远程 shell 命令

        Args:
            command: 远端 shell 命令
            timeout: 超时秒数
            input_text: 传给远端命令的标准输入
            check: 非零退出时是否抛出 RuntimeError
            errors: stdout/stderr 的 UTF-8 解码错误处理策略

        Returns:
            ``subprocess.run`` 的执行结果
        """
        if input_text is not None:
            # Windows 下 subprocess 文本模式 input 会把 \n 转成 \r\n；改用
            # UTF-8 字节输入并手动解码输出，保证远端文本保持 LF 行尾。
            raw_result: Any = subprocess.run(
                self.config.ssh_base_cmd() + [command],
                input=input_text.encode("utf-8"),
                capture_output=True,
                timeout=timeout,
            )
            stdout_value = raw_result.stdout
            stderr_value = raw_result.stderr
            if isinstance(stdout_value, (bytes, bytearray)):
                stdout = bytes(stdout_value).decode("utf-8", errors=errors)
            else:
                stdout = str(stdout_value or "")
            if isinstance(stderr_value, (bytes, bytearray)):
                stderr = bytes(stderr_value).decode("utf-8", errors=errors)
            else:
                stderr = str(stderr_value or "")
            result = subprocess.CompletedProcess(
                raw_result.args,
                raw_result.returncode,
                stdout=stdout,
                stderr=stderr,
            )
        else:
            result = subprocess.run(
                self.config.ssh_base_cmd() + [command],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors=errors,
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

    def run_exiftool(self, photo_root: str, timeout: int) -> str:
        """
        在远端以安全参数调用 ``exiftool`` 读取照片元数据

        路径必须为绝对 POSIX 路径并安全引用，命令中用 ``--`` 结束选项解析；
        ``exiftool`` 在部分文件轻微错误时返回 1，此时 stdout 仍可能是可解析
        JSON，只有返回码大于 1 才视为致命失败。

        Args:
            photo_root: 远端照片根目录（绝对 POSIX 路径）
            timeout: 命令超时秒数

        Returns:
            ``exiftool`` 的标准输出 JSON 文本

        Raises:
            SftpPathError: 路径不是合法绝对 POSIX 路径
            RuntimeError: 远端命令返回码大于 1
        """
        root = _validate_remote_shell_path(photo_root, label="photo root")
        script = (
            "exiftool -j -n "
            "-DateTimeOriginal -CreateDate -ModifyDate -FileModifyDate "
            "-GPSLatitude -GPSLongitude -FileSize -r -- "
            f"{shlex.quote(root)}"
        )
        result = self._run(script, timeout=timeout, check=False)
        if result.returncode > 1:
            stderr = (result.stderr or "").strip()
            raise RuntimeError(
                f"Remote exiftool failed ({result.returncode}): {script}\n{stderr}"
            )
        return result.stdout

    def ensure_dir(self, remote_dir: str) -> None:
        """确保远程目录存在（绝对路径并使用 ``mkdir -p --``）"""
        directory = _validate_remote_shell_path(remote_dir, label="remote dir")
        self._run(f"mkdir -p -- {shlex.quote(directory)}")

    def list_files(self, remote_dir: str, suffix: str = "") -> list[RemoteFile]:
        """
        列出目录下递归的文件，跳过内部 ``.temp`` 目录

        使用 NUL 分隔的 ``find -printf`` 输出，避免文件名中的换行、制表符
        伪造多行条目；每个条目都严格校验为规范相对路径，越界或异常条目
        整体拒绝。

        Args:
            remote_dir: 远端目录（POSIX 路径）
            suffix: 只保留以该后缀结尾的文件

        Returns:
            远端文件列表

        Raises:
            TargetUnavailableError: 远端输出结构异常或包含越界/非法路径
        """
        validated = _validate_remote_shell_path(remote_dir, label="remote dir")
        root = posixpath.normpath(validated)
        temp_dir = posixpath.join(root, TEMP_DIR_NAME)
        command = (
            f"find -- {shlex.quote(root)} -path {shlex.quote(temp_dir)} -prune -o "
            "-type f"
        )
        if suffix:
            command += f" -name {shlex.quote('*' + suffix)}"
        command += " -printf '%P\\0%s\\0%T@\\0'"

        # 使用 surrogateescape 保留非法 UTF-8 字节的代理项表示；后续路径校验
        # 会拒绝代理项，而不是像 errors="replace" 那样静默替换成 U+FFFD。
        result = self._run(command, errors="surrogateescape")
        return _parse_find_nul_entries(result.stdout)

    def read_text(self, remote_path: str) -> str:
        """
        读取远程文本文件（绝对路径并使用 ``cat --``）

        通过有界流式子进程读取 stdout，实际字节超过
        :data:`MAX_TEXT_RESPONSE_BYTES`（16 MiB）时立即终止远端命令并安全
        失败，避免被攻陷的 NAS 返回超大文本耗尽内存。

        Args:
            remote_path: 远程文本文件绝对 POSIX 路径

        Returns:
            UTF-8 文本内容

        Raises:
            SftpPathError: 路径不是合法绝对 POSIX 路径
            TargetUnavailableError: 超过大小上限、超时或子进程启动失败
            RuntimeError: 远端命令非零退出
        """
        path = _validate_remote_shell_path(remote_path, label="remote file")
        limit = (
            MAX_SIDECAR_RESPONSE_BYTES
            if path.endswith(".sha256")
            else MAX_TEXT_RESPONSE_BYTES
        )
        command = f"cat -- {shlex.quote(path)}"
        try:
            returncode, stdout, stderr, _total, exceeded, timed_out = (
                _run_process_bounded(
                    self._base_cmd() + [command],
                    timeout=REMOTE_QUERY_TIMEOUT_SECONDS,
                    max_bytes=limit,
                )
            )
        except OSError as exc:
            raise TargetUnavailableError(
                f"SSH read failed for {remote_path}: {exc}"
            ) from exc
        if timed_out:
            raise TargetUnavailableError(f"Remote command timed out for {remote_path}")
        if exceeded:
            logger.error(
                "Remote text file %s exceeds size limit of %s bytes",
                remote_path,
                limit,
            )
            raise TargetUnavailableError(
                f"Remote file exceeds size limit of {limit} bytes: {remote_path}"
            )
        if returncode != 0:
            stderr_text = stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(
                f"Remote command failed ({returncode}): {command}\n{stderr_text}"
            )
        return stdout.decode("utf-8", errors="replace")

    def write_text_atomic(self, remote_path: str, content: str) -> None:
        """原子写入远程文本文件（绝对路径，命令使用 ``--``）"""
        path = _validate_remote_shell_path(remote_path, label="remote file")
        parent = posixpath.dirname(path)
        if parent and parent != "/":
            self.ensure_dir(parent)

        tmp_path = f"{path}.tmp.{os.getpid()}"
        self._run(
            f"cat -- > {shlex.quote(tmp_path)}",
            input_text=content,
        )
        self._run(f"mv -f -- {shlex.quote(tmp_path)} {shlex.quote(path)}")

    def delete_file(self, remote_path: str) -> None:
        """删除远程文件（绝对路径并使用 ``rm -f --``）"""
        path = _validate_remote_shell_path(remote_path, label="remote file")
        self._run(f"rm -f -- {shlex.quote(path)}")

    @staticmethod
    def _cleanup_partial_download(target: Path) -> None:
        """
        尽力删除超限或失败的部分下载文件

        Args:
            target: 本地目标文件路径
        """
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass

    def _download_file_streaming(
        self,
        remote_path: str,
        target: Path,
        max_bytes: int,
    ) -> int:
        """
        通过有界流式 ``ssh cat`` 下载远程文件并提前中止超限传输

        读取实际字节数并在写入 sink 前检查上限；超过 ``max_bytes`` 时立即
        终止子进程、删除部分文件并安全失败，不依赖服务端自报大小。下载完成
        后仍保留本地文件大小校验作为兜底。

        Args:
            remote_path: 已通过 SFTP 路径校验的远程路径
            target: 本地目标文件路径
            max_bytes: 实际下载字节硬上限

        Returns:
            实际写入的字节数

        Raises:
            TargetUnavailableError: 超时、非零退出、启动失败或超过上限
            OSError: 本地目标文件写入失败
        """
        limit = max(0, int(max_bytes))
        command = f"cat -- {shlex.quote(remote_path)}"
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = open_regular_file(
            target,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
            create_mode=0o600,
            enforce_mode=0o600,
            purpose="download target",
        )
        try:
            with os.fdopen(fd, "wb") as sink:
                fd = -1
                try:
                    (
                        returncode,
                        _stdout,
                        stderr,
                        total,
                        exceeded,
                        timed_out,
                    ) = _run_process_bounded(
                        self._base_cmd() + [command],
                        timeout=REMOTE_DOWNLOAD_TIMEOUT_SECONDS,
                        max_bytes=limit,
                        sink=sink,
                    )
                except OSError as exc:
                    raise TargetUnavailableError(
                        f"SFTP download failed for {remote_path}: {exc}"
                    ) from exc
        finally:
            if fd >= 0:
                os.close(fd)
        if timed_out:
            self._cleanup_partial_download(target)
            raise TargetUnavailableError(f"SFTP download timed out for {remote_path}")
        if exceeded:
            logger.error(
                "SFTP download for %s exceeded size limit of %s bytes",
                remote_path,
                limit,
            )
            self._cleanup_partial_download(target)
            raise TargetUnavailableError(
                f"SFTP download exceeded size limit of {limit} bytes: {remote_path}"
            )
        if returncode != 0:
            stderr_text = stderr.decode("utf-8", errors="replace").strip()
            self._cleanup_partial_download(target)
            raise TargetUnavailableError(
                f"SFTP download failed for {remote_path}: {stderr_text}"
            )
        size = target.stat().st_size
        if size > limit:
            logger.error(
                "SFTP download for %s exceeded size limit of %s bytes after "
                "transfer (%s bytes)",
                remote_path,
                limit,
                size,
            )
            self._cleanup_partial_download(target)
            raise TargetUnavailableError(
                f"SFTP download exceeded size limit of {limit} bytes: {remote_path}"
            )
        return size

    def download_file(
        self,
        remote_path: str,
        local_path: Path,
        *,
        max_bytes: int | None = None,
    ) -> int:
        """
        下载远程文件到本地路径

        未提供 ``max_bytes`` 时使用 SFTP 批处理 ``get``；提供 ``max_bytes``
        时改用有界流式 ``ssh cat`` 读取，在写入本地文件前逐块检查实际上限，
        超限立即终止远端命令并删除部分文件。两种路径都保留落盘后大小兜底。

        Args:
            remote_path: 远程文件路径（POSIX 风格）
            local_path: 本地目标文件路径
            max_bytes: 可选实际下载字节上限

        Returns:
            实际写入的字节数

        Raises:
            TargetUnavailableError: SFTP 执行失败、超时或超过大小上限
            OSError: 本地文件读取失败
        """
        target = Path(local_path)
        try:
            command = _sftp_transfer_command("get", remote_path, target.as_posix())
        except SftpPathError as exc:
            raise TargetUnavailableError(f"Unsafe SFTP download path: {exc}") from exc
        if max_bytes is not None:
            return self._download_file_streaming(remote_path, target, max_bytes)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            result = self.run_sftp_batch(
                [command], timeout=REMOTE_DOWNLOAD_TIMEOUT_SECONDS
            )
        except subprocess.TimeoutExpired as exc:
            raise TargetUnavailableError(
                f"SFTP download timed out for {remote_path}"
            ) from exc
        except OSError as exc:
            raise TargetUnavailableError(
                f"SFTP download failed for {remote_path}: {exc}"
            ) from exc
        if result.returncode != 0:
            stderr = (
                result.stderr.decode(errors="replace")
                if isinstance(result.stderr, bytes)
                else str(result.stderr)
            )
            raise TargetUnavailableError(
                f"SFTP download failed for {remote_path}: {stderr.strip()}"
            )
        return target.stat().st_size

    def exists(self, remote_path: str) -> bool:
        """判断远程路径是否存在（绝对 POSIX 路径）"""
        path = _validate_remote_shell_path(remote_path, label="remote path")
        result = self._run(
            f"test -e {shlex.quote(path)}",
            check=False,
        )
        return result.returncode == 0

    def hash_files(
        self,
        remote_dir: str,
        nice: int | None = None,
        ionice_class: int | None = None,
        *,
        extensions: Collection[str] | None = None,
        since: float | None = None,
        max_size: int | None = None,
    ) -> dict[str, str]:
        """在 NAS 本地计算 SHA-256，避免把照片拉回本地

        使用 ``sha256sum -z``，以 NUL 分隔，兼容包含空格/中文的文件名。
        审计过滤条件尽量交给远端 ``find``，避免先哈希再丢弃。
        """
        prefix = ""
        if ionice_class is not None:
            prefix += f"ionice -c {int(ionice_class)} "
        if nice is not None:
            prefix += f"nice -n {int(nice)} "
        validated = _validate_remote_shell_path(remote_dir, label="remote dir")
        root = posixpath.normpath(validated)
        temp_dir = posixpath.join(root, TEMP_DIR_NAME)
        conditions: list[str] = []
        if extensions:
            names = " -o ".join(
                f"-iname {shlex.quote('*' + item.lower())}"
                for item in sorted(extensions)
            )
            conditions.append(f"\\( {names} \\)")
        if max_size is not None:
            conditions.append(f"-size -{max_size + 1}c")
        if since is not None:
            conditions.append(f"-newermt @{int(since)}")
        condition_text = " ".join(conditions)
        if condition_text:
            condition_text = f" {condition_text}"
        command = (
            prefix + f"find -- {shlex.quote(root)} -path {shlex.quote(temp_dir)} "
            f"-prune -o -type f{condition_text} -exec sha256sum -z -- {{}} +"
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

    # ------------------------------------------------------------------
    # 上传传输原语
    # ------------------------------------------------------------------

    def _base_cmd(self) -> list[str]:
        """返回 ssh 基础命令，允许测试替换为本地 shell"""
        if self._ssh_base_cmd_override is not None:
            return list(self._ssh_base_cmd_override)
        return self.config.ssh_base_cmd()

    def check_known_host(self) -> bool:
        """检查 known_hosts 中是否存在 NAS 主机密钥"""
        return self.config.check_known_host()

    def test_connection(self) -> bool:
        """测试 SSH 连接"""
        try:
            result = subprocess.run(
                self._base_cmd() + ["echo", "test"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            return result.returncode == 0
        except Exception as exc:
            logger.error("SSH connection test failed: %s", exc)
            return False

    def probe_writable(self, remote_path: str) -> str:
        """
        检查目标目录是否可写

        Args:
            remote_path: 目标目录

        Returns:
            ``writable`` / ``unwritable`` / ``unknown``
        """
        path = _validate_remote_shell_path(remote_path, label="remote dir")
        root = shlex.quote(path)
        # 目标目录可能不存在；上传器使用 mkdir -p，因此应向上找到最近的
        # 已存在祖先目录再判断可写性，避免多级缺失时误报 UNWRITABLE。
        script = (
            f"probe={root}\n"
            'while [ ! -d "$probe" ]; do\n'
            '  parent=$(dirname -- "$probe")\n'
            '  if [ "$parent" = "$probe" ]; then break; fi\n'
            "  probe=$parent\n"
            "done\n"
            'if [ -d "$probe" ] && [ -w "$probe" ]; then echo WRITABLE; '
            "else echo UNWRITABLE; fi\n"
        )
        output = self.run_script(script, REMOTE_EXISTS_TIMEOUT_SECONDS)
        if output is None:
            return "unknown"
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        if not lines:
            return "unknown"
        if lines[-1] == "WRITABLE":
            return "writable"
        if lines[-1] == "UNWRITABLE":
            return "unwritable"
        return "unknown"

    def run_script(self, script: str, timeout: int) -> str | None:
        """
        在远端执行 shell 脚本并返回标准输出

        Args:
            script: 远端 shell 脚本
            timeout: 超时时间（秒）

        Returns:
            标准输出；命令失败、超时或无法执行时返回 ``None``
        """
        try:
            result = subprocess.run(
                self._base_cmd() + [script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.debug("Remote script failed: %s", exc)
            return None
        if result.returncode != 0:
            stderr = (result.stderr or "").strip()
            logger.debug("Remote script returned %s: %s", result.returncode, stderr)
            return None
        return result.stdout or ""

    @staticmethod
    def _exists_expression(remote_path: str) -> str:
        """构造同时识别普通文件与符号链接的 shell 判断表达式"""
        path = _validate_remote_shell_path(remote_path, label="remote path")
        quoted = shlex.quote(path)
        return f"[ -e {quoted} ] || [ -L {quoted} ]"

    def _probe_exists(
        self,
        remote_path: str,
        *,
        timeout: float = REMOTE_EXISTS_TIMEOUT_SECONDS,
    ) -> bool:
        """
        严格探测远端路径是否存在，无法判断时抛出异常

        与 :meth:`file_exists` 不同，本方法不会把超时或连接错误当作
        “不存在”，供改名失败后的结果判定使用。

        Args:
            remote_path: 远端 POSIX 路径
            timeout: 探测命令超时秒数

        Returns:
            存在返回 ``True``，确认不存在返回 ``False``

        Raises:
            TargetUnavailableError: 探测超时、命令失败或输出异常
        """
        expression = self._exists_expression(remote_path)
        script = f"if {expression}; then echo YES; else echo NO; fi"
        try:
            result = subprocess.run(
                self._base_cmd() + [script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise TargetUnavailableError(
                f"Remote existence probe failed for {remote_path}: {exc}"
            ) from exc
        if result.returncode != 0:
            stderr = (result.stderr or "").strip()
            raise TargetUnavailableError(
                f"Remote existence probe failed for {remote_path}: "
                f"{stderr or f'return code {result.returncode}'}"
            )
        lines = [line.strip() for line in (result.stdout or "").splitlines() if line]
        if lines and lines[-1] == "YES":
            return True
        if lines and lines[-1] == "NO":
            return False
        raise TargetUnavailableError(
            f"Unexpected remote existence probe output for {remote_path}: "
            f"{lines[-1] if lines else '<empty>'}"
        )

    def _classify_uncertain_place(
        self,
        temp_path: str,
        final_path: str,
        detail: str,
    ) -> tuple[str, str | None]:
        """
        改名结果不确定时探测最终/临时文件并分类

        Args:
            temp_path: 远端临时文件路径
            final_path: 远端最终文件路径
            detail: 原始不确定错误描述

        Returns:
            ``("new", None)`` / ``("exists", None)`` / ``("retry", detail)`` /
            ``("error", 错误信息)``
        """
        try:
            final_exists = self._probe_exists(final_path)
            temp_exists = self._probe_exists(temp_path)
        except TargetUnavailableError as exc:
            logger.warning(
                "Failed to inspect remote rename state for %s after %s: %s",
                final_path,
                detail,
                exc,
            )
            return "error", f"{detail}; 无法确认远端改名结果: {exc}"
        if final_exists and not temp_exists:
            logger.warning(
                "Remote rename result was uncertain (%s) but the target exists; "
                "treating as success: %s",
                detail,
                final_path,
            )
            return "new", None
        if final_exists and temp_exists:
            logger.warning(
                "Remote rename result was uncertain (%s) and both target and temp "
                "exist: %s",
                detail,
                final_path,
            )
            return "exists", None
        if temp_exists:
            logger.warning(
                "Remote rename did not complete (%s); temp still exists and target "
                "is absent: %s",
                detail,
                final_path,
            )
            return "retry", detail
        return "error", detail

    def place_no_overwrite(
        self,
        temp_path: str,
        final_path: str,
        *,
        timeout: float | None = None,
    ) -> tuple[str, str | None]:
        """
        尝试把临时文件放到最终路径，目标存在时绝不覆盖

        优先使用硬链接原子创建目标名；目标已存在时 ``ln`` 会失败，不存在
        竞态窗口。文件系统不支持硬链接时回退到 ``mv -n``。超时或传输级
        失败后探测最终/临时文件状态，区分成功、已存在、可安全重试与失败。

        Args:
            temp_path: 临时文件路径
            final_path: 最终文件路径
            timeout: 单次改名尝试超时秒数；``None`` 使用默认值 60 秒

        Returns:
            ``("new", None)`` 表示改名成功；
            ``("exists", None)`` 表示目标已存在；
            ``("retry", 错误信息)`` 表示确认临时文件仍在且最终文件不存在；
            ``("error", 错误信息)`` 表示无法判断或执行失败
        """
        effective_timeout = (
            REMOTE_MOVE_TIMEOUT_SECONDS
            if timeout is None
            else max(0.001, float(timeout))
        )
        validated_temp = _validate_remote_shell_path(
            temp_path, label="remote temp path"
        )
        validated_final = _validate_remote_shell_path(
            final_path, label="remote final path"
        )
        quoted_temp = shlex.quote(validated_temp)
        quoted_final = shlex.quote(validated_final)
        exists = self._exists_expression(final_path)
        script = (
            f"if {exists}; then echo EXISTS; exit 0; fi\n"
            f"if ln -- {quoted_temp} {quoted_final} 2>/dev/null; then\n"
            f"  rm -f -- {quoted_temp}\n"
            "  echo NEW\n"
            "  exit 0\n"
            "fi\n"
            f"if {exists}; then echo EXISTS; exit 0; fi\n"
            f"if mv -n -- {quoted_temp} {quoted_final} 2>/dev/null "
            f"&& [ ! -e {quoted_temp} ]; then echo NEW; exit 0; fi\n"
            f"if {exists}; then echo EXISTS; else echo ERROR; fi\n"
        )

        try:
            result = subprocess.run(
                self._base_cmd() + [script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=effective_timeout,
            )
        except subprocess.TimeoutExpired:
            return self._classify_uncertain_place(
                temp_path,
                final_path,
                f"远端改名超时（{effective_timeout:g} 秒）",
            )
        except Exception as exc:
            return "error", str(exc)

        if result.returncode != 0:
            stderr = (result.stderr or "").strip()
            detail = stderr or f"远端改名失败（返回码 {result.returncode}）"
            return self._classify_uncertain_place(temp_path, final_path, detail)

        output = (result.stdout or "").strip().splitlines()
        status = output[-1].strip() if output else ""
        if status == "NEW":
            return "new", None
        if status == "EXISTS":
            return "exists", None
        return "error", f"无法判断远端改名结果: {status or '<empty>'}"

    def remote_size(self, remote_path: str) -> int | None:
        """
        读取远端文件大小

        Args:
            remote_path: 远端 POSIX 路径

        Returns:
            文件字节数；无法读取时返回 ``None``
        """
        path = _validate_remote_shell_path(remote_path, label="remote file")
        quoted = shlex.quote(path)
        script = f"stat -c %s -- {quoted} 2>/dev/null || wc -c < {quoted}"
        output = self.run_script(script, REMOTE_QUERY_TIMEOUT_SECONDS)
        if output is None:
            return None
        for token in output.split():
            try:
                return int(token)
            except ValueError:
                continue
        return None

    def sha256(self, remote_path: str, timeout: int | None = None) -> str | None:
        """
        计算远端文件 SHA-256

        Args:
            remote_path: 远端 POSIX 路径
            timeout: 超时时间；``None`` 使用默认查询超时

        Returns:
            小写十六进制摘要；无法计算时返回 ``None``
        """
        path = _validate_remote_shell_path(remote_path, label="remote file")
        quoted = shlex.quote(path)
        output = self.run_script(
            f"sha256sum -z -- {quoted}",
            timeout or REMOTE_QUERY_TIMEOUT_SECONDS,
        )
        if output is None:
            return None
        for entry in output.split("\0"):
            entry = entry.strip()
            if not entry:
                continue
            token = entry.split()[0].lower()
            if len(token) == 64 and all(char in "0123456789abcdef" for char in token):
                return token
        return None

    def sync_paths(self, paths: Sequence[str]) -> None:
        """
        尝试在远端同步一批临时文件

        GNU coreutils 的 ``sync -f`` 可以只同步指定文件所在文件系统。
        部分 NAS 使用 busybox 或没有该选项，失败时只记录日志并禁用本次
        运行后续尝试，不影响上传结果。

        Args:
            paths: 远端临时文件路径列表
        """
        if not paths or self.remote_sync_available is False:
            return

        chunk: list[str] = []
        chunk_length = 0
        for path in paths:
            validated = _validate_remote_shell_path(path, label="remote file")
            quoted = shlex.quote(validated)
            if chunk and chunk_length + len(quoted) > 30000:
                self.run_sync(chunk)
                chunk = []
                chunk_length = 0
            chunk.append(quoted)
            chunk_length += len(quoted) + 1
        self.run_sync(chunk)

    def run_sync(self, quoted_paths: Sequence[str]) -> None:
        """
        执行一次远端 ``sync -f``；失败时禁用后续尝试

        Args:
            quoted_paths: 已 shlex 引用的路径列表
        """
        if not quoted_paths:
            return
        validated = _normalize_quoted_remote_paths(quoted_paths)
        script = "sync -f -- " + " ".join(validated)
        try:
            result = subprocess.run(
                self._base_cmd() + [script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=REMOTE_SYNC_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.debug("Remote sync failed; disabling for this run: %s", exc)
            self.remote_sync_available = False
            return
        if result.returncode != 0:
            stderr = (result.stderr or "").strip()
            logger.debug(
                "Remote sync -f is not available; disabling for this run: %s",
                stderr,
            )
            self.remote_sync_available = False
            return
        self.remote_sync_available = True

    def remove_temp_files(self, names: Sequence[str], *, temp_dir: str) -> int:
        """
        删除 ``temp_dir`` 下指定名称的临时文件

        只接受纯文件名，拒绝包含路径分隔符的项，避免清理逻辑越界删除。

        Args:
            names: 临时文件名（不含目录）
            temp_dir: 远端临时目录绝对 POSIX 路径

        Returns:
            成功执行删除命令的文件数量
        """
        valid_names: list[str] = []
        for name in names:
            if not name or name in {".", ".."} or posixpath.basename(name) != name:
                logger.debug("Ignoring invalid temp file name: %r", name)
                continue
            valid_names.append(name)
        if not valid_names:
            return 0

        removed = 0
        chunk: list[str] = []
        chunk_length = 0
        for name in valid_names:
            temp_path = _validate_remote_shell_path(
                f"{temp_dir}/{name}",
                label="remote temp file",
            )
            quoted = shlex.quote(temp_path)
            if chunk and chunk_length + len(quoted) > REMOVE_TEMP_CHUNK_CHARS:
                removed += self.remove_temp_chunk(chunk)
                chunk = []
                chunk_length = 0
            chunk.append(quoted)
            chunk_length += len(quoted) + 1
        removed += self.remove_temp_chunk(chunk)
        return removed

    def remove_temp_chunk(self, quoted_paths: Sequence[str]) -> int:
        """
        执行一次 ``rm -f`` 删除临时文件

        Args:
            quoted_paths: 已 shlex 引用的路径列表

        Returns:
            远端实际删除的文件数量；命令失败或输出无法解析时返回 0
        """
        if not quoted_paths:
            return 0
        validated = _normalize_quoted_remote_paths(quoted_paths)
        # 只在文件确实存在时删除并计数，避免 journal 保留期内每次运行都
        # 把“尝试删除”误报为“已清理”。
        script = (
            "n=0\n"
            f"for p in {' '.join(validated)}; do\n"
            '  if [ -e "$p" ] || [ -L "$p" ]; then\n'
            '    rm -f -- "$p" 2>/dev/null && n=$((n+1))\n'
            "  fi\n"
            "done\n"
            'echo "$n"'
        )
        try:
            result = subprocess.run(
                self._base_cmd() + [script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=REMOTE_MOVE_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.debug("Failed to remove remote temp files: %s", exc)
            return 0
        if result.returncode != 0:
            raw_stderr = result.stderr or ""
            text = (
                raw_stderr.decode(errors="replace")
                if isinstance(raw_stderr, bytes)
                else str(raw_stderr)
            )
            logger.debug("Failed to remove remote temp files: %s", text.strip())
            return 0
        try:
            return int((result.stdout or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            return 0

    def cleanup_stale_temp(self, temp_dir: str, max_age_hours: float) -> int:
        """
        清理远端 ``.temp`` 中超过阈值时间的临时文件

        Args:
            temp_dir: 远端临时目录
            max_age_hours: 保留小时数；``0`` 表示关闭

        Returns:
            删除的文件数量
        """
        if max_age_hours <= 0:
            return 0

        minutes = max(1, int(max_age_hours * 60))
        validated_dir = _validate_remote_shell_path(temp_dir, label="remote temp dir")
        quoted_dir = shlex.quote(validated_dir)
        script = f"find -- {quoted_dir} -maxdepth 1 -type f -mmin +{minutes} -print0"
        output = self.run_script(script, REMOTE_QUERY_TIMEOUT_SECONDS)
        if output is None:
            logger.debug("Stale temp cleanup is unavailable on the remote host")
            return 0

        names = [
            posixpath.basename(entry) for entry in output.split("\0") if entry.strip()
        ]
        removed = self.remove_temp_files(names, temp_dir=temp_dir)
        if removed:
            logger.info(
                "Removed %s stale temp file(s) older than %.1f h",
                removed,
                max_age_hours,
            )
        return removed

    def run_sftp_batch(
        self, commands: list[str], timeout: int
    ) -> subprocess.CompletedProcess[bytes]:
        """
        通过临时批处理文件执行 SFTP 命令

        防御性校验每条命令：拒绝空命令以及包含控制字符（含 ``\\n``/``\\r``/
        NUL）或代理项（非法 UTF-8 字节）的命令，防止调用方绕过路径构造函数
        拼接额外批处理行，或在写批处理文件时触发 UTF-8 编码异常。

        Args:
            commands: SFTP 批处理命令列表（每行一条）
            timeout: 超时时间（秒）

        Returns:
            ``subprocess.run`` 的执行结果

        Raises:
            SftpPathError: 命令为空或包含控制字符/代理项字符
        """
        for command in commands:
            if not command:
                raise SftpPathError("SFTP batch command is empty")
            if contains_control_character(command):
                raise SftpPathError(
                    "SFTP batch command contains control character or surrogate: "
                    f"{command!r}"
                )

        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".sftp",
            delete=False,
            encoding="utf-8",
            newline="\n",
        ) as handle:
            handle.write("\n".join(commands))
            batch_file = handle.name

        try:
            return subprocess.run(
                self.config.sftp_base_cmd()
                + ["-b", batch_file, f"{self.config.username}@{self.config.host}:"],
                capture_output=True,
                timeout=timeout,
            )
        finally:
            Path(batch_file).unlink(missing_ok=True)

    @staticmethod
    def _local_source_snapshot(local_path: Path) -> tuple[int, int, int, int]:
        """
        以 ``O_NOFOLLOW`` 打开本地源文件并记录上传快照

        Args:
            local_path: 本地源文件路径

        Returns:
            ``(size, mtime_ns, inode, device)``

        Raises:
            OSError: 文件不可读、为符号链接或不是普通文件
        """
        fd = open_regular_file(
            local_path,
            os.O_RDONLY,
            enforce_mode=None,
            purpose="upload source file",
        )
        try:
            info = os.fstat(fd)
        finally:
            os.close(fd)
        return info.st_size, info.st_mtime_ns, info.st_ino, info.st_dev

    @staticmethod
    def _local_source_unchanged(
        local_path: Path,
        expected: tuple[int, int, int, int],
    ) -> str | None:
        """
        在传输后复核本地源文件仍与传输前快照一致

        Args:
            local_path: 本地源文件路径
            expected: 传输前快照

        Returns:
            一致时返回 ``None``；变化或无法安全读取时返回错误信息
        """
        try:
            actual = SSHBackend._local_source_snapshot(local_path)
        except OSError as exc:
            return f"Local source file changed during upload: {local_path}: {exc}"
        if actual != expected:
            return f"Local source file changed during upload: {local_path}"
        return None

    def upload_many(
        self, items: Sequence[tuple[Path, str]], timeout: int
    ) -> tuple[bool, str | None]:
        """
        通过一个 SFTP 批处理文件批量上传

        传输前后均以 ``O_NOFOLLOW`` 打开并校验普通文件与 inode/size/mtime/
        device 快照，符号链接或传输期间被替换的源文件会安全失败。

        Args:
            items: ``(本地路径, 目标临时路径)`` 列表
            timeout: 批次超时秒数

        Returns:
            ``(是否成功, 错误信息)``
        """
        snapshots: list[tuple[int, int, int, int]] = []
        try:
            commands = [
                _sftp_transfer_command("put", local_path.as_posix(), remote_path)
                for local_path, remote_path in items
            ]
            for local_path, _remote_path in items:
                snapshots.append(self._local_source_snapshot(local_path))
            result = self.run_sftp_batch(commands, timeout=timeout)
        except subprocess.TimeoutExpired:
            return False, f"上传超时（{timeout} 秒）"
        except Exception as exc:
            return False, str(exc)

        if result.returncode != 0:
            stderr = (
                result.stderr.decode(errors="replace")
                if isinstance(result.stderr, bytes)
                else str(result.stderr)
            )
            return False, stderr
        for (local_path, _remote_path), expected in zip(items, snapshots, strict=True):
            error = self._local_source_unchanged(local_path, expected)
            if error is not None:
                return False, error
        return True, None

    def upload_one_sftp(
        self, local_path: Path, remote_path: str, timeout: int
    ) -> tuple[bool, str | None]:
        """
        使用 SFTP ``put`` 上传单个文件

        传输前后均以 ``O_NOFOLLOW`` 校验源文件为普通文件且快照未变化，
        拒绝符号链接与传输期间替换。

        Args:
            local_path: 本地文件路径
            remote_path: 远程目标路径（POSIX 风格）
            timeout: 上传超时秒数

        Returns:
            ``(是否成功, 错误信息)``
        """
        try:
            command = _sftp_transfer_command("put", local_path.as_posix(), remote_path)
            expected = self._local_source_snapshot(local_path)
            result = self.run_sftp_batch([command], timeout=timeout)
        except subprocess.TimeoutExpired:
            return False, f"上传超时（{timeout} 秒）"
        except Exception as exc:
            return False, str(exc)

        if result.returncode != 0:
            stderr = (
                result.stderr.decode(errors="replace")
                if isinstance(result.stderr, bytes)
                else str(result.stderr)
            )
            return False, stderr
        error = self._local_source_unchanged(local_path, expected)
        if error is not None:
            return False, error
        return True, None

    def upload(
        self, local_path: Path, remote_path: str, timeout: int
    ) -> tuple[bool, str | None]:
        """
        把本地文件上传到远端临时路径

        Args:
            local_path: 本地文件路径
            remote_path: 远端临时路径
            timeout: 上传超时秒数

        Returns:
            ``(是否成功, 错误信息)``
        """
        # 所有平台统一使用 SFTP put 批处理：旧版 OpenSSH 的 scp 默认通过
        # 远端 shell 解释远端路径，恶意文件名可触发命令注入；SFTP 协议本身
        # 不做 shell 解释，且批处理参数经过严格校验与引用。
        return self.upload_one_sftp(local_path, remote_path, timeout)
