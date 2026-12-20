"""HEIF 容器头与 EXIF item 解析测试"""

from __future__ import annotations

import io
import logging
import struct
from pathlib import Path

from nas_photosync.media import heif
from nas_photosync.media.bmff import Box, read_box_header


def _box(box_type: bytes, payload: bytes) -> bytes:
    """构造普通 BMFF 盒子"""
    return (8 + len(payload)).to_bytes(4, "big") + box_type + payload


def _ftyp(brand: bytes, compatible: bytes = b"") -> bytes:
    """构造 ftyp 盒子"""
    return _box(b"ftyp", brand + b"\x00\x00\x00\x00" + compatible)


def test_header_and_datetime_from_minimal_heif(make_heif, tmp_path: Path) -> None:
    """最小 HEIF 文件可识别品牌并读取 Exif 时间"""
    path = make_heif(tmp_path / "a.heic")
    assert heif.is_heif_header(path) is True
    assert b"heic" in heif.ftyp_brands(path)
    info = heif.read_heif_info(path)
    assert info is not None
    assert info.datetime_original is not None
    assert info.datetime_original.year == 2026
    assert heif.read_heif_datetime(path) == info.datetime_original


def test_non_heif_brand_is_rejected(make_heif, tmp_path: Path) -> None:
    """Canon CR3 等非 HEIF 品牌不能被当作 HEIF"""
    path = make_heif(tmp_path / "a.cr3", brand=b"crx ")
    # fixture 会附带 mif1 兼容品牌，单独构造一个只有 crx 的文件
    path.write_bytes(_ftyp(b"crx "))
    assert heif.is_heif_header(path) is False
    assert heif.read_heif_info(path) is None


def test_missing_meta_and_invalid_file_return_none(tmp_path: Path) -> None:
    """没有 meta 或不是 BMFF 时返回 None"""
    ftyp_only = tmp_path / "a.heic"
    ftyp_only.write_bytes(_ftyp(b"heic", b"mif1"))
    assert heif.read_heif_info(ftyp_only) is None
    assert heif.read_heif_datetime(ftyp_only) is None

    invalid = tmp_path / "b.heic"
    invalid.write_bytes(b"not-a-heif")
    assert heif.is_heif_header(invalid) is False
    assert heif.read_heif_info(invalid) is None

    missing = tmp_path / "missing.heic"
    assert heif.read_heif_info(missing) is None
    assert heif.ftyp_brands(missing) == frozenset()


def test_meta_without_iinf_returns_none(tmp_path: Path) -> None:
    """meta 存在但没有 iinf 时没有 Exif item"""
    path = tmp_path / "a.heic"
    path.write_bytes(_ftyp(b"heic", b"mif1") + _box(b"meta", b"\x00" * 4))
    assert heif.read_heif_info(path) is None


def _box_from(payload: bytes, box_type: bytes):
    """把字节构造成 (Box, BytesIO)"""
    import io

    from nas_photosync.media.bmff import read_box_header

    data = _box(box_type, payload)
    handle = io.BytesIO(data)
    box = read_box_header(handle, 0, file_size=len(data))
    assert box is not None
    return box, handle


def test_parse_infe_variants() -> None:
    """infe 短负载、旧版本、短 v2 与正常 v2"""
    short, handle = _box_from(b"", b"infe")
    assert heif._parse_infe(short, handle) is None

    old, handle = _box_from(b"\x00" * 8, b"infe")
    assert heif._parse_infe(old, handle) is None

    truncated, handle = _box_from(b"\x02\x00\x00\x00\x00\x01", b"infe")
    assert heif._parse_infe(truncated, handle) is None

    valid, handle = _box_from(
        b"\x02\x00\x00\x00\x00\x01\x00\x00Exif\x00",
        b"infe",
    )
    assert heif._parse_infe(valid, handle) == (1, b"Exif")


def test_find_exif_item_ids_defensive_paths(tmp_path: Path) -> None:
    """iinf 短负载、零条目、非 infe、旧 infe 与非 Exif 类型"""
    short, handle = _box_from(b"\x00\x00\x00\x00", b"meta")
    # 手工放入一个空 iinf，触发 len(payload) < 6
    meta = _box(b"meta", b"\x00" * 4 + _box(b"iinf", b""))
    handle = __import__("io").BytesIO(meta)
    from nas_photosync.media.bmff import read_box_header

    meta_box = read_box_header(handle, 0, file_size=len(meta))
    assert meta_box is not None
    assert heif._find_exif_item_ids(handle, meta_box, len(meta)) == []

    for iinf_payload in (
        b"\x00\x00\x00\x00" + (0).to_bytes(2, "big"),
        b"\x00\x00\x00\x00" + (1).to_bytes(2, "big") + _box(b"free", b""),
        b"\x00\x00\x00\x00" + (1).to_bytes(2, "big") + _box(b"infe", b"\x00" * 8),
        b"\x00\x00\x00\x00"
        + (1).to_bytes(2, "big")
        + _box(b"infe", b"\x02\x00\x00\x00\x00\x01\x00\x00hvc1\x00"),
    ):
        meta = _box(b"meta", b"\x00" * 4 + _box(b"iinf", iinf_payload))
        handle = __import__("io").BytesIO(meta)
        meta_box = read_box_header(handle, 0, file_size=len(meta))
        assert meta_box is not None
        assert heif._find_exif_item_ids(handle, meta_box, len(meta)) == []


def test_parse_iloc_entry_versions_and_errors() -> None:
    """iloc 条目 v0/v1/v2、截断、零 extent 与截断 extent"""
    import struct

    v0 = (
        struct.pack(">H", 1)
        + struct.pack(">H", 0)
        + struct.pack(">H", 1)
        + struct.pack(">I", 10)
        + struct.pack(">I", 20)
    )
    assert heif._parse_iloc_entry(
        v0,
        0,
        version=0,
        id_size=2,
        offset_size=4,
        length_size=4,
        base_offset_size=0,
        index_size=0,
    ) == (1, 0, 0, 10, 20, len(v0))

    v1 = (
        struct.pack(">H", 1)
        + struct.pack(">H", 1)
        + struct.pack(">H", 0)
        + struct.pack(">H", 1)
        + struct.pack(">I", 10)
        + struct.pack(">I", 20)
    )
    assert (
        heif._parse_iloc_entry(
            v1,
            0,
            version=1,
            id_size=2,
            offset_size=4,
            length_size=4,
            base_offset_size=0,
            index_size=0,
        )[1]
        == 1
    )

    v2 = (
        struct.pack(">I", 1)
        + struct.pack(">H", 0)
        + struct.pack(">H", 0)
        + struct.pack(">H", 1)
        + b"\x00" * 4
        + struct.pack(">I", 10)
        + struct.pack(">I", 20)
    )
    assert (
        heif._parse_iloc_entry(
            v2,
            0,
            version=2,
            id_size=4,
            offset_size=4,
            length_size=4,
            base_offset_size=0,
            index_size=4,
        )[0]
        == 1
    )

    with __import__("pytest").raises(ValueError):
        heif._parse_iloc_entry(
            b"",
            0,
            version=0,
            id_size=2,
            offset_size=4,
            length_size=4,
            base_offset_size=0,
            index_size=0,
        )
    zero_extent = v0[:6] + struct.pack(">H", 0)
    with __import__("pytest").raises(ValueError):
        heif._parse_iloc_entry(
            zero_extent,
            0,
            version=0,
            id_size=2,
            offset_size=4,
            length_size=4,
            base_offset_size=0,
            index_size=0,
        )
    with __import__("pytest").raises(ValueError):
        heif._parse_iloc_entry(
            v0[:8],
            0,
            version=0,
            id_size=2,
            offset_size=4,
            length_size=4,
            base_offset_size=0,
            index_size=0,
        )


def test_parse_iloc_container_defensive_paths() -> None:
    """iloc 短负载、未知版本、截断计数与条目异常"""
    short, handle = _box_from(b"", b"iloc")
    assert heif._parse_iloc(handle, short) == {}

    unknown, handle = _box_from(b"\x03" + b"\x00" * 8, b"iloc")
    assert heif._parse_iloc(handle, unknown) == {}

    truncated, handle = _box_from(b"\x00" * 6, b"iloc")
    assert heif._parse_iloc(handle, truncated) == {}

    for payload in (
        b"\x00\x00\x00\x00" + bytes([0x44, 0]) + (0).to_bytes(2, "big"),
        b"\x00\x00\x00\x00" + bytes([0x44, 0]) + (10001).to_bytes(2, "big"),
        b"\x00\x00\x00\x00" + bytes([0x44, 0]) + (1).to_bytes(2, "big"),
    ):
        box, handle = _box_from(payload, b"iloc")
        assert heif._parse_iloc(handle, box) == {}


def test_read_exif_item_missing_and_invalid_locations(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """缺少 iloc/item、长度异常、construction 异常与越界"""
    meta_bytes = _box(b"meta", b"\x00" * 4)
    handle = __import__("io").BytesIO(meta_bytes)
    from nas_photosync.media.bmff import read_box_header

    meta = read_box_header(handle, 0, file_size=len(meta_bytes))
    assert meta is not None
    assert heif._read_exif_item(handle, meta, 1, file_size=len(meta_bytes)) is None

    from nas_photosync.media.bmff import Box

    dummy_iloc = Box(b"iloc", 0, 8, 8)

    def _find_iloc(_handle, _start, _end, box_type, *, file_size):
        return dummy_iloc if box_type == b"iloc" else None

    monkeypatch.setattr(heif, "find_box", _find_iloc)
    monkeypatch.setattr(heif, "_parse_iloc", lambda _handle, _box: {})
    assert heif._read_exif_item(handle, meta, 1, file_size=len(meta_bytes)) is None

    for location in ((0, 0, 0), (0, 0, heif.MAX_EXIF_ITEM_BYTES + 1)):
        monkeypatch.setattr(
            heif,
            "_parse_iloc",
            lambda _handle, _box, loc=location: {1: loc},
        )
        assert heif._read_exif_item(handle, meta, 1, file_size=len(meta_bytes)) is None

    monkeypatch.setattr(
        heif,
        "_parse_iloc",
        lambda _handle, _box: {1: (1, 0, 10)},
    )
    assert heif._read_exif_item(handle, meta, 1, file_size=len(meta_bytes)) is None

    monkeypatch.setattr(
        heif,
        "_parse_iloc",
        lambda _handle, _box: {1: (2, 0, 10)},
    )
    assert heif._read_exif_item(handle, meta, 1, file_size=len(meta_bytes)) is None

    monkeypatch.setattr(
        heif,
        "_parse_iloc",
        lambda _handle, _box: {1: (0, 999, 10)},
    )
    assert heif._read_exif_item(handle, meta, 1, file_size=len(meta_bytes)) is None


def test_read_exif_item_short_data_and_bad_tiff_offset(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """数据不足 6 字节或 TIFF 偏移越界返回 None"""
    data = tmp_path / "a.heic"
    data.write_bytes(b"\x00\x00\x00\x00\x01")
    handle = open(data, "rb")
    from nas_photosync.media.bmff import read_box_header

    meta_bytes = _box(b"meta", b"\x00" * 4)
    meta_handle = __import__("io").BytesIO(meta_bytes)
    meta = read_box_header(meta_handle, 0, file_size=len(meta_bytes))
    assert meta is not None
    from nas_photosync.media.bmff import Box

    dummy_iloc = Box(b"iloc", 0, 8, 8)

    def _find_iloc(_handle, _start, _end, box_type, *, file_size):
        return dummy_iloc if box_type == b"iloc" else None

    monkeypatch.setattr(heif, "find_box", _find_iloc)
    monkeypatch.setattr(
        heif,
        "_parse_iloc",
        lambda _handle, _box: {1: (0, 0, 5)},
    )
    try:
        assert heif._read_exif_item(handle, meta, 1, file_size=5) is None
    finally:
        handle.close()

    bad = tmp_path / "b.heic"
    bad.write_bytes((100).to_bytes(4, "big") + b"\x00" * 6)
    monkeypatch.setattr(
        heif,
        "_parse_iloc",
        lambda _handle, _box: {1: (0, 0, 10)},
    )
    handle = open(bad, "rb")
    try:
        assert heif._read_exif_item(handle, meta, 1, file_size=10) is None
    finally:
        handle.close()


def test_exif_parse_exception_and_no_datetime(
    make_heif,
    tmp_path: Path,
    monkeypatch,
) -> None:
    """第三方异常与没有拍摄时间的 EXIF 都回退 None"""
    path = make_heif(tmp_path / "a.heic")

    def _boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(heif.exifread, "process_file", _boom)
    assert heif.read_heif_info(path) is None


def test_read_info_oserror_and_continue(make_heif, tmp_path: Path, monkeypatch) -> None:
    """目录读取失败返回 None；无时间的 item 会继续尝试"""
    assert heif.read_heif_info(tmp_path) is None

    path = make_heif(tmp_path / "a.heic")
    monkeypatch.setattr(heif, "_find_exif_item_ids", lambda *args: [1])
    monkeypatch.setattr(heif, "_read_exif_item", lambda *args, **kwargs: None)
    assert heif.read_heif_info(path) is None

    monkeypatch.setattr(heif, "_read_exif_item", lambda *args, **kwargs: b"x")
    from nas_photosync.media.exif import ExifInfo

    monkeypatch.setattr(
        heif,
        "_exif_info_from_tiff",
        lambda _data: ExifInfo(),
    )
    assert heif.read_heif_info(path) is None


def test_iinf_v1_count_truncated(tmp_path: Path) -> None:
    """iinf 版本 1 使用 4 字节计数，数据不足时返回空"""
    iinf = _box(b"iinf", b"\x01\x00\x00\x00\x00\x00")
    meta = _box(b"meta", b"\x00" * 4 + iinf)
    handle = __import__("io").BytesIO(meta)
    from nas_photosync.media.bmff import read_box_header

    meta_box = read_box_header(handle, 0, file_size=len(meta))
    assert meta_box is not None
    assert heif._find_exif_item_ids(handle, meta_box, len(meta)) == []


def test_parse_iloc_v2_count_truncated(tmp_path: Path) -> None:
    """iloc 版本 2 使用 4 字节计数，数据不足时返回空"""
    payload = b"\x02\x00\x00\x00\x44\x00\x00"
    box, handle = _box_from(payload, b"iloc")
    assert heif._parse_iloc(handle, box) == {}


def test_zero_extent_entry_raises() -> None:
    """extent_count 为 0 时明确视为损坏"""
    import struct

    import pytest

    payload = struct.pack(">H", 1) + struct.pack(">H", 0) + struct.pack(">H", 0)
    with pytest.raises(ValueError):
        heif._parse_iloc_entry(
            payload,
            0,
            version=0,
            id_size=2,
            offset_size=4,
            length_size=4,
            base_offset_size=0,
            index_size=0,
        )


def _infe(item_id: int) -> bytes:
    """构造 v2 infe Exif 条目"""
    return _box(
        b"infe",
        b"\x02\x00\x00\x00"
        + struct.pack(">H", item_id)
        + struct.pack(">H", 0)
        + b"Exif"
        + b"\x00",
    )


def _iloc_entry_v0(item_id: int, offset: int, length: int) -> bytes:
    """构造 v0 iloc 单 extent 条目"""
    return (
        struct.pack(">H", item_id)
        + struct.pack(">H", 0)
        + struct.pack(">H", 1)
        + struct.pack(">I", offset)
        + struct.pack(">I", length)
    )


def test_find_exif_item_ids_stops_at_item_limit(monkeypatch, caplog) -> None:
    """Exif item 数量超过检查上限时尽早停止并记录 debug 日志"""
    monkeypatch.setattr(heif, "MAX_EXIF_ITEMS_TO_INSPECT", 2)
    entries = b"".join(_infe(item_id) for item_id in (1, 2, 3))
    iinf = _box(b"iinf", b"\x00\x00\x00\x00" + struct.pack(">H", 3) + entries)
    meta = _box(b"meta", b"\x00" * 4 + iinf)
    handle = io.BytesIO(meta)
    meta_box = read_box_header(handle, 0, file_size=len(meta))
    assert meta_box is not None
    with caplog.at_level(logging.DEBUG, logger="nas_photosync.media.heif"):
        assert heif._find_exif_item_ids(handle, meta_box, len(meta)) == [1, 2]
    assert "Stopping HEIF Exif item scan" in caplog.text


def test_parse_iloc_rejects_overlap_and_unsupported_entries(caplog) -> None:
    """iloc 重叠 extent 提前停止；多 extent 条目视为损坏"""
    payload = (
        b"\x00\x00\x00\x00"
        + bytes([0x44, 0x00])
        + struct.pack(">H", 2)
        + _iloc_entry_v0(1, 10, 20)
        + _iloc_entry_v0(2, 15, 20)
    )
    box, handle = _box_from(payload, b"iloc")
    with caplog.at_level(logging.DEBUG, logger="nas_photosync.media.heif"):
        assert heif._parse_iloc(handle, box) == {1: (0, 10, 20)}
    assert "overlapping extent" in caplog.text

    unsupported = b"\x00\x00\x00\x00" + bytes([0x44, 0x00]) + struct.pack(">H", 1)
    unsupported += struct.pack(">HHH", 1, 0, 2) + struct.pack(">II", 0, 10)
    box, handle = _box_from(unsupported, b"iloc")
    assert heif._parse_iloc(handle, box) == {}

    bad_construction = (
        b"\x01\x00\x00\x00"
        + bytes([0x44, 0x00])
        + struct.pack(">H", 1)
        + struct.pack(">HHHH", 1, 2, 0, 1)
        + struct.pack(">II", 0, 10)
    )
    box, handle = _box_from(bad_construction, b"iloc")
    assert heif._parse_iloc(handle, box) == {}

    v2_truncated_count = b"\x02\x00\x00\x00\x44\x00\x00\x00"
    box, handle = _box_from(v2_truncated_count, b"iloc")
    assert heif._parse_iloc(handle, box) == {}


def test_read_exif_item_budget_overlap_and_idat_bounds(monkeypatch, caplog) -> None:
    """读取前校验累计预算、重叠 extent 与 idat 负载边界并记录英文日志"""
    budget = heif._ReadBudget(5)
    assert budget.consume(-1) is False
    assert budget.consume(6) is False
    assert budget.consume(5) is True
    assert budget.remaining == 0

    meta_bytes = _box(b"meta", b"\x00" * 4)
    meta_handle = io.BytesIO(meta_bytes)
    meta = read_box_header(meta_handle, 0, file_size=len(meta_bytes))
    assert meta is not None
    dummy_iloc = Box(b"iloc", 0, 8, 8)
    dummy_idat = Box(b"idat", 0, 16, 8)

    def find_box(handle, start, end, box_type, *, file_size):
        if box_type == b"iloc":
            return dummy_iloc
        if box_type == b"idat":
            return dummy_idat
        return None

    monkeypatch.setattr(heif, "find_box", find_box)
    monkeypatch.setattr(heif, "_parse_iloc", lambda _h, _b: {1: (0, 0, 10)})
    handle = io.BytesIO(b"\x00" * 32)
    seen: set[tuple[int, int]] = {(11, 12)}
    assert (
        heif._read_exif_item(handle, meta, 1, file_size=32, seen_extents=seen)
        is not None
    )
    with caplog.at_level(logging.DEBUG, logger="nas_photosync.media.heif"):
        assert (
            heif._read_exif_item(handle, meta, 1, file_size=32, seen_extents=seen)
            is None
        )
    assert "overlapping HEIF Exif item extent" in caplog.text

    monkeypatch.setattr(heif, "_parse_iloc", lambda _h, _b: {1: (1, 9, 5)})
    assert heif._read_exif_item(handle, meta, 1, file_size=32) is None

    monkeypatch.setattr(heif, "_parse_iloc", lambda _h, _b: {1: (0, 0, 10)})
    with caplog.at_level(logging.DEBUG, logger="nas_photosync.media.heif"):
        assert (
            heif._read_exif_item(
                handle,
                meta,
                1,
                file_size=32,
                budget=heif._ReadBudget(9),
            )
            is None
        )
    assert "HEIF Exif read budget exhausted" in caplog.text


def test_read_heif_info_limits_item_ids(make_heif, tmp_path, monkeypatch, caplog):
    """返回 item 数量超过上限时只检查前几个并记录日志"""
    path = make_heif(tmp_path / "a.heic")
    calls: list[int] = []

    def fake_read(_handle, _meta, item_id, **kwargs):
        calls.append(item_id)
        return None

    monkeypatch.setattr(heif, "_find_exif_item_ids", lambda *args: [1, 2, 3, 4, 5])
    monkeypatch.setattr(heif, "_read_exif_item", fake_read)
    with caplog.at_level(logging.DEBUG, logger="nas_photosync.media.heif"):
        assert heif.read_heif_info(path) is None
    assert len(calls) == heif.MAX_EXIF_ITEMS_TO_INSPECT
    assert "Limiting HEIF Exif inspection" in caplog.text


def test_idat_construction_reads_payload(tmp_path: Path, monkeypatch) -> None:
    """construction=1 时从 idat 负载读取 Exif item"""
    from nas_photosync.media.bmff import Box

    data = tmp_path / "a.heic"
    data.write_bytes(b"\x00" * 8 + b"\x00\x00\x00\x00II*\x00")
    handle = open(data, "rb")
    meta = Box(b"meta", 0, 8, 8)
    dummy_iloc = Box(b"iloc", 0, 8, 8)
    dummy_idat = Box(b"idat", 0, 16, 8)

    def _find(_handle, _start, _end, box_type, *, file_size):
        if box_type == b"iloc":
            return dummy_iloc
        if box_type == b"idat":
            return dummy_idat
        return None

    monkeypatch.setattr(heif, "find_box", _find)
    monkeypatch.setattr(heif, "_parse_iloc", lambda _handle, _box: {1: (1, 0, 8)})
    try:
        result = heif._read_exif_item(handle, meta, 1, file_size=16)
    finally:
        handle.close()
    assert result is not None
