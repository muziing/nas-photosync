"""
候选照片哈希阶段

计算候选照片 SHA-256、按内容去重、更新本地清单，并判断是否还有新照片。
"""

from __future__ import annotations

import logging
from pathlib import Path

from nas_photosync.core.events import utc_now_iso
from nas_photosync.core.photo import PhotoFile
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.media.scanner import PhotoScanner
from nas_photosync.platforms.cardid import CardIdentity
from nas_photosync.platforms.feedback import Feedback
from nas_photosync.storage.manifest import ManifestStore
from nas_photosync.sync.batch import _dedupe_by_hash
from nas_photosync.sync.fastskip import FastSkipPlan
from nas_photosync.sync.manifest_sync import _update_manifest_after_scan

logger = logging.getLogger(__name__)


def hash_candidates(
    plan: FastSkipPlan,
    photos: list[PhotoFile],
    *,
    card: CardIdentity,
    mount_point: Path,
    scanner: PhotoScanner,
    manifest: ManifestStore | None,
    processed: set[str],
    udev_mode: bool,
    feedback: Feedback,
    detected_mount: Path | None,
    full_hash_effective: bool,
) -> tuple[list[PhotoFile], SyncResult | None]:
    """
    计算候选照片哈希、去重并更新清单

    Args:
        plan: 快速跳过分类结果
        photos: 本次扫描到的全部照片
        card: 卡片标识
        mount_point: 当前挂载点
        scanner: 照片扫描器
        manifest: 本地卡片清单；``None`` 表示不可用
        processed: 账本中已处理的内容哈希集合
        udev_mode: 是否由 udev 触发
        feedback: 声音/通知门面
        detected_mount: 已识别的挂载点，用于结果对象
        full_hash_effective: 本轮是否按全量哈希处理

    Returns:
        ``(new_photos, result)``；没有新照片时 ``result`` 为成功结果
    """
    logger.info("计算候选照片 SHA-256（在 SD 卡上）...")
    candidate_bytes = sum(photo.size for photo in plan.candidates)
    logger.info(
        "候选照片读取约 %.2f GiB",
        candidate_bytes / (1024**3),
    )
    candidates = scanner.calculate_hashes(plan.candidates)

    new_photos = _dedupe_by_hash(
        [
            photo
            for photo in candidates
            if photo.content_hash and photo.content_hash not in processed
        ]
    )
    logger.info(
        "发现 %s 张新照片（候选 %s 张，共扫描 %s 张）",
        len(new_photos),
        len(candidates),
        len(photos),
    )

    now = utc_now_iso()
    try:
        _update_manifest_after_scan(
            manifest,
            card=card,
            mount_point=mount_point,
            plan=plan,
            hashed_photos=candidates,
            now=now,
            full_hash=full_hash_effective,
        )
    except Exception as exc:  # noqa: BLE001 - 清单是缓存，不能阻塞同步
        logger.warning("更新清单失败，下次将回退全量哈希: %s", exc)

    if not new_photos:
        logger.info("没有新照片需要上传")
        if not udev_mode:
            feedback.play_success()
        return [], SyncResult(
            status=SyncStatus.SUCCESS,
            message="没有新照片需要上传",
            mount_point=detected_mount,
        )
    return new_photos, None
