"""
目标后端模块

为账本同步和照片上传提供统一的目标访问抽象：

- ``contracts``：目标后端契约、共享模型与异常；
- ``SSHBackend`` / ``LocalBackend`` / ``WebDAVBackend`` 等具体实现位于各自子模块；
- 具体后端由 ``app/runtime.py`` 按配置装配。

本包入口只重导出协议中立的契约成员，避免导入契约时级联加载全部具体后端。
所有目标路径都使用 POSIX 风格字符串。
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

__all__ = [
    "TEMP_DIR_NAME",
    "TARGET_UNKNOWN",
    "TARGET_UNWRITABLE",
    "TARGET_WRITABLE",
    "RemoteBackend",
    "RemoteFile",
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
