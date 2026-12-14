"""媒体元数据统一入口测试"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from nas_photosync.media import metadata
from nas_photosync.media.exif import ExifInfo


def test_read_media_info_dispatches_by_extension(monkeypatch, tmp_path: Path) -> None:
    """JPG 走 exif，HEIF 走 heif，视频走视频容器"""
    jpg = tmp_path / "a.jpg"
    heic = tmp_path / "a.heic"
    mp4 = tmp_path / "a.mp4"
    for path in (jpg, heic, mp4):
        path.write_bytes(b"x")

    sentinel = ExifInfo(make="NIKON")
    monkeypatch.setattr(metadata.exif, "read_exif_info", lambda _path: sentinel)
    monkeypatch.setattr(metadata.heif, "read_heif_info", lambda _path: sentinel)
    monkeypatch.setattr(
        metadata.video_meta,
        "read_video_info",
        lambda _path: sentinel,
    )
    assert metadata.read_media_info(jpg) == sentinel
    assert metadata.read_media_info(heic) == sentinel
    assert metadata.read_media_info(mp4) == sentinel


def test_read_capture_datetime_dispatches(monkeypatch, tmp_path: Path) -> None:
    """时间读取同样按扩展名分发"""
    jpg = tmp_path / "a.jpg"
    heic = tmp_path / "a.heic"
    mp4 = tmp_path / "a.mp4"
    for path in (jpg, heic, mp4):
        path.write_bytes(b"x")

    moment = datetime(2026, 12, 1, tzinfo=UTC)
    monkeypatch.setattr(
        metadata.exif,
        "read_exif_datetime",
        lambda _path: moment,
    )
    monkeypatch.setattr(
        metadata.heif,
        "read_heif_datetime",
        lambda _path: moment,
    )
    monkeypatch.setattr(
        metadata.video_meta,
        "read_creation_time",
        lambda _path: moment,
    )
    assert metadata.read_capture_datetime(jpg) == moment
    assert metadata.read_capture_datetime(heic) == moment
    assert metadata.read_capture_datetime(mp4) == moment


def test_time_source_for(tmp_path: Path) -> None:
    """exif / container / mtime 三种来源"""
    moment = datetime(2026, 12, 1)
    assert metadata.time_source_for(tmp_path / "a.jpg", None) == "mtime"
    assert metadata.time_source_for(tmp_path / "a.jpg", moment) == "exif"
    assert metadata.time_source_for(tmp_path / "a.mp4", moment) == "container"
