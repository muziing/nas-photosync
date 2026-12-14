"""
ISO Base Media File Format（BMFF）基础解析

HEIF/HEIC/HIF 与 MP4/MOV/M4V 都使用 ISO BMFF 盒子结构。本模块只提供
只读、按需 seek 的盒子遍历能力，不加载整个媒体文件，供 HEIF 元数据与
视频创建时间解析复用。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

# 防止损坏文件导致无限循环
MAX_BOXES_PER_LEVEL = 10000


@dataclass(frozen=True)
class Box:
    """一个 BMFF 盒子

    Attributes:
        type: 4 字节盒子类型
        offset: 盒子头在文件中的起始偏移
        size: 整个盒子（含头）的字节数
        header_size: 盒子头长度
    """

    type: bytes
    offset: int
    size: int
    header_size: int

    @property
    def payload_offset(self) -> int:
        """盒子负载起始偏移"""
        return self.offset + self.header_size

    @property
    def payload_size(self) -> int:
        """盒子负载字节数"""
        return self.size - self.header_size


def read_box_header(
    handle: BinaryIO,
    offset: int,
    *,
    file_size: int,
) -> Box | None:
    """
    读取指定偏移处的盒子头

    Args:
        handle: 已打开的文件对象
        offset: 盒子起始偏移
        file_size: 文件总大小

    Returns:
        :class:`Box`；偏移非法、盒子越界或结构损坏时返回 ``None``
    """
    if offset < 0 or offset + 8 > file_size:
        return None

    handle.seek(offset)
    header = handle.read(8)
    if len(header) != 8:
        return None

    size = int.from_bytes(header[:4], "big")
    box_type = header[4:8]
    header_size = 8

    if size == 1:
        large = handle.read(8)
        if len(large) != 8:
            return None
        size = int.from_bytes(large, "big")
        header_size = 16
    elif size == 0:
        # size 为 0 表示盒子一直延伸到文件末尾
        size = file_size - offset

    if size < header_size or offset + size > file_size:
        return None
    return Box(type=box_type, offset=offset, size=size, header_size=header_size)


def iter_boxes(
    handle: BinaryIO,
    start: int,
    end: int,
    *,
    file_size: int,
) -> list[Box]:
    """
    遍历一个区间内的同级盒子

    Args:
        handle: 已打开的文件对象
        start: 区间起始偏移
        end: 区间结束偏移（不含）
        file_size: 文件总大小

    Returns:
        盒子列表；遇到损坏盒子时停止遍历
    """
    boxes: list[Box] = []
    offset = start
    while offset + 8 <= end and len(boxes) < MAX_BOXES_PER_LEVEL:
        box = read_box_header(handle, offset, file_size=file_size)
        if box is None:
            break
        if box.offset + box.size > end:
            break
        boxes.append(box)
        offset += box.size
    return boxes


def find_box(
    handle: BinaryIO,
    start: int,
    end: int,
    box_type: bytes,
    *,
    file_size: int,
) -> Box | None:
    """
    在区间内查找第一个指定类型的盒子

    Args:
        handle: 已打开的文件对象
        start: 区间起始偏移
        end: 区间结束偏移（不含）
        box_type: 4 字节盒子类型
        file_size: 文件总大小

    Returns:
        找到的盒子；不存在时返回 ``None``
    """
    for box in iter_boxes(handle, start, end, file_size=file_size):
        if box.type == box_type:
            return box
    return None


def read_payload(
    handle: BinaryIO,
    box: Box,
    *,
    limit: int | None = None,
) -> bytes:
    """
    读取盒子负载

    Args:
        handle: 已打开的文件对象
        box: 目标盒子
        limit: 最多读取字节数；``None`` 表示读取整个负载

    Returns:
        负载字节；读取失败时返回已读取部分
    """
    length = box.payload_size if limit is None else min(box.payload_size, limit)
    handle.seek(box.payload_offset)
    return handle.read(length)


def box_brands(first_bytes: bytes) -> frozenset[bytes]:
    """
    从 ``ftyp`` 负载中提取品牌集合

    Args:
        first_bytes: ``ftyp`` 负载，至少 8 字节

    Returns:
        主品牌与兼容品牌集合；数据不足时返回空集合
    """
    if len(first_bytes) < 8:
        return frozenset()
    brands = {first_bytes[:4]}
    compatible = first_bytes[8:]
    for index in range(0, len(compatible) - 3, 4):
        brands.add(compatible[index : index + 4])
    return frozenset(brands)


def read_ftyp_brands(path: Path) -> frozenset[bytes]:
    """
    读取媒体文件的 ``ftyp`` 品牌集合

    Args:
        path: 媒体文件路径

    Returns:
        品牌集合；不是 BMFF 文件或读取失败时返回空集合
    """
    try:
        with open(path, "rb") as handle:
            file_size = path.stat().st_size
            box = read_box_header(handle, 0, file_size=file_size)
            if box is None or box.type != b"ftyp":
                return frozenset()
            payload = read_payload(handle, box, limit=256)
    except OSError:
        return frozenset()
    return box_brands(payload)
