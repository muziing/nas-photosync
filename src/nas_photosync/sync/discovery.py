"""
挂载点与卡片识别阶段

负责从设备名、显式挂载点或候选卷中解析出相机卡挂载点，并识别卡片稳定
标识；克隆卡与全量哈希提醒也在这里处理。
"""

from __future__ import annotations

import logging
from pathlib import Path

from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.platforms.feedback import Feedback
from nas_photosync.source.cardcheck import POLICY_BALANCED
from nas_photosync.source.cardid import CardIdentity, identify_card
from nas_photosync.source.detector import SDCardDetector
from nas_photosync.source.lifecycle import _find_mount_point_with_retry
from nas_photosync.source.mounts import list_candidate_mounts
from nas_photosync.storage.manifest import ManifestStore
from nas_photosync.sync.manifest_sync import (
    _card_capacity_mismatch,
    _is_full_hash_overdue,
)

logger = logging.getLogger(__name__)


def _signal_failure(feedback: Feedback | None, udev_mode: bool) -> None:
    """
    在非 udev 模式下播放失败提示音

    Args:
        feedback: 声音/通知门面；``None`` 表示调用方不需要反馈（如 preview）
        udev_mode: 是否由 udev 触发；udev 模式不播放失败音
    """
    if not udev_mode and feedback is not None:
        feedback.play_failure()


def resolve_mount(
    *,
    device_name: str | None,
    mount_point: Path | None,
    udev_mode: bool,
    policy: str | None,
    detector: SDCardDetector,
    feedback: Feedback | None,
    udev_mount_retry_timeout: float,
    configured_mount_point: str = "",
    scan_roots: list[str] | None = None,
    discovery: str = "auto",
    include_videos: bool = True,
) -> tuple[Path | None, SyncResult | None]:
    """
    解析设备名、显式挂载点或候选卷，并确认是相机卡

    Args:
        device_name: udev 传入的设备名
        mount_point: 显式挂载点
        udev_mode: 是否由 udev 触发
        policy: 识别策略；``None`` 使用 balanced
        detector: 卡检测器
        feedback: 声音/通知门面；``None`` 表示静默调用（供本地预览使用）
        udev_mount_retry_timeout: udev 模式等待挂载点就绪的最长秒数
        configured_mount_point: 配置中的显式挂载点；空表示自动发现
        scan_roots: 额外扫描根目录
        discovery: 卷发现方式
        include_videos: 视频是否参与相机卡识别

    Returns:
        ``(mount_point, result)``；失败时 ``mount_point`` 为 ``None``
    """
    effective_policy = policy or POLICY_BALANCED
    resolved_mount: Path | None = None
    already_detected = False

    if device_name:
        logger.info("Device name: %s", device_name)
        found = _find_mount_point_with_retry(
            detector,
            device_name,
            timeout=udev_mount_retry_timeout if udev_mode else 0.0,
        )
        if found is None:
            logger.warning("Could not find the mount point for device %s", device_name)
            _signal_failure(feedback, udev_mode)
            return None, SyncResult(
                status=SyncStatus.MOUNT_NOT_FOUND,
                message=f"Could not find the mount point for device {device_name}",
                device=device_name,
                benign=udev_mode,
            )
        resolved_mount = found
    elif mount_point is not None:
        resolved_mount = mount_point
        logger.info("Using explicit mount point: %s", resolved_mount)
    elif configured_mount_point:
        resolved_mount = Path(configured_mount_point).expanduser()
        logger.info("Using configured mount point: %s", resolved_mount)
    else:
        volume_candidates = list_candidate_mounts(
            scan_roots=scan_roots,
            discovery=discovery,
        )
        if not volume_candidates:
            logger.error("No usable candidate mount points found")
            _signal_failure(feedback, udev_mode)
            return None, SyncResult(
                status=SyncStatus.NOT_CAMERA_CARD,
                message="No usable candidate mount points found",
                benign=udev_mode,
            )

        if len(volume_candidates) > 1:
            logger.info(
                "Multiple candidate volumes detected; checking all camera "
                "cards in order: %s",
                ", ".join(str(item) for item in volume_candidates),
            )

        camera_cards: list[Path] = []
        for candidate in volume_candidates:
            if detector.detect_camera_sd_card(
                candidate,
                policy=effective_policy,
                include_videos=include_videos,
            ):
                camera_cards.append(candidate)

        if camera_cards:
            resolved_mount = camera_cards[0]
            already_detected = True
            if len(camera_cards) > 1:
                logger.warning(
                    "Multiple camera cards detected: %s; processing only the "
                    "first card in path order: %s",
                    ", ".join(str(item) for item in camera_cards),
                    resolved_mount,
                )

        if resolved_mount is None:
            logger.info(
                "No camera SD card detected among the candidate volumes: %s",
                ", ".join(str(item) for item in volume_candidates),
            )
            _signal_failure(feedback, udev_mode)
            return None, SyncResult(
                status=SyncStatus.NOT_CAMERA_CARD,
                message="No camera SD card detected",
                benign=udev_mode,
            )

    if not already_detected and not detector.detect_camera_sd_card(
        resolved_mount,
        policy=effective_policy,
        include_videos=include_videos,
    ):
        logger.info("No camera SD card detected; skipping: %s", resolved_mount)
        _signal_failure(feedback, udev_mode)
        return None, SyncResult(
            status=SyncStatus.NOT_CAMERA_CARD,
            message="No camera SD card detected",
            mount_point=resolved_mount,
            benign=udev_mode,
        )

    return resolved_mount, None


def resolve_card_identity(
    mount_point: Path,
    *,
    manifest: ManifestStore | None,
    full_hash_interval_days: int,
) -> CardIdentity:
    """
    识别卡片并处理克隆卡/全量哈希提醒

    Args:
        mount_point: 相机卡挂载点
        manifest: 本地卡片清单；``None`` 表示不可用
        full_hash_interval_days: 全量哈希提醒间隔；``0`` 表示关闭

    Returns:
        卡片标识；克隆/异常卡返回不可靠标识
    """
    card = identify_card(mount_point)
    logger.info(
        "Card identity: %s (%s)",
        card.card_id or "unknown",
        "reliable" if card.reliable else "unreliable",
    )

    if manifest is not None and card.card_id is not None:
        card_record = manifest.get_card(card.card_id)
        if card_record is not None and _card_capacity_mismatch(
            card_record,
            card,
        ):
            logger.error(
                "Card capacity differs from history (%s -> %s); treating as a "
                "cloned/anomalous card and hashing fully this run",
                card_record.total_bytes,
                card.total_bytes,
            )
            card = CardIdentity(
                card_id=None,
                source="unknown",
                reliable=False,
                label=card.label,
                total_bytes=card.total_bytes,
            )
        elif card_record is not None and _is_full_hash_overdue(
            card_record.last_full_hash_ts,
            full_hash_interval_days,
        ):
            logger.warning(
                "It has been more than %s days since the last full hash; "
                "consider running `nasphotosync sync --full-hash` when idle",
                full_hash_interval_days,
            )

    return card
