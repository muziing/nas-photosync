"""
目标后端契约与共享模型

本模块定义“目标端”（NAS 照片目录与账本目录）的最小能力集合：

- ``RemoteFile``：目录项的相对路径、大小与修改时间；
- ``TargetCapabilities``：后端支持的能力，供上传与审计阶段按能力降级；
- ``TargetError`` 体系：把网络、认证、权限与能力缺失统一成可映射的异常；
- ``RemoteBackend`` / ``TargetBackend``：账本与上传共同使用的文件存储协议。

具体后端（SFTP、本地目录、WebDAV 等）由 ``app/runtime.py`` 装配，``sync``
与 ``ledger`` 只依赖本模块的契约。
"""

from __future__ import annotations

import subprocess
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

# 照片根目录下的内部临时文件目录；对账、审计和导入必须跳过
TEMP_DIR_NAME = ".temp"

# 目标目录可写性检查结果
TARGET_WRITABLE = "writable"
TARGET_UNWRITABLE = "unwritable"
TARGET_UNKNOWN = "unknown"


@dataclass(frozen=True)
class RemoteFile:
    """目标端文件信息"""

    path: str
    """相对于 ``list_files`` 所给目录的路径"""

    size: int
    """文件大小（字节）"""

    mtime: float | None = None
    """最后修改时间（Unix 时间戳）；后端无法提供时为 ``None``"""


@dataclass(frozen=True)
class TargetCapabilities:
    """目标后端能力声明

    上传、校验和清理阶段根据这些能力选择路径；能力缺失时必须显式降级，
    不能静默改变安全语义。
    """

    atomic_no_overwrite: bool = False
    """能否原子地“目标不存在才放置”"""

    atomic_replace: bool = False
    """能否用临时文件原子替换目标文件（账本段使用）"""

    remote_hash: bool = False
    """能否在目标端计算 SHA-256"""

    remote_fsync: bool = False
    """能否在目标端执行 fsync"""

    recursive_list: bool = True
    """能否递归列出目录"""

    mtime: bool = True
    """目录项是否提供修改时间"""

    remote_shell: bool = False
    """是否支持远端 shell（仅诊断或元数据场景使用）"""

    case_sensitive: bool = True
    """目标路径是否大小写敏感"""

    max_path_chars: int | None = None
    """单个路径的最大字符数；未知时为 ``None``"""


class TargetError(Exception):
    """目标后端异常基类"""


class TargetUnavailableError(TargetError):
    """目标端不可达：网络失败、超时或服务未启动"""


class TargetNotFoundError(TargetUnavailableError):
    """目标端文件或目录不存在（例如 HTTP 404）"""


class TargetAuthError(TargetError):
    """目标端认证失败：凭据错误、主机密钥缺失或登录被拒绝"""


class TargetPermissionError(TargetError):
    """目标端权限不足：目录不可写或路径被拒绝"""


class TargetUnsupportedError(TargetError):
    """目标端不支持所需能力，例如服务端哈希或原子改名"""


class TargetConflictError(TargetError):
    """目标端已经存在同名文件，且不允许覆盖"""


class RemoteBackend(Protocol):
    """目标端文件存储协议

    该协议只覆盖账本、对账、审计和导入需要的文件操作；上传器的传输细节
    由具体后端自行实现。
    """

    @property
    def capabilities(self) -> TargetCapabilities:
        """返回后端能力声明"""
        ...

    def ensure_dir(self, remote_dir: str) -> None:
        """确保目标目录存在"""
        ...

    def list_files(self, remote_dir: str, suffix: str = "") -> list[RemoteFile]:
        """列出目录下的文件（路径相对 ``remote_dir``）"""
        ...

    def read_text(self, remote_path: str) -> str:
        """读取目标文本文件"""
        ...

    def write_text_atomic(self, remote_path: str, content: str) -> None:
        """原子写入目标文本文件（临时文件 + rename）"""
        ...

    def delete_file(self, remote_path: str) -> None:
        """删除目标文件"""
        ...

    def download_file(
        self,
        remote_path: str,
        local_path: Path,
        *,
        max_bytes: int | None = None,
    ) -> int:
        """流式下载远端文件到本地路径

        Args:
            remote_path: 逻辑远端路径
            local_path: 本地目标文件路径
            max_bytes: 可选实际下载字节硬上限；超出时应安全失败

        Returns:
            实际写入的字节数

        Raises:
            TargetError: 目标端不存在、认证、权限、网络错误或超过大小上限
            OSError: 本地文件写入失败
        """
        ...

    def exists(self, remote_path: str) -> bool:
        """判断目标路径是否存在"""
        ...

    def run_exiftool(self, photo_root: str, timeout: int) -> str:
        """在目标端以安全方式调用 exiftool 并返回 stdout JSON 文本

        实现必须校验 ``photo_root`` 为绝对路径、不以 ``-`` 开头且不含
        控制字符/NUL；远程 shell 实现需为路径加 ``--`` 与安全引用，本地
        实现应使用 argv 列表且不经过 shell。
        """
        ...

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
        """计算目录下文件的 SHA-256，返回相对路径到哈希的映射

        ``extensions``、``since``、``max_size`` 是审计过滤条件；后端应尽量
        在枚举或哈希前应用，避免无意义的完整读取。
        """
        ...


class UploadBackend(Protocol):
    """上传传输协议

    ``UploadEngine`` 只依赖这些原语；具体后端负责 SSH/SFTP、本地复制或
    其他协议细节。
    """

    temp_dir: str
    """当前照片根目录下的临时目录"""

    remote_sync_available: bool | None
    """是否支持目标端 fsync；``None`` 表示尚未探测"""

    _ssh_base_cmd_override: list[str] | None
    """测试或特殊部署使用的 SSH 基础命令覆盖"""

    def run_script(self, script: str, timeout: int) -> str | None:
        """在目标端执行脚本并返回标准输出"""
        ...

    def file_exists(self, remote_path: str) -> bool:
        """判断目标文件是否存在"""
        ...

    def run_sync(self, quoted_paths: Sequence[str]) -> None:
        """执行一次目标端 fsync 命令"""
        ...

    def check_known_host(self) -> bool:
        """检查主机身份；非 SSH 后端返回 ``True``"""
        ...

    def test_connection(self) -> bool:
        """测试目标端是否可达"""
        ...

    def probe_writable(self, remote_path: str) -> str:
        """检查目标目录是否可写"""
        ...

    def ensure_dir(self, remote_dir: str) -> None:
        """确保目标目录存在"""
        ...

    def upload(
        self, local_path: Path, remote_path: str, timeout: int
    ) -> tuple[bool, str | None]:
        """上传单个文件到目标临时路径"""
        ...

    def upload_many(
        self, items: Sequence[tuple[Path, str]], timeout: int
    ) -> tuple[bool, str | None]:
        """批量上传到目标临时路径；后端可回退为逐文件上传"""
        ...

    def place_no_overwrite(
        self,
        temp_path: str,
        final_path: str,
        *,
        timeout: float | None = None,
    ) -> tuple[str, str | None]:
        """把临时文件放到最终路径，目标存在时绝不覆盖

        Args:
            temp_path: 远端临时文件路径
            final_path: 远端最终文件路径
            timeout: 单次改名尝试的超时秒数；``None`` 使用后端默认值

        Returns:
            ``("new", None)``：确认最终文件由本次操作创建；
            ``("exists", None)``：确认目标已存在且未覆盖；
            ``("retry", 错误信息)``：结果不确定但探测确认临时文件仍在、
            最终文件不存在，可安全重试；
            ``("error", 错误信息)``：明确失败或状态无法判断，不应自动重试
        """
        ...

    def remote_size(self, remote_path: str) -> int | None:
        """读取目标文件大小"""
        ...

    def sha256(self, remote_path: str, timeout: int | None = None) -> str | None:
        """计算目标文件 SHA-256"""
        ...

    def sync_paths(self, paths: Sequence[str]) -> None:
        """尽力同步目标端文件到持久存储"""
        ...

    def delete_file(self, remote_path: str) -> None:
        """删除目标文件"""
        ...

    def remove_temp_files(self, names: Sequence[str], chunk_chars: int = 30000) -> int:
        """删除目标 ``.temp`` 下的指定临时文件"""
        ...

    def remove_temp_chunk(self, quoted_paths: Sequence[str]) -> int:
        """执行一次批量删除；供上传引擎清理 journal 临时文件"""
        ...

    def cleanup_stale_temp(self, temp_dir: str, max_age_hours: float) -> int:
        """清理目标 ``.temp`` 中过期的临时文件"""
        ...

    def run_sftp_batch(
        self, commands: list[str], timeout: int
    ) -> subprocess.CompletedProcess[bytes]:
        """执行批量传输命令；非批量后端不应被调用"""
        ...

    def upload_one_sftp(
        self, local_path: Path, remote_path: str, timeout: int
    ) -> tuple[bool, str | None]:
        """单文件传输回退；非批量后端不应被调用"""
        ...


class TargetBackend(RemoteBackend, UploadBackend, Protocol):
    """完整目标后端：文件存储与上传传输"""
