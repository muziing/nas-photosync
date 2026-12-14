"""ISO BMFF 盒子解析测试"""

from __future__ import annotations

from pathlib import Path

from nas_photosync.media.bmff import (
    box_brands,
    find_box,
    iter_boxes,
    read_box_header,
    read_ftyp_brands,
    read_payload,
)


def _box(box_type: bytes, payload: bytes) -> bytes:
    """构造普通 32 位长度的盒子"""
    return (8 + len(payload)).to_bytes(4, "big") + box_type + payload


def _large_box(box_type: bytes, payload: bytes) -> bytes:
    """构造 64 位 largesize 盒子"""
    return (
        (1).to_bytes(4, "big")
        + box_type
        + (16 + len(payload)).to_bytes(8, "big")
        + payload
    )


def test_read_box_header_handles_normal_large_and_zero_size(tmp_path: Path) -> None:
    """三种 size 形式都能解析"""
    path = tmp_path / "a.bin"
    path.write_bytes(_box(b"ftyp", b"isom"))
    with open(path, "rb") as handle:
        size = path.stat().st_size
        first = read_box_header(handle, 0, file_size=size)
        assert first is not None
        assert first.type == b"ftyp"
        assert first.payload_size == 4

    large_path = tmp_path / "b.bin"
    large_path.write_bytes(_large_box(b"moov", b"abc"))
    with open(large_path, "rb") as handle:
        box = read_box_header(handle, 0, file_size=large_path.stat().st_size)
        assert box is not None
        assert box.header_size == 16
        assert read_payload(handle, box) == b"abc"
        assert read_payload(handle, box, limit=1) == b"a"

    zero_path = tmp_path / "c.bin"
    zero_path.write_bytes((0).to_bytes(4, "big") + b"free" + b"tail")
    with open(zero_path, "rb") as handle:
        box = read_box_header(handle, 0, file_size=zero_path.stat().st_size)
        assert box is not None
        assert box.size == 12


def test_read_box_header_rejects_invalid_ranges(tmp_path: Path) -> None:
    """越界、截断与非法 size 返回 None"""
    path = tmp_path / "a.bin"
    path.write_bytes(b"\x00\x00\x00\x04ftyp")
    with open(path, "rb") as handle:
        assert read_box_header(handle, -1, file_size=8) is None
        assert read_box_header(handle, 0, file_size=8) is None
        assert read_box_header(handle, 100, file_size=8) is None

    short = tmp_path / "short.bin"
    short.write_bytes(b"\x00\x00\x00\x01moov")
    with open(short, "rb") as handle:
        assert read_box_header(handle, 0, file_size=12) is None

    large_short = tmp_path / "large-short.bin"
    large_short.write_bytes(b"\x00\x00\x00\x01moov\x00\x00")
    with open(large_short, "rb") as handle:
        assert read_box_header(handle, 0, file_size=14) is None


def test_iter_boxes_and_find_box(tmp_path: Path) -> None:
    """同级盒子遍历与按类型查找"""
    path = tmp_path / "a.bin"
    path.write_bytes(_box(b"ftyp", b"isom") + _box(b"meta", b"data"))
    with open(path, "rb") as handle:
        size = path.stat().st_size
        boxes = iter_boxes(handle, 0, size, file_size=size)
        assert [box.type for box in boxes] == [b"ftyp", b"meta"]
        assert find_box(handle, 0, size, b"meta", file_size=size) is not None
        assert find_box(handle, 0, size, b"moov", file_size=size) is None


def test_iter_boxes_stops_on_corrupt_or_oversized_box(tmp_path: Path) -> None:
    """损坏盒子或超出父区间时停止遍历"""
    path = tmp_path / "a.bin"
    path.write_bytes(_box(b"ftyp", b"isom") + b"\x00\x00\x00\x04bad!")
    with open(path, "rb") as handle:
        size = path.stat().st_size
        boxes = iter_boxes(handle, 0, size, file_size=size)
        assert [box.type for box in boxes] == [b"ftyp"]

    path2 = tmp_path / "b.bin"
    path2.write_bytes(_box(b"ftyp", b"isom"))
    with open(path2, "rb") as handle:
        size = path2.stat().st_size
        assert iter_boxes(handle, 0, 10, file_size=size) == []


def test_box_brands_and_read_ftyp_brands(tmp_path: Path) -> None:
    """品牌集合包含主品牌与兼容品牌"""
    assert box_brands(b"") == frozenset()
    assert box_brands(b"heic" + b"\x00\x00\x00\x00" + b"mif1") == frozenset(
        {b"heic", b"mif1"}
    )

    path = tmp_path / "a.heic"
    path.write_bytes(_box(b"ftyp", b"heic" + b"\x00\x00\x00\x00" + b"mif1"))
    assert read_ftyp_brands(path) == frozenset({b"heic", b"mif1"})

    non_bmff = tmp_path / "b.bin"
    non_bmff.write_bytes(b"not-bmff")
    assert read_ftyp_brands(non_bmff) == frozenset()
    assert read_ftyp_brands(tmp_path / "missing") == frozenset()


def test_read_box_header_short_read_is_rejected() -> None:
    """stat 之后文件被截断、read 不足 8 字节时返回 None"""
    import io

    handle = io.BytesIO(b"1234")
    assert read_box_header(handle, 0, file_size=100) is None
