"""
视频容器识别与创建时间读取

消费级相机视频通常是 MP4/MOV/M4V（ISO BMFF）或 MTS/M2TS（MPEG-TS）。
本模块提供：

- 文件头校验，供 strict 卡识别使用；
- MP4/MOV/M4V ``moov/mvhd`` 创建时间解析，避免为了时间而读取整个大文件；
- MTS/M2TS 暂不解析容器时间，调用方回退文件 mtime。

不做视频解码、转码、缩略图或专业格式解析。
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nas_photosync.media.bmff import (
    find_box,
    iter_boxes,
    read_ftyp_brands,
    read_payload,
)
from nas_photosync.media.exif import ExifInfo
from nas_photosync.media.formats import VIDEO_EXTENSIONS

logger = logging.getLogger(__name__)

# 常见消费级视频 BMFF 品牌；专业格式品牌不在本表
VIDEO_BRANDS = frozenset(
    {
        b"isom",
        b"iso2",
        b"iso3",
        b"iso4",
        b"iso5",
        b"iso6",
        b"mp41",
        b"mp42",
        b"avc1",
        b"M4V ",
        b"M4VH",
        b"M4VP",
        b"qt  ",
        b"3gp4",
        b"3gp5",
        b"3g2a",
        b"XAVC",
    }
)

# BMFF 时间戳纪元：1904-01-01 00:00:00 UTC
BMFF_EPOCH = datetime(1904, 1, 1, tzinfo=UTC)

# 只读取文件头用于 MPEG-TS 同步字节判断
TS_PROBE_BYTES = 400


def _is_ts_header(path: Path) -> bool:
    """
    判断文件是否具有 MPEG-TS/M2TS 同步字节

    Args:
        path: 文件路径

    Returns:
        是否为 188 字节 TS 或 192 字节 M2TS 结构
    """
    try:
        with open(path, "rb") as handle:
            data = handle.read(TS_PROBE_BYTES)
    except OSError:
        return False
    # 188 字节 TS：连续两个包以 0x47 开始
    if len(data) >= 188 and data[0] == 0x47 and data[188] == 0x47:
        return True
    # 192 字节 M2TS：4 字节时间戳前缀，之后是 0x47
    return bool(len(data) >= 196 and data[4] == 0x47 and data[196] == 0x47)


def is_video_header(path: Path, extension: str) -> bool:
    """
    校验视频文件头

    Args:
        path: 文件路径
        extension: 小写扩展名

    Returns:
        MP4/MOV/M4V 检查 ``ftyp`` 品牌，MTS/M2TS 检查同步字节
    """
    ext = extension.lower()
    if not ext.startswith("."):
        ext = f".{ext}"
    if ext not in VIDEO_EXTENSIONS:
        return False
    if ext in {".mts", ".m2ts"}:
        return _is_ts_header(path)
    brands = read_ftyp_brands(path)
    return bool(brands & VIDEO_BRANDS)


def _parse_mvhd(payload: bytes) -> datetime | None:
    """
    解析 ``mvhd`` 负载中的创建时间

    Args:
        payload: ``mvhd`` 盒子负载

    Returns:
        带 UTC 时区的创建时间；版本不支持、时间戳为 0 或明显异常时返回
        ``None``
    """
    if len(payload) < 8:
        return None
    version = payload[0]
    if version == 1:
        if len(payload) < 12:
            return None
        seconds = int.from_bytes(payload[4:12], "big")
    elif version == 0:
        seconds = int.from_bytes(payload[4:8], "big")
    else:
        return None
    if seconds <= 0:
        return None

    try:
        created = BMFF_EPOCH + timedelta(seconds=seconds)
    except OverflowError:
        return None
    if not 1970 <= created.year <= 3000:
        return None
    return created


def read_creation_time(path: Path) -> datetime | None:
    """
    读取 MP4/MOV/M4V 的容器创建时间

    只遍历顶层与 ``moov`` 内的盒子头，不读取 ``mdat`` 媒体数据；``moov``
    位于文件末尾时也能通过 seek 定位。

    Args:
        path: 视频文件路径

    Returns:
        带 UTC 时区的创建时间；MTS/M2TS、无 ``mvhd`` 或解析失败时返回
        ``None``
    """
    try:
        with open(path, "rb") as handle:
            file_size = path.stat().st_size
            moov = find_box(handle, 0, file_size, b"moov", file_size=file_size)
            if moov is None:
                return None
            mvhd = find_box(
                handle,
                moov.payload_offset,
                moov.offset + moov.size,
                b"mvhd",
                file_size=file_size,
            )
            if mvhd is None:
                return None
            payload = read_payload(handle, mvhd, limit=64)
    except OSError as exc:
        logger.debug("Failed to read video creation time %s: %s", path, exc)
        return None
    return _parse_mvhd(payload)


def read_video_info(path: Path) -> ExifInfo | None:
    """
    读取视频的容器时间摘要

    Args:
        path: 视频文件路径

    Returns:
        只包含 ``datetime_original`` 的 :class:`ExifInfo`；无法读取时返回
        ``None``
    """
    created = read_creation_time(path)
    if created is None:
        return None
    return ExifInfo(datetime_original=created)


def iter_top_level_boxes(path: Path) -> list[bytes]:
    """
    返回顶层盒子类型列表，供测试与诊断使用

    Args:
        path: BMFF 文件路径

    Returns:
        盒子类型列表；读取失败时为空列表
    """
    try:
        with open(path, "rb") as handle:
            file_size = path.stat().st_size
            return [
                box.type
                for box in iter_boxes(handle, 0, file_size, file_size=file_size)
            ]
    except OSError:
        return []
