"""
目标后端模块

为账本同步和照片上传提供统一的目标访问抽象：

- ``SSHBackend``：通过 SSH/SFTP 访问 NAS
- ``LocalBackend``：本地目录或已挂载共享目录
- ``WebDAVBackend``：通过原生 HTTP/HTTPS WebDAV 访问 NAS（可选依赖）

具体后端由 ``app/runtime.py`` 按配置装配；本包对上层暴露契约、共享模型和
可用实现。所有目标路径都使用 POSIX 风格字符串。
"""

from __future__ import annotations

from nas_photosync.target.contracts import (
    TARGET_UNKNOWN,
    TARGET_UNWRITABLE,
    TARGET_WRITABLE,
    TEMP_DIR_NAME,
    RemoteBackend,
    RemoteFile,
    TargetAuthError,
    TargetBackend,
    TargetCapabilities,
    TargetConflictError,
    TargetError,
    TargetNotFoundError,
    TargetPermissionError,
    TargetUnavailableError,
    TargetUnsupportedError,
    UploadBackend,
)
from nas_photosync.target.local import LocalBackend
from nas_photosync.target.sftp import SSHBackend, SSHConfig
from nas_photosync.target.webdav import (
    WebDAVBackend,
    WebDAVConfig,
    WebDAVExtraMissingError,
)

__all__ = [
    "TEMP_DIR_NAME",
    "TARGET_UNKNOWN",
    "TARGET_UNWRITABLE",
    "TARGET_WRITABLE",
    "LocalBackend",
    "RemoteBackend",
    "RemoteFile",
    "SSHBackend",
    "SSHConfig",
    "WebDAVBackend",
    "WebDAVConfig",
    "WebDAVExtraMissingError",
    "TargetAuthError",
    "TargetBackend",
    "TargetCapabilities",
    "TargetConflictError",
    "TargetError",
    "TargetNotFoundError",
    "TargetPermissionError",
    "TargetUnavailableError",
    "TargetUnsupportedError",
    "UploadBackend",
]
