"""
挂载点与卡片识别阶段

负责从设备名、显式挂载点或候选卷中解析出相机卡挂载点，并识别卡片稳定
标识；克隆卡与全量哈希提醒也在这里处理。
"""

from __future__ import annotations

import logging
from pathlib import Path

from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.device.cardcheck import POLICY_BALANCED
from nas_photosync.device.detector import SDCardDetector
from nas_photosync.device.lifecycle import _find_mount_point_with_retry
from nas_photosync.platforms.cardid import CardIdentity, identify_card
from nas_photosync.platforms.feedback import Feedback
from nas_photosync.platforms.mounts import list_candidate_mounts
from nas_photosync.storage.manifest import ManifestStore
from nas_photosync.sync.manifest_sync import (
    _card_capacity_mismatch,
    _is_full_hash_overdue,
)

logger = logging.getLogger(__name__)


def resolve_mount(
    *,
    device_name: str | None,
    mount_point: Path | None,
    udev_mode: bool,
    policy: str | None,
    detector: SDCardDetector,
    feedback: Feedback,
    udev_mount_retry_timeout: float,
) -> tuple[Path | None, SyncResult | None]:
    """
    解析设备名、显式挂载点或候选卷，并确认是相机卡

    Args:
        device_name: udev 传入的设备名
        mount_point: 显式挂载点
        udev_mode: 是否由 udev 触发
        policy: 识别策略；``None`` 使用 balanced
        detector: 卡检测器
        feedback: 声音/通知门面
        udev_mount_retry_timeout: udev 模式等待挂载点就绪的最长秒数

    Returns:
        ``(mount_point, result)``；失败时 ``mount_point`` 为 ``None``
    """
    effective_policy = policy or POLICY_BALANCED
    resolved_mount: Path | None = None
    already_detected = False

    if device_name:
        logger.info("设备名称: %s", device_name)
        found = _find_mount_point_with_retry(
            detector,
            device_name,
            timeout=udev_mount_retry_timeout if udev_mode else 0.0,
        )
        if found is None:
            logger.warning("无法找到设备 %s 的挂载点", device_name)
            if not udev_mode:
                feedback.play_failure()
            return None, SyncResult(
                status=SyncStatus.MOUNT_NOT_FOUND,
                message=f"无法找到设备 {device_name} 的挂载点",
                device=device_name,
                benign=udev_mode,
            )
        resolved_mount = found
    elif mount_point is not None:
        resolved_mount = mount_point
        logger.info("使用显式挂载点: %s", resolved_mount)
    else:
        volume_candidates = list_candidate_mounts()
        if not volume_candidates:
            logger.error("未找到可用的候选挂载点")
            if not udev_mode:
                feedback.play_failure()
            return None, SyncResult(
                status=SyncStatus.NOT_CAMERA_CARD,
                message="未找到可用的候选挂载点",
                benign=udev_mode,
            )

        if len(volume_candidates) > 1:
            logger.info(
                "检测到多个候选卷，将按顺序识别第一张相机卡: %s",
                ", ".join(str(item) for item in volume_candidates),
            )
        for candidate in volume_candidates:
            if detector.detect_camera_sd_card(
                candidate,
                policy=effective_policy,
            ):
                resolved_mount = candidate
                already_detected = True
                break

        if resolved_mount is None:
            logger.info(
                "未在候选卷中检测到相机 SD 卡: %s",
                ", ".join(str(item) for item in volume_candidates),
            )
            if not udev_mode:
                feedback.play_failure()
            return None, SyncResult(
                status=SyncStatus.NOT_CAMERA_CARD,
                message="未检测到相机 SD 卡",
                benign=udev_mode,
            )

    if not already_detected and not detector.detect_camera_sd_card(
        resolved_mount,
        policy=effective_policy,
    ):
        logger.info("未检测到相机 SD 卡，跳过: %s", resolved_mount)
        if not udev_mode:
            feedback.play_failure()
        return None, SyncResult(
            status=SyncStatus.NOT_CAMERA_CARD,
            message="未检测到相机 SD 卡",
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
        "卡片标识: %s (%s)",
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
                "卡片容量与历史记录不一致（%s -> %s），视为克隆/异常卡，本次全量哈希",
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
                "距离上次全量哈希已超过 %s 天，建议在空闲时运行 "
                "`nasphotosync sync --full-hash`",
                full_hash_interval_days,
            )

    return card
