"""
同步批次处理

负责上传批次内的哈希去重、时区解析、账本事件生成和上传执行。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from nas_photosync.core.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso
from nas_photosync.core.photo import PhotoFile
from nas_photosync.ledger.client import LedgerClient, LedgerPushError
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.media.timezone import TimezoneResolver
from nas_photosync.remote.uploader import NASUploader, UploadResult
from nas_photosync.storage.ledger_store import LedgerStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BatchStats:
    """一批照片的上传统计"""

    success: int
    failed: int
    verified: int
    size_only: int


def _dedupe_by_hash(photos: list[PhotoFile]) -> list[PhotoFile]:
    """按内容哈希去重，保留第一次出现的照片"""
    result: list[PhotoFile] = []
    seen: set[str] = set()
    for photo in photos:
        if not photo.content_hash:
            continue
        if photo.content_hash in seen:
            logger.info("Skipping duplicate photo content: %s", photo.filename)
            continue
        seen.add(photo.content_hash)
        result.append(photo)
    return result


def _compute_timezones(
    photos: list[PhotoFile],
    resolver: TimezoneResolver,
) -> dict[int, str]:
    """为一批照片解析时区

    使用批量解析：先处理有 GPS 的照片，再让同一天没有 GPS 的照片继承时区。
    """
    entries: list[dict[str, Any]] = []
    for index, photo in enumerate(photos):
        photo_date = (
            photo.exif_datetime
            if photo.exif_datetime
            else datetime.fromtimestamp(photo.modification_time)
        )
        entries.append(
            {
                "index": index,
                "date": photo_date,
                "latitude": photo.gps_latitude,
                "longitude": photo.gps_longitude,
            }
        )

    timezone_by_index = resolver.batch_resolve_timezones(entries)
    photo_timezones = {
        id(photo): timezone_by_index[index] for index, photo in enumerate(photos)
    }

    stats: dict[str, int] = {}
    for timezone in photo_timezones.values():
        stats[timezone] = stats.get(timezone, 0) + 1
    logger.info("Time zone distribution: %s", stats)
    return photo_timezones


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
        if not result.tz or not result.taken_at:
            logger.error(
                "Photo has no time zone/taken time; cannot write ledger entry: %s",
                photo.filename,
            )
            continue

        exif_datetime = photo.exif_datetime
        if exif_datetime is not None and exif_datetime.tzinfo is not None:
            exif_datetime = exif_datetime.replace(tzinfo=None)

        events.append(
            LedgerEvent(
                event=EVENT_UPLOADED,
                hash=photo.content_hash,
                rev=store.next_rev(photo.content_hash),
                host=host_id,
                ts=utc_now_iso(),
                name=result.remote_name,
                size=photo.size,
                src=photo.filename,
                exif_time=(exif_datetime.isoformat() if exif_datetime else None),
                tz=result.tz,
                taken_at=result.taken_at.isoformat(timespec="seconds").replace(
                    "+00:00", "Z"
                ),
                time_source=result.time_source,
            )
        )
    return events


def _process_batch(
    photos: list[PhotoFile],
    uploader: NASUploader,
    renamer: PhotoRenamer,
    resolver: TimezoneResolver,
    store: LedgerStore,
    ledger: LedgerClient,
    host_id: str,
    parallel_uploads: int,
) -> BatchStats:
    """上传一批照片并记录账本事件"""
    photo_timezones = _compute_timezones(photos, resolver)

    results = uploader.upload_files_detailed(
        photos,
        renamer.rename_photo,
        photo_timezones=photo_timezones,
        parallel=parallel_uploads,
    )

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
