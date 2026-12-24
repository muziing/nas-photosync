"""
无远端 shell 的客户端远端扫描

通过 ``list_files`` 与 ``download_file`` 枚举并流式下载远端照片：在本地
临时文件中计算 SHA-256，并按现有 ``media`` 解析器读取拍摄时间与 GPS。
该流程供 WebDAV 等不支持远端 shell 的后端执行 ``ledger import`` 与
``audit --hash --adopt``，不依赖服务端哈希或 ``exiftool``。

远端文件只下载一次；临时文件逐个删除，任一网络/认证/写盘错误都会中止
扫描，由调用方决定是否写入账本事件。
"""

from __future__ import annotations

import hashlib
import inspect
import logging
import os
import posixpath
import tempfile
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from nas_photosync.core.media import (
    HEIF_EXTENSIONS,
    MEDIA_KIND_PHOTO,
    MEDIA_KIND_VIDEO,
    VIDEO_EXTENSIONS,
    extension_of,
    media_kind,
)
from nas_photosync.media import exif, metadata
from nas_photosync.target.contracts import (
    RemoteBackend,
    RemoteFile,
    TargetError,
    TargetNotFoundError,
    TargetUnavailableError,
)

logger = logging.getLogger(__name__)

# 本地哈希与临时文件读取的块大小
_CHUNK_SIZE = 1024 * 1024

# 单文件下载硬上限：不依赖服务端自报大小，避免恶意/异常响应无限增长
MAX_REMOTE_DOWNLOAD_BYTES = 32 * 1024 * 1024 * 1024


@dataclass(frozen=True)
class ScannedMedia:
    """客户端扫描得到的单个媒体哈希与元数据"""

    relative: str
    """相对于照片根目录的 POSIX 路径"""

    content_hash: str
    """下载内容计算得到的 SHA-256"""

    size: int
    """实际下载字节数"""

    kind: str
    """媒体类型：``photo`` 或 ``video``"""

    capture_local: datetime | None
    """文件提供的本地 naive 时间；无则 ``None``"""

    capture_utc: datetime | None
    """容器提供的 UTC 绝对时刻；无则 ``None``"""

    modification_time: float
    """远端文件修改时间戳，作为时间缺失时的最后回退"""

    explicit_offset_minutes: int | None
    """文件显式写入的 UTC 偏移分钟数"""

    camera_key: str | None
    """用于会话偏移继承的相机标识"""

    gps_datetime: datetime | None
    """GPS UTC 时间"""

    time_source: str
    """时间来源：``exif`` / ``container`` / ``mtime``"""

    latitude: float | None
    """GPS 纬度；仅照片 EXIF 可能提供"""

    longitude: float | None
    """GPS 经度；仅照片 EXIF 可能提供"""


@dataclass(frozen=True)
class RemoteScanResult:
    """一次客户端远端扫描的结果"""

    hashes: dict[str, str]
    """相对路径到 SHA-256 的映射（包含所有候选文件）"""

    metadata: list[ScannedMedia]
    """按条件解析元数据的文件记录（按相对路径排序）"""


def filter_candidates(
    files: Collection[RemoteFile],
    *,
    extensions: Collection[str] | None = None,
    since: float | None = None,
    max_size: int | None = None,
) -> list[RemoteFile]:
    """
    按审计过滤条件筛选远端候选文件

    过滤规则与后端 ``hash_files`` 保持一致，确保导入/采纳前就能跳过
    不需要下载的文件。

    Args:
        files: ``list_files`` 返回的文件列表
        extensions: 允许的扩展名集合；``None`` 表示不按扩展名过滤
        since: 只保留修改时间不早于该时间戳的文件；mtime 缺失时保留
        max_size: 只保留不超过该字节数的文件

    Returns:
        过滤后的文件列表，按相对路径排序
    """
    allowed = {item.lower() for item in extensions} if extensions else None
    candidates: list[RemoteFile] = []
    for item in files:
        if allowed is not None and extension_of(item.path) not in allowed:
            continue
        if since is not None and item.mtime is not None and item.mtime < since:
            continue
        if max_size is not None and item.size > max_size:
            continue
        candidates.append(item)
    return sorted(candidates, key=lambda entry: entry.path)


def _create_temp_path(remote_relative: str) -> Path:
    """
    创建权限受限的本地临时文件路径

    Args:
        remote_relative: 远端相对路径，用于保留扩展名以便元数据分发

    Returns:
        已创建的空临时文件路径
    """
    suffix = Path(remote_relative).suffix
    descriptor, name = tempfile.mkstemp(prefix="nas-photosync-remote-", suffix=suffix)
    os.close(descriptor)
    return Path(name)


def _hash_local_file(
    path: Path,
    *,
    max_bytes: int | None = None,
) -> tuple[str, int]:
    """
    流式计算本地临时文件的 SHA-256 与实际大小

    Args:
        path: 本地文件路径
        max_bytes: 可选读取字节上限；超限时中止并抛出
            :class:`TargetUnavailableError`

    Returns:
        ``(小写十六进制摘要, 字节数)``

    Raises:
        TargetUnavailableError: 实际读取字节数超过 ``max_bytes``
    """
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK_SIZE), b""):
            size += len(chunk)
            if max_bytes is not None and size > max_bytes:
                raise TargetUnavailableError(
                    f"Local downloaded file exceeded size limit of {max_bytes} "
                    f"bytes: {path.name}"
                )
            digest.update(chunk)
    return digest.hexdigest(), size


def _accepts_max_bytes(backend: RemoteBackend) -> bool:
    """
    检查后端 ``download_file`` 是否支持 ``max_bytes`` 关键字参数

    兼容未跟进新契约的测试/第三方后端：不支持时退回两参数调用，并在
    下载后检查实际文件大小。

    Args:
        backend: 远端后端

    Returns:
        ``True`` 表示可传入 ``max_bytes``
    """
    try:
        parameters = inspect.signature(backend.download_file).parameters
    except (TypeError, ValueError):
        return False
    if "max_bytes" in parameters:
        return True
    return any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    )


def _download_with_limit(
    backend: RemoteBackend,
    remote_path: str,
    temp_path: Path,
    max_bytes: int,
) -> int:
    """
    调用后端下载并在支持时将硬上限传入后端

    Args:
        backend: 远端后端
        remote_path: 远端路径
        temp_path: 本地临时文件
        max_bytes: 允许下载的最大字节数

    Returns:
        后端报告的写入字节数
    """
    if _accepts_max_bytes(backend):
        return backend.download_file(remote_path, temp_path, max_bytes=max_bytes)
    return backend.download_file(remote_path, temp_path)


def _fallback_scanned_media(
    item: RemoteFile,
    content_hash: str,
    size: int,
) -> ScannedMedia:
    """
    在元数据解析失败时构造 mtime 回退记录

    Args:
        item: 远端文件项
        content_hash: 内容 SHA-256
        size: 实际下载字节数

    Returns:
        使用 mtime 回退的 :class:`ScannedMedia`
    """
    ext = extension_of(item.path)
    kind = media_kind(ext) or MEDIA_KIND_PHOTO
    return ScannedMedia(
        relative=item.path,
        content_hash=content_hash,
        size=size,
        kind=kind,
        capture_local=None,
        capture_utc=None,
        modification_time=item.mtime if item.mtime is not None else 0.0,
        explicit_offset_minutes=None,
        camera_key=None,
        gps_datetime=None,
        time_source="mtime",
        latitude=None,
        longitude=None,
    )


def _read_scanned_media(
    temp_path: Path,
    item: RemoteFile,
    content_hash: str,
    size: int,
) -> ScannedMedia:
    """
    从下载后的临时文件读取媒体元数据

    Args:
        temp_path: 含正确扩展名的本地临时文件
        item: 远端文件项（提供相对路径与 mtime）
        content_hash: 内容 SHA-256
        size: 实际下载字节数

    Returns:
        :class:`ScannedMedia`

    Raises:
        Exception: 媒体解析器的意外错误由调用方降级处理
    """
    ext = extension_of(item.path)
    kind = media_kind(ext) or MEDIA_KIND_PHOTO
    capture_local: datetime | None = None
    capture_utc: datetime | None = None
    offset_minutes: int | None = None
    camera_key: str | None = None
    gps_datetime: datetime | None = None
    latitude: float | None = None
    longitude: float | None = None

    if ext in HEIF_EXTENSIONS:
        info = metadata.read_media_info(temp_path)
        if info is not None:
            capture_local = info.datetime_original
            offset_minutes = info.utc_offset_minutes
            make = info.make or ""
            model = info.model or ""
            camera_key = f"{make}|{model}" if make or model else None
    elif ext in VIDEO_EXTENSIONS:
        capture = metadata.read_capture_datetime(temp_path)
        if capture is not None and capture.tzinfo is not None:
            capture_utc = capture.astimezone(UTC)
        else:
            capture_local = capture
    else:
        photo_info = exif.read_photo_exif(temp_path)
        capture_local = photo_info.datetime_original
        offset_minutes = photo_info.utc_offset_minutes
        gps_datetime = photo_info.gps_datetime
        latitude = photo_info.gps_latitude
        longitude = photo_info.gps_longitude
        camera_key = photo_info.camera_key

    has_capture = capture_local is not None or capture_utc is not None
    time_source = (
        ("container" if kind == MEDIA_KIND_VIDEO else "exif")
        if has_capture
        else "mtime"
    )
    return ScannedMedia(
        relative=item.path,
        content_hash=content_hash,
        size=size,
        kind=kind,
        capture_local=capture_local,
        capture_utc=capture_utc,
        modification_time=item.mtime if item.mtime is not None else 0.0,
        explicit_offset_minutes=offset_minutes,
        camera_key=camera_key,
        gps_datetime=gps_datetime,
        time_source=time_source,
        latitude=latitude,
        longitude=longitude,
    )


def _parse_scanned_media(
    temp_path: Path,
    item: RemoteFile,
    content_hash: str,
    size: int,
) -> ScannedMedia:
    """
    读取元数据并在解析异常时降级为 mtime

    Args:
        temp_path: 本地临时文件
        item: 远端文件项
        content_hash: 内容 SHA-256
        size: 实际下载字节数

    Returns:
        :class:`ScannedMedia`
    """
    try:
        return _read_scanned_media(temp_path, item, content_hash, size)
    except Exception as exc:  # noqa: BLE001 - 单个文件元数据失败应降级而非中止
        logger.warning("Failed to parse downloaded metadata for %s: %s", item.path, exc)
        return _fallback_scanned_media(item, content_hash, size)


def scan_remote_media(
    backend: RemoteBackend,
    photo_root: str,
    default_timezone: str,
    *,
    extensions: Collection[str] | None = None,
    since: float | None = None,
    max_size: int | None = None,
    metadata_predicate: Callable[[str], bool] | None = None,
    max_download_bytes: int | None = None,
) -> RemoteScanResult:
    """
    逐个流式下载远端候选文件，计算哈希并按需读取元数据

    每个文件只调用一次 ``download_file``；临时文件在单个文件处理后立即
    删除。被过滤条件排除的文件不会下载。单文件实际下载大小受硬上限约束，
    不依赖服务端自报的 ``RemoteFile.size``；超过上限时记录英文错误并安全
    失败。单一文件在列举后消失（404）时跳过并记录 warning；认证、权限、
    网络或本地写盘错误会中止扫描。

    Args:
        backend: 远端后端
        photo_root: 照片根目录
        default_timezone: 配置的默认 IANA 时区
        extensions: 允许的扩展名集合
        since: 只处理修改时间不早于该时间戳的文件
        max_size: 只处理不超过该字节数的文件
        metadata_predicate: 判断某相对路径是否需要解析元数据；``None``
            表示只计算哈希
        max_download_bytes: 可选单文件下载硬上限；``None`` 使用
            :data:`MAX_REMOTE_DOWNLOAD_BYTES`

    Returns:
        :class:`RemoteScanResult`

    Raises:
        TargetError: 目标端认证、权限、网络、服务端错误或超过下载大小上限
        OSError: 本地临时文件读写失败
    """
    hard_limit = (
        MAX_REMOTE_DOWNLOAD_BYTES
        if max_download_bytes is None
        else max(0, int(max_download_bytes))
    )
    if max_size is not None:
        hard_limit = min(hard_limit, max(0, int(max_size)))
    candidates = filter_candidates(
        backend.list_files(photo_root),
        extensions=extensions,
        since=since,
        max_size=max_size,
    )
    metadata_count = 0
    if metadata_predicate is not None:
        metadata_count = sum(1 for item in candidates if metadata_predicate(item.path))
    logger.info(
        "Computing remote SHA-256 by streaming downloads under %s: %s file(s)",
        photo_root,
        len(candidates),
    )
    if metadata_count:
        logger.info(
            "Reading metadata from %s downloaded file(s); temporary disk space "
            "must fit the largest file",
            metadata_count,
        )

    hashes: dict[str, str] = {}
    records: list[ScannedMedia] = []
    for item in candidates:
        if item.size > hard_limit:
            logger.error(
                "Remote file %s listed size %s exceeds download size limit %s bytes",
                item.path,
                item.size,
                hard_limit,
            )
            raise TargetUnavailableError(
                f"Remote file {item.path} exceeds download size limit of "
                f"{hard_limit} bytes"
            )
        remote_path = posixpath.join(photo_root, item.path)
        temp_path = _create_temp_path(item.path)
        try:
            written = _download_with_limit(backend, remote_path, temp_path, hard_limit)
            downloaded_size = temp_path.stat().st_size
            if downloaded_size > hard_limit or written > hard_limit:
                logger.error(
                    "Remote file %s exceeded download size limit "
                    "(listed %s, reported %s, actual %s, limit %s bytes)",
                    item.path,
                    item.size,
                    written,
                    downloaded_size,
                    hard_limit,
                )
                raise TargetUnavailableError(
                    f"Remote file {item.path} exceeded download size limit of "
                    f"{hard_limit} bytes"
                )
            digest, actual_size = _hash_local_file(temp_path, max_bytes=hard_limit)
            if written != actual_size:
                logger.warning(
                    "Downloaded byte count mismatch for %s: reported %s, read %s",
                    item.path,
                    written,
                    actual_size,
                )
            if item.size != actual_size:
                logger.warning(
                    "Remote size mismatch for %s: listed %s bytes, downloaded %s bytes",
                    item.path,
                    item.size,
                    actual_size,
                )
            hashes[item.path] = digest
            if metadata_predicate is not None and metadata_predicate(item.path):
                records.append(
                    _parse_scanned_media(temp_path, item, digest, actual_size)
                )
        except TargetNotFoundError:
            logger.warning(
                "Skipping disappeared remote file during scan: %s", item.path
            )
            continue
        except (TargetError, OSError) as exc:
            logger.error("Failed to download remote file %s: %s", item.path, exc)
            raise
        finally:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError as exc:
                logger.debug(
                    "Failed to remove temporary scan file %s: %s", temp_path, exc
                )
    return RemoteScanResult(hashes=hashes, metadata=records)
