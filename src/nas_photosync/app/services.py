"""
CLI 服务门面

CLI 只从这里获取操作锁、挂载点枚举、相机卡诊断和 NAS 导入能力，避免
命令模块直接依赖 ``device`` / ``ledger`` / ``platforms`` / ``sync`` 的
具体实现。
"""

from __future__ import annotations

from nas_photosync.device.cardcheck import inspect_card
from nas_photosync.ledger.client import LedgerPushError
from nas_photosync.platforms.cardid import identify_card
from nas_photosync.platforms.locking import LockBusyError, operation_lock
from nas_photosync.platforms.mounts import list_candidate_mounts
from nas_photosync.sync.import_nas import import_from_nas

__all__ = [
    "LedgerPushError",
    "LockBusyError",
    "identify_card",
    "import_from_nas",
    "inspect_card",
    "list_candidate_mounts",
    "operation_lock",
]
