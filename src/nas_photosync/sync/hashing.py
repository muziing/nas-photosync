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
from nas_photosync.platforms.feedback import Feedback
from nas_photosync.source.cardid import CardIdentity, identify_card
from nas_photosync.storage.manifest import ManifestStore
from nas_photosync.sync.batch import select_new_photos
from nas_photosync.sync.fastskip import FastSkipPlan
from nas_photosync.sync.manifest_sync import _update_manifest_after_scan
from nas_photosync.sync.outcome import no_new_photos_result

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
    record_manifest_hashes: bool = True,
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
        record_manifest_hashes: 是否把本轮哈希写入清单并标记已验证；
            本地账本缓存权限异常时为 ``False``

    Returns:
        ``(new_photos, result)``；没有新照片时 ``result`` 为成功结果
    """
    logger.info("Computing SHA-256 for candidate photos (on the SD card)...")
    candidate_bytes = sum(photo.size for photo in plan.candidates)
    logger.info(
        "Candidate photos total about %.2f GiB",
        candidate_bytes / (1024**3),
    )
    candidates = scanner.calculate_hashes(plan.candidates)

    unhashed = [photo for photo in candidates if not photo.content_hash]
    if unhashed:
        # 读卡失败、拔卡或被其他程序锁定都会导致哈希为空。此时无法判断
        # 这些照片是否已经上传，绝不能当作“没有新照片”静默成功。
        logger.error("%s candidate photo(s) could not be hashed", len(unhashed))
        feedback.play_failure()
        current = identify_card(mount_point)
        lost_card = card.card_id is not None and current.card_id != card.card_id
        status = SyncStatus.SOURCE_CHANGED if lost_card else SyncStatus.UPLOAD_FAILED
        return (
            [],
            SyncResult(
                status=status,
                failed=len(unhashed),
                message="Some candidate photos could not be hashed",
                detail=(
                    f"{len(unhashed)} candidate photo(s) could not be hashed; "
                    "check that the card is still inserted and readable"
                ),
                mount_point=detected_mount,
            ),
        )

    new_photos, _, _ = select_new_photos(candidates, processed=processed)
    logger.info(
        "Found %s new photos (%s candidates, %s scanned in total)",
        len(new_photos),
        len(candidates),
        len(photos),
    )

    now = utc_now_iso()
    manifest_trusted = manifest is None or (
        getattr(manifest, "trusted_permissions", True) is not False
    )
    try:
        _update_manifest_after_scan(
            manifest,
            card=card,
            mount_point=mount_point,
            plan=plan,
            hashed_photos=candidates
            if record_manifest_hashes and manifest_trusted
            else [],
            now=now,
            full_hash=full_hash_effective,
        )
    except Exception as exc:  # noqa: BLE001 - 清单是缓存，不能阻塞同步
        logger.warning(
            "Failed to update the manifest; the next run will fall back "
            "to a full hash: %s",
            exc,
        )

    if not new_photos:
        return (
            [],
            no_new_photos_result(
                udev_mode=udev_mode,
                feedback=feedback,
                mount_point=detected_mount,
            ),
        )
    return new_photos, None
