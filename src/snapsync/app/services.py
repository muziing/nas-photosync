"""
CLI 服务门面

CLI 只从这里获取操作锁、挂载点枚举、相机卡诊断和 NAS 导入能力，避免
命令模块直接依赖 ``device`` / ``ledger`` / ``platforms`` / ``sync`` 的
具体实现。
"""

from __future__ import annotations

from snapsync.device.cardcheck import inspect_card
from snapsync.platforms.cardid import identify_card
from snapsync.platforms.locking import LockBusyError, operation_lock
from snapsync.platforms.mounts import list_candidate_mounts
from snapsync.sync.import_nas import import_from_nas

__all__ = [
    "LockBusyError",
    "identify_card",
    "import_from_nas",
    "inspect_card",
    "list_candidate_mounts",
    "operation_lock",
]
