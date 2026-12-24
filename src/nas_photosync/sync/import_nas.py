"""
NAS 已有照片迁移

扫描 NAS 上已有照片，生成 adopted 账本事件。该流程需要媒体重命名、
拍摄时间偏移解析与远程后端，放在 ``sync`` 层做编排，避免 ``ledger`` 反向依赖
``media``。

有远端 shell 的后端沿用 ``sha256sum + exiftool``；没有远端 shell 的后端
（例如 WebDAV）通过 :mod:`nas_photosync.sync.remote_scan` 逐文件流式下载，
在客户端计算哈希并解析 EXIF/容器时间。
"""

from __future__ import annotations

import json
import logging
import posixpath
from collections.abc import Collection, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nas_photosync.core.capture import CaptureCandidate, ResolvedCapture
from nas_photosync.core.events import (
    EVENT_ADOPTED,
    MAX_REV,
    STATE_PROCESSED,
    LedgerEvent,
    RevisionLimitError,
    utc_now_iso,
)
from nas_photosync.core.filenames import contains_control_character
from nas_photosync.core.media import (
    MEDIA_KIND_PHOTO,
    MEDIA_KIND_VIDEO,
    extension_of,
    media_kind,
)
from nas_photosync.ledger.client import LedgerClient
from nas_photosync.media.exif import parse_utc_offset
from nas_photosync.media.renamer import original_filename
from nas_photosync.media.timezone import CaptureTimeResolver
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.sync.remote_scan import ScannedMedia, scan_remote_media
from nas_photosync.target import (
    TEMP_DIR_NAME,
    RemoteBackend,
)

logger = logging.getLogger(__name__)


def _parse_exif_datetime(value: str | None) -> datetime | None:
    """解析 exiftool 的日期字符串（不含时区部分）"""
    if not value:
        return None
    text = value.strip()
    # exiftool 可能返回 "2026:11:21 15:27:40+08:00"
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _parse_file_modify_date(value: str | None) -> datetime | None:
    """解析 exiftool 的 FileModifyDate（可能带时区）"""
    if not value:
        return None
    text = value.strip()
    for fmt in (
        "%Y:%m:%d %H:%M:%S%z",
        "%Y:%m:%d %H:%M:%S",
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _supports_remote_shell(backend: object) -> bool:
    """
    判断后端是否声明远端 shell 支持

    兼容没有 ``capabilities`` 属性的旧测试替身：缺失时按支持处理。

    Args:
        backend: 目标后端对象

    Returns:
        ``True`` 表示使用远端 ``exiftool`` 路径
    """
    capabilities = getattr(backend, "capabilities", None)
    if capabilities is None:
        return True
    return bool(getattr(capabilities, "remote_shell", True))


def _always_parse_metadata(_relative: str) -> bool:
    """导入全部文件时都解析元数据"""
    return True


def _validate_photo_root(photo_root: str) -> str:
    """
    校验导入/采纳使用的照片根目录

    要求为非空绝对路径（POSIX 逻辑路径 ``/...`` 或宿主平台绝对路径）、
    不以 ``-`` 开头且不含控制字符/NUL，避免路径被目标端命令当作选项解析。

    Args:
        photo_root: 照片根目录字符串

    Returns:
        原样返回通过校验的路径

    Raises:
        ValueError: 路径为空、非绝对路径、以 ``-`` 开头或含控制字符
    """
    if not photo_root:
        raise ValueError("photo root must not be empty")
    if photo_root.startswith("-"):
        raise ValueError(f"photo root must not start with '-': {photo_root!r}")
    if contains_control_character(photo_root):
        raise ValueError(
            f"photo root contains control character or surrogate: {photo_root!r}"
        )
    if not (photo_root.startswith("/") or Path(photo_root).is_absolute()):
        raise ValueError(f"photo root must be an absolute path: {photo_root!r}")
    return photo_root


def _scan_with_remote_shell(
    backend: RemoteBackend,
    photo_root: str,
    *,
    extensions: Collection[str] | None = None,
    since: float | None = None,
    max_size: int | None = None,
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """
    使用远端 ``sha256sum`` 与 ``exiftool`` 收集哈希和元数据

    Args:
        backend: 支持远端 shell 的后端
        photo_root: 照片根目录
        extensions: 只导入这些扩展名
        since: 只导入修改时间不早于该时间戳的文件
        max_size: 只导入不超过该字节数的文件

    Returns:
        ``(相对路径到哈希的映射, 已准备的照片记录)``
    """
    photo_root = _validate_photo_root(photo_root)
    logger.info("Scanning NAS photos: %s", photo_root)
    if extensions is None and since is None and max_size is None:
        hashes = backend.hash_files(photo_root)
    else:
        hashes = backend.hash_files(
            photo_root,
            extensions=extensions,
            since=since,
            max_size=max_size,
        )
    logger.info("SHA-256 complete: %s files", len(hashes))

    logger.info("Reading EXIF: %s", photo_root)
    exif_output = backend.run_exiftool(photo_root, 1800)
    prepared = _prepare_remote_shell_records(photo_root, hashes, exif_output)
    return hashes, prepared


def _parse_exiftool_local_time(
    value: object,
    explicit_offset: object = None,
) -> tuple[datetime | None, int | None]:
    """
    解析 exiftool 日期字符串并提取可选 UTC 偏移

    Args:
        value: exiftool 字段值
        explicit_offset: 配套的 ``OffsetTime*`` 字段值

    Returns:
        ``(本地 naive 时间, 偏移分钟数)``；无法解析时返回 ``(None, None)``
    """
    if value is None:
        return None, None
    text = str(value).strip()
    if not text:
        return None, None
    for fmt in ("%Y:%m:%d %H:%M:%S%z", "%Y-%m-%d %H:%M:%S%z"):
        try:
            aware = datetime.strptime(text, fmt)
        except ValueError:
            continue
        offset = aware.utcoffset()
        offset_minutes = (
            int(offset.total_seconds() // 60) if offset is not None else None
        )
        return aware.replace(tzinfo=None), offset_minutes
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            local = datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
        offset_minutes = (
            parse_utc_offset(explicit_offset) if explicit_offset is not None else None
        )
        return local, offset_minutes
    return None, None


def _parse_exiftool_timestamp(value: object) -> float:
    """
    把 exiftool 文件修改时间转换为 Unix 时间戳

    Args:
        value: ``FileModifyDate`` 字段值

    Returns:
        Unix 时间戳；无法解析时返回 ``0.0``
    """
    if value is None:
        return 0.0
    text = str(value).strip()
    if not text:
        return 0.0
    try:
        parsed = datetime.strptime(text, "%Y:%m:%d %H:%M:%S%z")
        return parsed.timestamp()
    except ValueError:
        pass
    try:
        parsed = datetime.strptime(text[:19], "%Y:%m:%d %H:%M:%S")
        return parsed.replace(tzinfo=UTC).timestamp()
    except ValueError:
        return 0.0


def _prepare_remote_shell_records(
    photo_root: str,
    hashes: Mapping[str, str],
    exif_output: str,
) -> list[dict[str, Any]]:
    """
    解析远端 shell exiftool 输出并构造待建事件记录

    只处理 ``hashes`` 中出现的相对路径，忽略 ``.temp`` 目录与空 SourceFile
    条目；无法解析拍摄时间时按现有规则回退文件修改时间或纪元。

    Args:
        photo_root: 远端照片根目录（用于把 SourceFile 转为相对路径）
        hashes: 只准备这些相对路径的哈希映射
        exif_output: ``exiftool -j`` 的 stdout JSON 文本

    Returns:
        按相对路径排序的准备记录列表
    """
    exif_entries = json.loads(exif_output or "[]")
    exif_by_relative: dict[str, dict[str, Any]] = {}
    for entry in exif_entries:
        source = str(entry.get("SourceFile", ""))
        if not source:
            continue
        relative = posixpath.relpath(source, photo_root)
        if relative.split("/", 1)[0] == TEMP_DIR_NAME:
            continue
        exif_by_relative[relative] = entry

    prepared: list[dict[str, Any]] = []
    for index, (relative, content_hash) in enumerate(sorted(hashes.items())):
        entry = exif_by_relative.get(relative, {})
        kind = media_kind(extension_of(relative)) or MEDIA_KIND_PHOTO
        capture_local: datetime | None = None
        offset_minutes: int | None = None
        for time_key, offset_key in (
            ("DateTimeOriginal", "OffsetTimeOriginal"),
            ("CreateDate", "OffsetTimeDigitized"),
            ("ModifyDate", "OffsetTime"),
        ):
            capture_local, offset_minutes = _parse_exiftool_local_time(
                entry.get(time_key),
                entry.get(offset_key),
            )
            if capture_local is not None:
                break
        has_capture = capture_local is not None
        time_source = (
            ("container" if kind == MEDIA_KIND_VIDEO else "exif")
            if has_capture
            else "mtime"
        )
        make = str(entry.get("Make") or "").strip()
        model = str(entry.get("Model") or "").strip()
        serial = str(entry.get("SerialNumber") or "").strip()
        camera_key = "|".join(part for part in (make, model, serial) if part) or None
        gps_datetime = None
        gps_text = entry.get("GPSDateTime")
        if gps_text:
            for fmt in ("%Y:%m:%d %H:%M:%S%z", "%Y-%m-%d %H:%M:%S%z"):
                try:
                    gps_datetime = datetime.strptime(str(gps_text).strip(), fmt)
                    break
                except ValueError:
                    continue
        prepared.append(
            {
                "index": index,
                "relative": relative,
                "hash": content_hash,
                "kind": kind,
                "capture_local": capture_local,
                "capture_utc": None,
                "modification_time": _parse_exiftool_timestamp(
                    entry.get("FileModifyDate")
                ),
                "time_source": time_source,
                "explicit_offset_minutes": offset_minutes,
                "camera_key": camera_key,
                "gps_datetime": gps_datetime,
                "latitude": entry.get("GPSLatitude"),
                "longitude": entry.get("GPSLongitude"),
                "size": int(entry.get("FileSize") or 0),
            }
        )
    return prepared


def _prepared_from_scanned(records: list[ScannedMedia]) -> list[dict[str, Any]]:
    """
    把客户端扫描记录转换为统一的事件准备结构

    Args:
        records: 客户端扫描得到的媒体记录

    Returns:
        带连续 ``index`` 的照片记录列表
    """
    prepared: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        prepared.append(
            {
                "index": index,
                "relative": record.relative,
                "hash": record.content_hash,
                "kind": record.kind,
                "capture_local": record.capture_local,
                "capture_utc": record.capture_utc,
                "modification_time": record.modification_time,
                "time_source": record.time_source,
                "explicit_offset_minutes": record.explicit_offset_minutes,
                "camera_key": record.camera_key,
                "gps_datetime": record.gps_datetime,
                "latitude": record.latitude,
                "longitude": record.longitude,
                "size": record.size,
            }
        )
    return prepared


def _build_adopted_events(
    prepared: list[dict[str, Any]],
    store: LedgerStore,
    host_id: str,
    default_timezone: str,
) -> list[LedgerEvent]:
    """
    根据准备记录批量解析拍摄时间并构造 adopted 事件

    Args:
        prepared: 统一格式的照片准备记录
        store: 本地账本缓存
        host_id: 导入主机 ID
        default_timezone: 默认时区

    Returns:
        adopted 事件列表
    """
    resolver = CaptureTimeResolver(default_timezone=default_timezone)
    resolved: list[ResolvedCapture] = resolver.resolve_batch(
        [
            CaptureCandidate(
                local=item["capture_local"],
                utc=item["capture_utc"],
                modification_time=float(item["modification_time"]),
                time_source=str(item["time_source"]),
                gps_latitude=item["latitude"],
                gps_longitude=item["longitude"],
                gps_datetime=item["gps_datetime"],
                explicit_offset_minutes=item["explicit_offset_minutes"],
                camera_key=item["camera_key"],
            )
            for item in prepared
        ]
    )

    now = utc_now_iso()
    events: list[LedgerEvent] = []
    for item, capture in zip(prepared, resolved, strict=True):
        content_hash = str(item["hash"])
        relative = str(item["relative"])
        existing = store.get_photo(content_hash)
        if existing is None:
            rev = 1
        elif existing["state"] == STATE_PROCESSED:
            rev = int(existing["rev"])
        else:
            rev = int(existing["rev"]) + 1
        if rev > MAX_REV:
            raise RevisionLimitError(
                f"ledger revision limit reached for hash {content_hash} "
                f"(max rev {MAX_REV})"
            )

        events.append(
            LedgerEvent(
                event=EVENT_ADOPTED,
                hash=content_hash,
                rev=rev,
                host=host_id,
                ts=now,
                name=relative,
                size=int(item["size"]),
                src=original_filename(posixpath.basename(relative)),
                captured_local=capture.captured_local.isoformat(timespec="seconds"),
                captured_at_utc=capture.captured_at_utc.isoformat(
                    timespec="seconds"
                ).replace("+00:00", "Z"),
                utc_offset_minutes=capture.utc_offset_minutes,
                time_source=capture.time_source,
                offset_source=capture.offset_source,
                kind=str(item["kind"]),
                note="import-from-nas",
            )
        )
    return events


def _append_adopted_events(events: list[LedgerEvent], client: LedgerClient) -> int:
    """
    按账本分段上限追加 adopted 事件

    Args:
        events: 待写入事件
        client: 账本客户端

    Returns:
        写入的段数量
    """
    for start in range(0, len(events), client.paths.segment_max_events):
        client.append(events[start : start + client.paths.segment_max_events])
    return (
        len(events) + client.paths.segment_max_events - 1
    ) // client.paths.segment_max_events


def import_from_nas(
    backend: RemoteBackend,
    client: LedgerClient,
    store: LedgerStore,
    photo_root: str,
    default_timezone: str,
    host_id: str,
    *,
    extensions: Collection[str] | None = None,
    since: float | None = None,
    max_size: int | None = None,
) -> dict[str, int]:
    """
    扫描 NAS 上已有照片，生成 adopted 账本事件

    有远端 shell 的后端需要 NAS 上存在 ``sha256sum`` 和 ``exiftool``；
    无远端 shell 的后端（如 WebDAV）会逐个流式下载文件到本地临时文件，
    在客户端计算哈希并解析 EXIF/容器元数据，需要本地临时磁盘空间足以
    容纳单个最大文件。

    Args:
        backend: 远程后端
        client: 账本客户端
        store: 本地缓存
        photo_root: 照片根目录（CAMERA_PHOTOS）
        default_timezone: 默认时区
        host_id: 导入主机 ID
        extensions: 只导入这些扩展名；``None`` 表示全部文件
        since: 只导入修改时间不早于该 Unix 时间戳的文件
        max_size: 只导入不超过该字节数的文件

    Returns:
        统计信息
    """
    photo_root = _validate_photo_root(photo_root)
    if _supports_remote_shell(backend):
        hashes, prepared = _scan_with_remote_shell(
            backend,
            photo_root,
            extensions=extensions,
            since=since,
            max_size=max_size,
        )
    else:
        result = scan_remote_media(
            backend,
            photo_root,
            default_timezone,
            extensions=extensions,
            since=since,
            max_size=max_size,
            metadata_predicate=_always_parse_metadata,
        )
        hashes = result.hashes
        prepared = _prepared_from_scanned(result.metadata)

    events = _build_adopted_events(prepared, store, host_id, default_timezone)
    segments = _append_adopted_events(events, client)
    store.mark_present(set(hashes.keys()))
    logger.info(
        "Migration complete: %s hashes, %s events",
        len(hashes),
        len(events),
    )
    return {
        "hashes": len(hashes),
        "events": len(events),
        "segments": segments,
    }


def adopt_unknown_from_nas(
    backend: RemoteBackend,
    client: LedgerClient,
    store: LedgerStore,
    photo_root: str,
    default_timezone: str,
    host_id: str,
    *,
    unknown_hashes: Mapping[str, str],
    scanned_hashes: Mapping[str, str],
) -> dict[str, int]:
    """
    为支持远端 shell 后端的审计采纳未知路径生成 adopted 事件

    供 ``audit --hash --adopt`` 的 local/SFTP 路径使用：复用审计阶段已计算
    的远端文件哈希，只对 ``unknown_hashes`` 中的未登记相对路径读取元数据并
    生成 ``adopted`` 事件，已登记路径不会重复追加事件。``scanned_hashes``
    仅用于统计与保持与既有采纳路径一致的 ``mark_present`` 更新语义。

    Args:
        backend: 支持远端 shell 的后端
        client: 账本客户端
        store: 本地缓存
        photo_root: 照片根目录（CAMERA_PHOTOS）
        default_timezone: 默认时区
        host_id: 导入主机 ID
        unknown_hashes: 仅需采纳的未知相对路径到 SHA-256 映射
        scanned_hashes: 本次审计扫描到的全部过滤后相对路径到哈希映射

    Returns:
        统计信息（``hashes`` 为扫描数量，``events`` 为采纳事件数，
        ``segments`` 为写入段数）
    """
    photo_root = _validate_photo_root(photo_root)
    events: list[LedgerEvent] = []
    if unknown_hashes:
        logger.info(
            "Reading EXIF for unknown files: %s (%s files)",
            photo_root,
            len(unknown_hashes),
        )
        exif_output = backend.run_exiftool(photo_root, 1800)
        prepared = _prepare_remote_shell_records(
            photo_root,
            unknown_hashes,
            exif_output,
        )
        events = _build_adopted_events(prepared, store, host_id, default_timezone)
    segments = _append_adopted_events(events, client)
    store.mark_present(set(scanned_hashes.keys()))
    logger.info(
        "Unknown adoption complete: %s scanned, %s adopted",
        len(scanned_hashes),
        len(events),
    )
    return {
        "hashes": len(scanned_hashes),
        "events": len(events),
        "segments": segments,
    }


def scan_and_adopt_unknown(
    backend: RemoteBackend,
    client: LedgerClient,
    store: LedgerStore,
    photo_root: str,
    default_timezone: str,
    host_id: str,
    *,
    known_names: Collection[str],
    extensions: Collection[str] | None = None,
    since: float | None = None,
    max_size: int | None = None,
) -> tuple[dict[str, str], dict[str, int]]:
    """
    单次流式扫描远端文件，计算全部哈希并只采纳未知路径

    供无远端 shell 后端的 ``audit --hash --adopt`` 使用：每个候选文件只
    下载一次，所有文件都计算 SHA-256，只有不在 ``known_names`` 中的文件
    才额外解析元数据并生成 adopted 事件，避免重复下载整个照片库。

    Args:
        backend: 无远端 shell 的后端
        client: 账本客户端
        store: 本地缓存
        photo_root: 照片根目录
        default_timezone: 默认时区
        host_id: 导入主机 ID
        known_names: 账本中已知的相对路径集合
        extensions: 只处理这些扩展名
        since: 只处理修改时间不早于该 Unix 时间戳的文件
        max_size: 只处理不超过该字节数的文件

    Returns:
        ``(全部候选文件哈希, 采纳统计)``
    """
    photo_root = _validate_photo_root(photo_root)
    known = set(known_names)

    def should_parse(relative: str) -> bool:
        """只对账本未知路径读取元数据"""
        return relative not in known

    result = scan_remote_media(
        backend,
        photo_root,
        default_timezone,
        extensions=extensions,
        since=since,
        max_size=max_size,
        metadata_predicate=should_parse,
    )
    prepared = _prepared_from_scanned(result.metadata)
    events = _build_adopted_events(prepared, store, host_id, default_timezone)
    segments = _append_adopted_events(events, client)
    store.mark_present(set(result.hashes.keys()))
    logger.info(
        "Remote scan complete: %s hashes, %s adopted events",
        len(result.hashes),
        len(events),
    )
    return result.hashes, {
        "hashes": len(result.hashes),
        "events": len(events),
        "segments": segments,
    }
