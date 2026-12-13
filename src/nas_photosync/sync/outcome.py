"""
同步结果汇总

把各上传路径的统计转换为统一的 :class:`SyncResult`，集中处理提示音、状态码、
日志摘要和详情文案，避免哈希、暂存和直传三条路径出现差异。
"""

from __future__ import annotations

import logging
from pathlib import Path

from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.platforms.feedback import Feedback

logger = logging.getLogger(__name__)


def no_new_photos_result(
    *,
    udev_mode: bool,
    feedback: Feedback,
    mount_point: Path | None,
) -> SyncResult:
    """
    构造“没有新照片”的成功结果

    udev 触发时由系统脚本完成通知，这里不播放成功提示音，避免插入普通卡
    或重复插卡时反复响铃。

    Args:
        udev_mode: 是否由 udev 触发
        feedback: 声音/通知门面
        mount_point: 已识别的挂载点

    Returns:
        ``SUCCESS`` 状态的结果
    """
    logger.info("No new photos to upload")
    if not udev_mode:
        feedback.play_success()
    return SyncResult(
        status=SyncStatus.SUCCESS,
        message="No new photos to upload",
        mount_point=mount_point,
    )


def upload_result(
    *,
    success_count: int,
    fail_count: int,
    verified_count: int,
    size_only_count: int,
    source_changed_count: int,
    verify_mode: str,
    feedback: Feedback,
    mount_point: Path | None,
) -> SyncResult:
    """
    汇总上传结果并处理提示音

    Args:
        success_count: 成功上传数量
        fail_count: 失败数量（含暂存与上传失败）
        verified_count: 通过 SHA-256 校验的数量
        size_only_count: 仅通过大小校验的数量
        source_changed_count: 源文件在同步期间变化的数量
        verify_mode: 本次上传使用的校验模式
        feedback: 声音/通知门面
        mount_point: 已识别的挂载点

    Returns:
        成功或 ``UPLOAD_FAILED`` 状态的结果
    """
    logger.info("=" * 60)
    logger.info(
        "Upload complete: %s succeeded (hash-verified=%s, size-only=%s), "
        "%s failed; verify mode=%s",
        success_count,
        verified_count,
        size_only_count,
        fail_count,
        verify_mode,
    )
    logger.info("=" * 60)

    if fail_count == 0:
        feedback.play_success()
        return SyncResult(
            status=SyncStatus.SUCCESS,
            uploaded=success_count,
            message="Sync complete",
            mount_point=mount_point,
            verified=verified_count,
            size_only=size_only_count,
            verification_mode=verify_mode,
        )

    feedback.play_failure()
    detail = (
        f"{source_changed_count} source file(s) changed during sync"
        if source_changed_count
        else ""
    )
    return SyncResult(
        status=SyncStatus.UPLOAD_FAILED,
        uploaded=success_count,
        failed=fail_count,
        message=f"Upload failed for {fail_count} photos",
        detail=detail,
        mount_point=mount_point,
        verified=verified_count,
        size_only=size_only_count,
        verification_mode=verify_mode,
    )
