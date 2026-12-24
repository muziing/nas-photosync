"""
直传上传阶段

不启用本地缓存（``performance.use_local_cache: false``）时，照片直接从源卡
上传；本模块负责源文件快照检查、EXIF 补读、批次上传与结果汇总。

本地缓存模式使用 :mod:`nas_photosync.sync.staging`：候选照片在复制到 SSD
时内联计算哈希，本模块不参与那条路径。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from nas_photosync.core.fsutil import open_regular_file
from nas_photosync.core.photo import PhotoFile, photo_stat_mismatch
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.ledger.client import LedgerClient
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.media.scanner import PhotoScanner
from nas_photosync.media.timezone import CaptureTimeResolver
from nas_photosync.platforms.feedback import Feedback
from nas_photosync.storage.journal import UploadJournal
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.sync.batch import _process_batch
from nas_photosync.sync.outcome import upload_result
from nas_photosync.target.uploader import UploadEngine

logger = logging.getLogger(__name__)


def _source_unchanged(photo: PhotoFile) -> bool:
    """
    检查直传模式下源文件是否仍与扫描快照一致

    Args:
        photo: 扫描阶段记录的照片

    Returns:
        ``True`` 表示文件仍是扫描时的普通文件且大小、mtime、inode、
        device 均未变化；符号链接或无法读取时返回 ``False``
    """
    try:
        fd = open_regular_file(
            photo.path,
            os.O_RDONLY,
            enforce_mode=None,
            purpose="source photo",
        )
    except OSError:
        return False
    try:
        info = os.fstat(fd)
    except OSError:
        return False
    finally:
        os.close(fd)
    return photo_stat_mismatch(photo, info) is None


def _cleanup_previous_uploads(
    journal: UploadJournal,
    uploader: UploadEngine,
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


def upload_direct(
    photos: list[PhotoFile],
    *,
    uploader: UploadEngine,
    renamer: PhotoRenamer,
    resolver: CaptureTimeResolver,
    store: LedgerStore,
    ledger: LedgerClient,
    host_id: str,
    scanner: PhotoScanner,
    feedback: Feedback,
    detected_mount: Path | None,
    journal_dir: Path | None = None,
) -> SyncResult:
    """
    直传模式上传新照片并返回结构化结果

    Args:
        photos: 待上传的新照片（内容哈希已计算）
        uploader: NAS 上传器
        renamer: 照片重命名器
        resolver: 拍摄时间偏移解析器
        store: 本地账本缓存
        ledger: NAS 账本客户端
        host_id: 本机标识
        scanner: 照片扫描器，用于补读 EXIF
        feedback: 声音/通知门面
        detected_mount: 已识别的挂载点，用于结果对象
        journal_dir: 上传批次 journal 目录；``None`` 表示不记录

    Returns:
        上传结果；成功或上传失败
    """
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

    source_changed_count = 0
    unchanged: list[PhotoFile] = []
    for photo in photos:
        if _source_unchanged(photo):
            unchanged.append(photo)
        else:
            source_changed_count += 1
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
        journal=journal,
    )

    return upload_result(
        success_count=batch_stats.success,
        fail_count=batch_stats.failed + source_changed_count,
        verified_count=batch_stats.verified,
        size_only_count=batch_stats.size_only,
        source_changed_count=source_changed_count,
        verify_mode=uploader.verify_mode,
        feedback=feedback,
        mount_point=detected_mount,
    )
