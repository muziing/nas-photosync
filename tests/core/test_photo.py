"""照片领域模型测试"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from nas_photosync.core.photo import PhotoFile, photo_stat_mismatch


def test_photo_defaults_and_mutable_snapshot_fields(tmp_path) -> None:
    """新照片对象使用安全默认值并可填写扫描快照"""
    photo = PhotoFile(
        path=tmp_path / "DSC_0001.JPG",
        filename="DSC_0001.JPG",
        size=10,
        modification_time=100.0,
    )
    assert photo.content_hash is None
    assert photo.kind == "photo"
    assert photo.time_source is None
    assert photo.inode is None
    assert photo.device is None
    assert photo.modification_time_ns is None

    photo.content_hash = "a" * 64
    photo.exif_datetime = datetime(2026, 12, 1, 17, 12, 30)
    assert photo.content_hash == "a" * 64


def test_photo_stat_mismatch_reports_changed_fields() -> None:
    """大小、mtime、inode 或设备号变化都返回对应原因"""
    photo = PhotoFile(
        path=Path("/card/DSC_0001.JPG"),
        filename="DSC_0001.JPG",
        size=10,
        modification_time=1.0,
        modification_time_ns=1_000_000_000,
        inode=5,
        device=6,
    )
    info = SimpleNamespace(st_size=10, st_mtime_ns=1_000_000_000, st_ino=5, st_dev=6)
    assert photo_stat_mismatch(photo, info) is None
    assert "size changed" in (
        photo_stat_mismatch(
            photo,
            SimpleNamespace(st_size=11, st_mtime_ns=1_000_000_000, st_ino=5, st_dev=6),
        )
        or ""
    )
    assert "mtime changed" in (
        photo_stat_mismatch(
            photo,
            SimpleNamespace(st_size=10, st_mtime_ns=2_000_000_000, st_ino=5, st_dev=6),
        )
        or ""
    )
    assert "inode changed" in (
        photo_stat_mismatch(
            photo,
            SimpleNamespace(st_size=10, st_mtime_ns=1_000_000_000, st_ino=7, st_dev=6),
        )
        or ""
    )
    assert "device changed" in (
        photo_stat_mismatch(
            photo,
            SimpleNamespace(st_size=10, st_mtime_ns=1_000_000_000, st_ino=5, st_dev=8),
        )
        or ""
    )
