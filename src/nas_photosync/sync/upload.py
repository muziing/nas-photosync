"""
上传阶段

负责本地缓存、EXIF 补读、批次上传与结果汇总。流水线只传入已装配好的
依赖，本模块不创建配置或日志。
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from nas_photosync.core.photo import PhotoFile
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.ledger.client import LedgerClient
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.media.scanner import PhotoScanner
from nas_photosync.media.timezone import TimezoneResolver
from nas_photosync.platforms.feedback import Feedback
from nas_photosync.remote.uploader import NASUploader
from nas_photosync.storage.journal import UploadJournal
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.sync.batch import _process_batch
from nas_photosync.sync.cache import LocalCache

logger = logging.getLogger(__name__)


def _source_unchanged(photo: PhotoFile) -> bool:
    """
    检查直传模式下源文件是否仍与扫描快照一致

    Args:
        photo: 扫描阶段记录的照片

    Returns:
        ``True`` 表示大小和 mtime 未变化；无法读取时返回 ``False``
    """
    try:
        stat = photo.path.stat()
    except OSError:
        return False
    if stat.st_size != photo.size:
        return False
    if (
        photo.modification_time_ns is not None
        and stat.st_mtime_ns != photo.modification_time_ns
    ):
        return False
    return True


def _cleanup_previous_uploads(
    journal: UploadJournal,
    uploader: NASUploader,
) -> None:
    """
    清理上次中断留下的远端临时文件和过期 journal

    Args:
        journal: 批次 journal
        uploader: NAS 上传器
    """
    try:
        pending = journal.pending_temp_names()
        if pending:
            removed = uploader.remove_temp_files(pending)
            if removed:
                logger.info(
                    "Cleaned %s pending temp file(s) from interrupted upload batches",
                    removed,
                )
        uploader.cleanup_stale_temp()
        journal.prune()
    except Exception as exc:  # noqa: BLE001 - 清理不能阻断同步
        logger.warning("Failed to clean interrupted upload state: %s", exc)


def upload_photos(
    new_photos: list[PhotoFile],
    *,
    uploader: NASUploader,
    renamer: PhotoRenamer,
    resolver: TimezoneResolver,
    store: LedgerStore,
    ledger: LedgerClient,
    host_id: str,
    scanner: PhotoScanner,
    feedback: Feedback,
    performance: dict[str, Any],
    detected_mount: Path | None,
    journal_dir: Path | None = None,
) -> SyncResult:
    """
    上传新照片并返回结构化结果

    Args:
        new_photos: 待上传的新照片
        uploader: NAS 上传器
        renamer: 照片重命名器
        resolver: 时区解析器
        store: 本地账本缓存
        ledger: NAS 账本客户端
        host_id: 本机标识
        scanner: 照片扫描器，用于补读 EXIF
        feedback: 声音/通知门面
        performance: 性能与缓存配置
        detected_mount: 已识别的挂载点，用于结果对象
        journal_dir: 上传批次 journal 目录；``None`` 表示不记录

    Returns:
        上传结果；成功或上传失败
    """
    use_local_cache = bool(performance.get("use_local_cache", True))
    parallel_uploads = int(performance.get("parallel_uploads", 4))
    cleanup_on_success = bool(performance.get("cleanup_on_success", True))
    max_cache_size_gb = float(performance.get("max_cache_size_gb", 20.0))

    success_count = 0
    fail_count = 0
    verified_count = 0
    size_only_count = 0
    source_changed_count = 0
    cache: LocalCache | None = None

    # 账本拉取已经验证了 SSH 连接，这里再测一次以便尽早失败
    if not uploader.test_connection():
        logger.error("Cannot reach the NAS")
        feedback.play_failure()
        return SyncResult(
            status=SyncStatus.NAS_UNREACHABLE,
            message="Cannot reach the NAS",
            mount_point=detected_mount,
        )

    journal = UploadJournal(journal_dir, host_id) if journal_dir is not None else None
    if journal is not None:
        _cleanup_previous_uploads(journal, uploader)

    try:
        if use_local_cache:
            cache_dir = performance.get("cache_dir", "~/.cache/nas-photosync")
            cache = LocalCache(
                cache_dir=cache_dir,
                max_cache_size_gb=max_cache_size_gb,
                check_ssd=True,
            )
            storage_info = cache.check_storage()
            logger.info(
                "Cache directory: %s, free space: %.1fGB, device type: %s",
                cache_dir,
                storage_info.available_gb,
                "SSD" if storage_info.is_ssd else "HDD",
            )

            batches = cache.calculate_batches(new_photos)
            for batch_idx, batch_photos in enumerate(batches, 1):
                logger.info(
                    "Processing batch %s/%s with %s new photos",
                    batch_idx,
                    len(batches),
                    len(batch_photos),
                )

                session_id = datetime.now().strftime("%Y%m%d_%H%M%S")
                cache.create_session(session_id)

                logger.info(
                    "Copying new photos to the local cache (computing SHA-256)..."
                )
                cache_result = cache.cache_photos(batch_photos)
                source_changed_count += cache_result.source_changed
                fail_count += cache_result.source_changed + cache_result.failed

                local_photos = [
                    PhotoFile(
                        path=cached.cached_path,
                        filename=cached.filename,
                        size=cached.size,
                        modification_time=cached.modification_time,
                        content_hash=cached.content_hash,
                        modification_time_ns=cached.modification_time_ns,
                        source_path=cached.original_path,
                    )
                    for cached in cache_result
                ]

                logger.info("Reading EXIF from the local SSD...")
                local_photos = scanner.read_exif_from_photos(local_photos)

                batch_stats = _process_batch(
                    local_photos,
                    uploader,
                    renamer,
                    resolver,
                    store,
                    ledger,
                    host_id,
                    parallel_uploads,
                    journal=journal,
                )
                success_count += batch_stats.success
                fail_count += batch_stats.failed
                verified_count += batch_stats.verified
                size_only_count += batch_stats.size_only

                if (
                    cleanup_on_success
                    and batch_stats.failed == 0
                    and cache_result.failed == 0
                    and cache_result.source_changed == 0
                ):
                    cache.cleanup()
                else:
                    logger.info("Keeping cache directory: %s", cache.session_dir)
        else:
            logger.info("Direct upload mode (no local cache)")
            unchanged: list[PhotoFile] = []
            for photo in new_photos:
                if _source_unchanged(photo):
                    unchanged.append(photo)
                else:
                    source_changed_count += 1
                    fail_count += 1
                    logger.warning(
                        "Source file changed before direct upload; skipping %s",
                        photo.path,
                    )
            new_photos = unchanged
            logger.info("Reading photo EXIF (on the SD card)...")
            new_photos = scanner.read_exif_from_photos(new_photos)
            batch_stats = _process_batch(
                new_photos,
                uploader,
                renamer,
                resolver,
                store,
                ledger,
                host_id,
                parallel_uploads,
                journal=journal,
            )
            success_count += batch_stats.success
            fail_count += batch_stats.failed
            verified_count += batch_stats.verified
            size_only_count += batch_stats.size_only
    finally:
        if (
            cache is not None
            and cache.session_dir is not None
            and cleanup_on_success
            and fail_count == 0
        ):
            cache.cleanup()

    logger.info("=" * 60)
    logger.info(
        "Upload complete: %s succeeded (hash-verified=%s, size-only=%s), "
        "%s failed; verify mode=%s",
        success_count,
        verified_count,
        size_only_count,
        fail_count,
        uploader.verify_mode,
    )
    logger.info("=" * 60)

    if fail_count == 0:
        feedback.play_success()
        return SyncResult(
            status=SyncStatus.SUCCESS,
            uploaded=success_count,
            message="Sync complete",
            mount_point=detected_mount,
            verified=verified_count,
            size_only=size_only_count,
            verification_mode=uploader.verify_mode,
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
        mount_point=detected_mount,
        verified=verified_count,
        size_only=size_only_count,
        verification_mode=uploader.verify_mode,
    )
