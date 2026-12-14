"""
CLI 服务门面

CLI 只从这里获取操作锁、挂载点枚举、相机卡诊断和 NAS 导入能力，避免
命令模块直接依赖 ``device`` / ``ledger`` / ``platforms`` / ``sync`` 的
具体实现。
"""

from __future__ import annotations

from pathlib import Path

from nas_photosync.app.config import Config
from nas_photosync.app.runtime import build_card_verify_session
from nas_photosync.core.verify import CardVerifyResult, VerifyMode
from nas_photosync.ledger.client import LedgerPushError
from nas_photosync.platforms.locking import LockBusyError, operation_lock
from nas_photosync.source.cardcheck import inspect_card
from nas_photosync.source.cardid import identify_card
from nas_photosync.source.mounts import list_candidate_mounts
from nas_photosync.sync.import_nas import import_from_nas

__all__ = [
    "LedgerPushError",
    "LockBusyError",
    "identify_card",
    "import_from_nas",
    "inspect_card",
    "list_candidate_mounts",
    "operation_lock",
    "verify_card",
]


def verify_card(
    config: Config,
    *,
    mount_point: Path,
    mode: VerifyMode,
    offline: bool,
    strict_ignored: bool,
) -> CardVerifyResult:
    """
    只读核验一张相机卡

    Args:
        config: 配置对象
        mount_point: 卡片挂载点
        mode: full 或 quick
        offline: 是否只使用本地账本缓存
        strict_ignored: 是否把 ignored 文件视为未备份

    Returns:
        :class:`CardVerifyResult`
    """
    card = identify_card(mount_point)
    with build_card_verify_session(
        config,
        mode=mode,
        offline=offline,
    ) as verifier:
        return verifier.verify(
            mount_point,
            card,
            mode=mode,
            offline=offline,
            strict_ignored=strict_ignored,
        )
