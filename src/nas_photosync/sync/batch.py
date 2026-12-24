"""
同步批次处理

负责上传批次内的哈希去重、拍摄时间偏移解析、账本事件生成和上传执行。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass

from nas_photosync.core.capture import ResolvedCapture, candidate_from_photo
from nas_photosync.core.events import (
    EVENT_UPLOADED,
    LedgerEvent,
    RevisionLimitError,
    utc_now_iso,
)
from nas_photosync.core.photo import PhotoFile
from nas_photosync.ledger.client import LedgerClient, LedgerPushError
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.media.timezone import CaptureTimeResolver
from nas_photosync.storage.journal import JournalItem, UploadJournal
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.target.uploader import UploadEngine, UploadResult

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BatchStats:
    """一批照片的上传统计"""

    success: int
    failed: int
    verified: int
    size_only: int


def select_new_photos(
    photos: list[PhotoFile],
    *,
    processed: set[str],
    seen: set[str] | None = None,
) -> tuple[list[PhotoFile], int, int]:
    """
    筛选仍需上传的照片

    依次排除没有哈希、内容已在账本中、以及本轮内重复的照片。``seen`` 用于
    跨批次去重：调用方可以把已保留下来的哈希放进同一个集合，后续批次会
    跳过相同内容。

    Args:
        photos: 已计算哈希的照片
        processed: 账本中已处理的内容哈希集合
        seen: 本轮已保留的内容哈希；``None`` 表示新建

    Returns:
        ``(保留的照片, 已处理数量, 重复内容数量)``
    """
    kept: list[PhotoFile] = []
    seen_hashes = set() if seen is None else seen
    skipped_processed = 0
    skipped_duplicate = 0

    for photo in photos:
        if not photo.content_hash:
            continue
        if photo.content_hash in processed:
            skipped_processed += 1
            continue
        if photo.content_hash in seen_hashes:
            logger.info("Skipping duplicate photo content: %s", photo.filename)
            skipped_duplicate += 1
            continue
        seen_hashes.add(photo.content_hash)
        kept.append(photo)

    return kept, skipped_processed, skipped_duplicate


def _compute_capture_times(
    photos: list[PhotoFile],
    resolver: CaptureTimeResolver,
) -> dict[int, ResolvedCapture]:
    """
    为一批照片解析本地时间、UTC 偏移与绝对时刻

    Args:
        photos: 待上传照片
        resolver: 捕获时间解析器

    Returns:
        ``id(photo) -> ResolvedCapture`` 映射
    """
    resolved = resolver.resolve_batch([candidate_from_photo(photo) for photo in photos])
    return {id(photo): result for photo, result in zip(photos, resolved, strict=True)}


def _events_from_results(
    results: list[UploadResult],
    store: LedgerStore,
    host_id: str,
) -> list[LedgerEvent]:
    """把成功且校验通过的上传结果转换成账本事件"""
    events: list[LedgerEvent] = []
    for result in results:
        if not result.success:
            continue
        if not result.verified:
            logger.error(
                "Upload was not verified; skipping ledger entry: %s",
                result.photo.filename,
            )
            continue

        photo = result.photo
        if not photo.content_hash:
            logger.error(
                "Photo has no hash; cannot write ledger entry: %s", photo.filename
            )
            continue
        if not result.remote_name:
            logger.error(
                "Photo has no remote file name; cannot write ledger entry: %s",
                photo.filename,
            )
            continue
        capture = result.capture
        if capture is None:
            logger.error(
                "Photo has no resolved capture time; cannot write ledger entry: %s",
                photo.filename,
            )
            continue

        try:
            rev = store.next_rev(photo.content_hash)
        except RevisionLimitError as exc:
            logger.error("Cannot write ledger entry; revision limit reached: %s", exc)
            continue
        events.append(
            LedgerEvent(
                event=EVENT_UPLOADED,
                hash=photo.content_hash,
                rev=rev,
                host=host_id,
                ts=utc_now_iso(),
                name=result.remote_name,
                size=photo.size,
                src=photo.filename,
                captured_local=capture.captured_local.isoformat(timespec="seconds"),
                captured_at_utc=capture.captured_at_utc.isoformat(
                    timespec="seconds"
                ).replace("+00:00", "Z"),
                utc_offset_minutes=capture.utc_offset_minutes,
                time_source=capture.time_source,
                offset_source=capture.offset_source,
                kind=photo.kind,
            )
        )
    return events


def _journal_items(
    planned: Sequence[tuple[PhotoFile, str]],
    uploader: UploadEngine,
) -> list[JournalItem]:
    """
    根据上传器规划结果构造 journal 文件列表

    Args:
        planned: ``(照片, 初始远端相对路径)`` 列表，由上传器在传输前回调提供
        uploader: 上传器，用于计算扁平临时文件名

    Returns:
        与照片顺序一致的 journal 文件项
    """
    items: list[JournalItem] = []
    for index, (photo, name) in enumerate(planned):
        source = photo.source_path.name if photo.source_path else photo.filename
        items.append(
            JournalItem(
                item_id=index,
                src=source,
                name=name,
                temp_name=uploader.temp_name(name),
                size=photo.size,
                content_hash=photo.content_hash,
                cached_path=photo.path,
            )
        )
    return items


def _process_batch(
    photos: list[PhotoFile],
    uploader: UploadEngine,
    renamer: PhotoRenamer,
    resolver: CaptureTimeResolver,
    store: LedgerStore,
    ledger: LedgerClient,
    host_id: str,
    *,
    journal: UploadJournal | None = None,
) -> BatchStats:
    """上传一批照片并记录账本事件"""
    capture_times = _compute_capture_times(photos, resolver)

    active_journal = journal
    batch_id: str | None = None

    def _begin_journal(planned: Sequence[tuple[PhotoFile, str]]) -> None:
        """在上传开始前写入 journal 批次信息"""
        nonlocal batch_id
        assert active_journal is not None
        batch_id = active_journal.begin(
            _journal_items(planned, uploader), uploader.remote_path
        )

    started = time.monotonic()
    results = uploader.upload_files_detailed(
        photos,
        renamer.rename_photo,
        photo_capture_times=capture_times,
        planned_callback=_begin_journal if active_journal is not None else None,
    )
    elapsed = time.monotonic() - started

    success = 0
    fail = 0
    verified = 0
    size_only = 0
    for result in results:
        if result.success:
            success += 1
            if result.verification == "hash":
                verified += 1
            elif result.verification == "size":
                size_only += 1
        else:
            fail += 1
            logger.error("Upload failed: %s (%s)", result.photo.filename, result.error)

    if journal is not None:
        for index, result in enumerate(results):
            journal.record(
                batch_id,
                index,
                success=result.success,
                remote_name=result.remote_name,
                verification=result.verification,
                existing=result.existing,
                error=result.error,
            )
        journal.finish(batch_id, uploaded=success, failed=fail, seconds=elapsed)

    events = _events_from_results(results, store, host_id)
    if events:
        try:
            ledger.append(events)
        except LedgerPushError as exc:
            logger.error("Ledger push failed; events kept in the local outbox: %s", exc)

    return BatchStats(
        success=success,
        failed=fail,
        verified=verified,
        size_only=size_only,
    )
