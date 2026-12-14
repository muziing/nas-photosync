"""
HEIF/HEIC/HIF 元数据读取

只做传输级支持需要的两件事：

- 校验 ISO BMFF ``ftyp`` 品牌，判断扩展名为 HEIF 的文件是否真的有
  合法容器头；
- 从 ``meta/iinf/iloc`` 中定位 Exif item，把内嵌 TIFF 数据交给
  ``exifread`` 读取拍摄时间与相机型号。

不做 HEIF 解码、缩略图、HDR 色调映射或多图序列处理。
"""

from __future__ import annotations

import io
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

import exifread

from nas_photosync.media.bmff import (
    Box,
    box_brands,
    find_box,
    iter_boxes,
    read_box_header,
    read_ftyp_brands,
    read_payload,
)
from nas_photosync.media.exif import ExifInfo, exif_info_from_tags

logger = logging.getLogger(__name__)

# 常见 HEIF 主品牌/兼容品牌；不含 AVIF 与 Canon CR3 的 crx
HEIF_BRANDS = frozenset(
    {
        b"heic",
        b"heix",
        b"hevc",
        b"hevx",
        b"heim",
        b"heis",
        b"hevm",
        b"hevs",
        b"mif1",
        b"mif2",
        b"msf1",
    }
)

# Exif item 通常很小；限制读取上限，避免异常文件把整个视频/图片读入内存
MAX_EXIF_ITEM_BYTES = 4 * 1024 * 1024


def is_heif_header(path: Path) -> bool:
    """
    校验文件是否具有 HEIF 容器头

    Args:
        path: 文件路径

    Returns:
        ``ftyp`` 品牌属于 HEIF 集合时返回 ``True``
    """
    brands = read_ftyp_brands(path)
    return bool(brands & HEIF_BRANDS)


def ftyp_brands(path: Path) -> frozenset[bytes]:
    """
    读取 HEIF 文件的品牌集合，供诊断与测试使用

    Args:
        path: 文件路径

    Returns:
        ``ftyp`` 品牌集合；读取失败时为空集合
    """
    return read_ftyp_brands(path)


def _parse_infe(box: Box, handle: BinaryIO) -> tuple[int, bytes] | None:
    """
    解析 ``infe`` 盒子，提取 item_ID 与 item_type

    Args:
        box: ``infe`` 盒子
        handle: 已打开的文件对象

    Returns:
        ``(item_id, item_type)``；版本不支持或数据不足时返回 ``None``
    """
    payload = read_payload(handle, box, limit=256)
    if len(payload) < 4:
        return None
    version = payload[0]
    offset = 4
    if version in (2, 3):
        id_size = 2 if version == 2 else 4
        if len(payload) < offset + id_size + 2 + 4:
            return None
        item_id = int.from_bytes(payload[offset : offset + id_size], "big")
        offset += id_size + 2
        item_type = payload[offset : offset + 4]
        return item_id, item_type
    return None


def _find_exif_item_ids(handle: BinaryIO, meta: Box, file_size: int) -> list[int]:
    """
    从 ``iinf`` 中查找所有 Exif item ID

    Args:
        handle: 已打开的文件对象
        meta: ``meta`` 盒子
        file_size: 文件总大小

    Returns:
        Exif item ID 列表
    """
    children_start = meta.payload_offset + 4  # meta 是 FullBox
    iinf = find_box(
        handle,
        children_start,
        meta.offset + meta.size,
        b"iinf",
        file_size=file_size,
    )
    if iinf is None:
        return []

    payload = read_payload(handle, iinf, limit=4096)
    if len(payload) < 6:
        return []
    version = payload[0]
    offset = 4
    count_size = 2 if version == 0 else 4
    if len(payload) < offset + count_size:
        return []
    item_count = int.from_bytes(payload[offset : offset + count_size], "big")
    offset += count_size
    if item_count <= 0 or item_count > 10000:
        return []

    result: list[int] = []
    entries_start = iinf.payload_offset + offset
    entries = iter_boxes(
        handle,
        entries_start,
        iinf.offset + iinf.size,
        file_size=file_size,
    )
    for entry in entries:
        if entry.type != b"infe":
            continue
        parsed = _parse_infe(entry, handle)
        if parsed is None:
            continue
        item_id, item_type = parsed
        if item_type == b"Exif":
            result.append(item_id)
    return result


def _parse_iloc_entry(
    payload: bytes,
    offset: int,
    *,
    version: int,
    id_size: int,
    offset_size: int,
    length_size: int,
    base_offset_size: int,
    index_size: int,
) -> tuple[int, int, int, int, int, int]:
    """
    解析一条 ``iloc`` 记录

    Returns:
        ``(item_id, construction_method, base_offset, extent_offset,
        extent_length, next_offset)``；数据不足时抛出 ``ValueError``
    """
    need = offset + id_size + 2
    if version in (1, 2):
        need += 2
    need += 2 + base_offset_size + 2
    if len(payload) < need:
        raise ValueError("truncated iloc entry")

    item_id = int.from_bytes(payload[offset : offset + id_size], "big")
    offset += id_size
    if version in (1, 2):
        construction = int.from_bytes(payload[offset : offset + 2], "big") & 0x0F
        offset += 2
    else:
        construction = 0
    offset += 2  # data_reference_index
    base_offset = int.from_bytes(payload[offset : offset + base_offset_size], "big")
    offset += base_offset_size
    extent_count = int.from_bytes(payload[offset : offset + 2], "big")
    offset += 2
    if extent_count <= 0:
        raise ValueError("iloc entry has no extent")
    if version in (1, 2) and index_size > 0:
        offset += index_size
    if len(payload) < offset + offset_size + length_size:
        raise ValueError("truncated iloc extent")

    extent_offset = int.from_bytes(payload[offset : offset + offset_size], "big")
    offset += offset_size
    extent_length = int.from_bytes(payload[offset : offset + length_size], "big")
    offset += length_size
    return (
        item_id,
        construction,
        base_offset,
        extent_offset,
        extent_length,
        offset,
    )


def _parse_iloc(
    handle: BinaryIO,
    box: Box,
) -> dict[int, tuple[int, int, int]]:
    """
    解析 ``iloc`` 盒子为 item -> (construction, offset, length)

    Args:
        handle: 已打开的文件对象
        box: ``iloc`` 盒子

    Returns:
        位置映射；格式不支持时返回空字典
    """
    payload = read_payload(handle, box, limit=1024 * 1024)
    if len(payload) < 8:
        return {}
    version = payload[0]
    if version not in (0, 1, 2):
        return {}
    offset = 4
    sizes = payload[offset]
    offset_size = sizes >> 4
    length_size = sizes & 0x0F
    offset += 1
    sizes = payload[offset]
    base_offset_size = sizes >> 4
    index_size = sizes & 0x0F if version in (1, 2) else 0
    offset += 1

    count_size = 2 if version < 2 else 4
    if len(payload) < offset + count_size:
        return {}
    item_count = int.from_bytes(payload[offset : offset + count_size], "big")
    offset += count_size
    if item_count <= 0 or item_count > 10000:
        return {}

    id_size = 2 if version < 2 else 4
    result: dict[int, tuple[int, int, int]] = {}
    for _ in range(item_count):
        try:
            (
                item_id,
                construction,
                base_offset,
                extent_offset,
                extent_length,
                offset,
            ) = _parse_iloc_entry(
                payload,
                offset,
                version=version,
                id_size=id_size,
                offset_size=offset_size,
                length_size=length_size,
                base_offset_size=base_offset_size,
                index_size=index_size,
            )
        except ValueError:
            break
        result[item_id] = (
            construction,
            base_offset + extent_offset,
            extent_length,
        )
    return result


def _read_exif_item(
    handle: BinaryIO,
    meta: Box,
    item_id: int,
    *,
    file_size: int,
) -> bytes | None:
    """
    读取指定 Exif item 的 TIFF 数据

    Args:
        handle: 已打开的文件对象
        meta: ``meta`` 盒子
        item_id: Exif item ID
        file_size: 文件总大小

    Returns:
        TIFF 字节；无法定位或读取时返回 ``None``
    """
    iloc = find_box(
        handle,
        meta.payload_offset + 4,
        meta.offset + meta.size,
        b"iloc",
        file_size=file_size,
    )
    if iloc is None:
        return None
    locations = _parse_iloc(handle, iloc)
    location = locations.get(item_id)
    if location is None:
        return None
    construction, absolute_offset, length = location
    if length <= 0 or length > MAX_EXIF_ITEM_BYTES:
        return None

    idat = find_box(
        handle,
        meta.payload_offset + 4,
        meta.offset + meta.size,
        b"idat",
        file_size=file_size,
    )
    if construction == 1:
        if idat is None:
            return None
        payload_offset = idat.payload_offset + absolute_offset
    elif construction == 0:
        payload_offset = absolute_offset
    else:
        return None

    if payload_offset < 0 or payload_offset + length > file_size:
        return None
    handle.seek(payload_offset)
    data = handle.read(length)
    if len(data) < 6:
        return None
    # Exif item 前 4 字节是 TIFF 头相对“4 字节偏移字段之后”的偏移
    tiff_offset = int.from_bytes(data[:4], "big")
    start = 4 + tiff_offset
    if start >= len(data):
        return None
    return data[start:]


def _exif_info_from_tiff(tiff_data: bytes) -> ExifInfo | None:
    """
    使用 exifread 解析内嵌 TIFF 数据

    Args:
        tiff_data: TIFF/EXIF 字节

    Returns:
        :class:`ExifInfo`；解析失败时返回 ``None``
    """
    try:
        tags: dict[str, Any] = exifread.process_file(
            io.BytesIO(tiff_data),
            details=False,
            extract_thumbnail=False,
        )
    except Exception as exc:  # noqa: BLE001 - 第三方解析异常类型较多
        logger.debug("Failed to parse HEIF EXIF item: %s", exc)
        return None
    return exif_info_from_tags(tags)


def read_heif_info(path: Path) -> ExifInfo | None:
    """
    读取 HEIF 文件内嵌的 EXIF 摘要

    Args:
        path: HEIF 文件路径

    Returns:
        :class:`ExifInfo`；无 EXIF 或容器结构不支持时返回 ``None``
    """
    try:
        with open(path, "rb") as handle:
            file_size = path.stat().st_size
            brands = box_brands_from_handle(handle, file_size)
            if not brands & HEIF_BRANDS:
                return None
            meta = find_box(handle, 0, file_size, b"meta", file_size=file_size)
            if meta is None:
                return None
            for item_id in _find_exif_item_ids(handle, meta, file_size):
                tiff_data = _read_exif_item(
                    handle,
                    meta,
                    item_id,
                    file_size=file_size,
                )
                if tiff_data is None:
                    continue
                info = _exif_info_from_tiff(tiff_data)
                if info is not None and info.datetime_original is not None:
                    return info
    except OSError as exc:
        logger.debug("Failed to read HEIF metadata %s: %s", path, exc)
        return None
    return None


def read_heif_datetime(path: Path) -> datetime | None:
    """
    只读取 HEIF 拍摄时间

    Args:
        path: HEIF 文件路径

    Returns:
        拍摄时间；无法读取时返回 ``None``
    """
    info = read_heif_info(path)
    return info.datetime_original if info is not None else None


def box_brands_from_handle(
    handle: BinaryIO,
    file_size: int,
) -> frozenset[bytes]:
    """
    从已打开文件读取 ``ftyp`` 品牌

    Args:
        handle: 已打开的文件对象
        file_size: 文件总大小

    Returns:
        品牌集合；不是 BMFF 或读取失败时为空集合
    """
    box = read_box_header(handle, 0, file_size=file_size)
    if box is None or box.type != b"ftyp":
        return frozenset()
    payload = read_payload(handle, box, limit=256)
    return box_brands(payload)
