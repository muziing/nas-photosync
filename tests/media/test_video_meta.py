"""视频文件头与 mvhd 时间解析测试"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from nas_photosync.media import video_meta


def test_mp4_header_and_creation_time(make_mp4, tmp_path: Path) -> None:
    """MP4 ftyp 与版本 0 mvhd 可解析"""
    created = datetime(2026, 12, 1, 17, 12, 30, tzinfo=UTC)
    path = make_mp4(tmp_path / "a.mp4", created)
    assert video_meta.is_video_header(path, ".mp4") is True
    assert video_meta.read_creation_time(path) == created
    assert video_meta.read_video_info(path) is not None


def test_mvhd_version_1(make_mp4, tmp_path: Path) -> None:
    """64 位 mvhd 创建时间可解析"""
    created = datetime(2027, 1, 2, 3, 4, 5, tzinfo=UTC)
    path = make_mp4(tmp_path / "a.mov", created, version=1)
    assert video_meta.read_creation_time(path) == created


def test_ts_headers(make_ts, tmp_path: Path) -> None:
    """188 字节 TS 与 192 字节 M2TS 均通过文件头"""
    ts = make_ts(tmp_path / "a.mts")
    m2ts = make_ts(tmp_path / "b.m2ts", m2ts=True)
    assert video_meta.is_video_header(ts, ".mts") is True
    assert video_meta.is_video_header(m2ts, ".m2ts") is True
    assert video_meta.read_creation_time(ts) is None

    bad = tmp_path / "bad.mts"
    bad.write_bytes(b"not-ts")
    assert video_meta.is_video_header(bad, ".mts") is False


def test_invalid_headers_and_extensions(tmp_path: Path) -> None:
    """非视频扩展名、错误品牌与不可读文件返回 False/None"""
    text = tmp_path / "a.mp4"
    text.write_bytes(b"not-a-video")
    assert video_meta.is_video_header(text, ".mp4") is False
    assert video_meta.is_video_header(text, ".jpg") is False

    wrong_brand = tmp_path / "b.mp4"
    wrong_brand.write_bytes(
        (16).to_bytes(4, "big") + b"ftyp" + b"crx " + b"\x00\x00\x00\x00"
    )
    assert video_meta.is_video_header(wrong_brand, ".mp4") is False
    assert video_meta.read_creation_time(tmp_path / "missing.mp4") is None


def test_parse_mvhd_rejects_bad_payloads() -> None:
    """短负载、未知版本、零时间与溢出时间都返回 None"""
    assert video_meta._parse_mvhd(b"") is None
    assert video_meta._parse_mvhd(b"\x02" + b"\x00" * 20) is None
    assert video_meta._parse_mvhd(b"\x00" + b"\x00" * 12) is None
    assert video_meta._parse_mvhd(b"\x01" + b"\x00" * 3) is None
    assert video_meta._parse_mvhd(b"\x01\x00\x00\x00" + b"\xff" * 8) is None


def test_iter_top_level_boxes(make_mp4, tmp_path: Path) -> None:
    """诊断辅助函数返回顶层盒子类型"""
    path = make_mp4(
        tmp_path / "a.mp4",
        datetime(2026, 12, 1, tzinfo=UTC),
    )
    assert video_meta.iter_top_level_boxes(path) == [b"ftyp", b"moov"]
    assert video_meta.iter_top_level_boxes(tmp_path / "missing") == []


def test_missing_file_and_extension_without_dot(tmp_path: Path) -> None:
    """不可读 TS 与不带点的扩展名也能处理"""
    assert video_meta._is_ts_header(tmp_path / "missing.mts") is False
    path = tmp_path / "a.mp4"
    path.write_bytes((16).to_bytes(4, "big") + b"ftyp" + b"isom" + b"\x00\x00\x00\x00")
    assert video_meta.is_video_header(path, "mp4") is True


def test_parse_mvhd_version_1_short_and_old_year() -> None:
    """v1 短负载与 1970 年前时间返回 None"""
    assert video_meta._parse_mvhd(b"\x01\x00\x00\x00" + b"\x00" * 7) is None
    assert video_meta._parse_mvhd(b"\x00\x00\x00\x00" + (1).to_bytes(4, "big")) is None


def test_read_creation_time_missing_moov_or_mvhd(tmp_path: Path) -> None:
    """没有 moov / mvhd 时返回 None"""
    no_moov = tmp_path / "a.mp4"
    no_moov.write_bytes(
        (16).to_bytes(4, "big") + b"ftyp" + b"isom" + b"\x00\x00\x00\x00"
    )
    assert video_meta.read_creation_time(no_moov) is None

    no_mvhd = tmp_path / "b.mp4"
    no_mvhd.write_bytes(
        (16).to_bytes(4, "big")
        + b"ftyp"
        + b"isom"
        + b"\x00\x00\x00\x00"
        + (8).to_bytes(4, "big")
        + b"moov"
    )
    assert video_meta.read_creation_time(no_mvhd) is None
    assert video_meta.read_video_info(tmp_path / "missing.mp4") is None
