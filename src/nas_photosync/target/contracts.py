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

from dataclasses import dataclass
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

    def exists(self, remote_path: str) -> bool:
        """判断目标路径是否存在"""
        ...

    def run_shell(self, command: str, timeout: int = 60) -> str:
        """在目标端执行 shell 命令并返回 stdout"""
        ...

    def hash_files(
        self,
        remote_dir: str,
        nice: int | None = None,
        ionice_class: int | None = None,
    ) -> dict[str, str]:
        """计算目录下所有文件的 SHA-256，返回相对路径到哈希的映射"""
        ...


# 语义化别名：新代码优先使用 ``TargetBackend``
TargetBackend = RemoteBackend
