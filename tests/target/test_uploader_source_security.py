"""
上传引擎本地源文件快照与符号链接安全测试

覆盖 UploadItem 携带 inode/device 快照、_local_file_changed 检测
inode/device/符号链接替换，以及元组转换填充完整快照。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from nas_photosync.target.uploader import UploadEngine, UploadItem


def _engine() -> UploadEngine:
    """构造仅用于快照测试的上传引擎"""

    class _Backend:
        """最小后端替身"""

        temp_dir = "/photos/.temp"

    return UploadEngine(_Backend(), "/photos")  # type: ignore[arg-type]


def test_local_snapshot_records_inode_and_device(tmp_path: Path) -> None:
    """_local_snapshot 记录 size/mtime/inode/device"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")
    info = path.lstat()
    snapshot = UploadEngine._local_snapshot(path)
    assert snapshot == (info.st_size, info.st_mtime_ns, info.st_ino, info.st_dev)


def test_coerce_items_carries_inode_and_device(tmp_path: Path) -> None:
    """(Path, remote) 元组转换出的 UploadItem 带有 inode/device 快照"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")
    info = path.lstat()
    items = UploadEngine._coerce_items([(path, "a.JPG")])
    assert items[0].expected_inode == info.st_ino
    assert items[0].expected_device == info.st_dev
    assert items[0].expected_size == info.st_size
    assert items[0].expected_mtime_ns == info.st_mtime_ns


def test_local_file_changed_detects_inode_and_device_mismatch(tmp_path: Path) -> None:
    """inode 或 device 与快照不一致视为文件变化"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")
    info = path.lstat()
    base = {
        "local_path": path,
        "remote_name": "a.JPG",
        "size": info.st_size,
        "expected_size": info.st_size,
        "expected_mtime_ns": info.st_mtime_ns,
        "expected_inode": info.st_ino,
        "expected_device": info.st_dev,
    }
    assert UploadEngine._local_file_changed(UploadItem(**base)) is False
    assert (
        UploadEngine._local_file_changed(
            UploadItem(**{**base, "expected_inode": info.st_ino + 1})
        )
        is True
    )
    assert (
        UploadEngine._local_file_changed(
            UploadItem(**{**base, "expected_device": info.st_dev + 1})
        )
        is True
    )


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlink semantics required")
def test_local_file_changed_rejects_symlink_replacement(tmp_path: Path) -> None:
    """快照后源文件被替换为符号链接时检测为变化"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")
    info = path.lstat()
    item = UploadItem(
        local_path=path,
        remote_name="a.JPG",
        size=info.st_size,
        expected_size=info.st_size,
        expected_mtime_ns=info.st_mtime_ns,
        expected_inode=info.st_ino,
        expected_device=info.st_dev,
    )
    real = tmp_path / "real.JPG"
    real.write_bytes(b"data")
    path.unlink()
    path.symlink_to(real)
    assert UploadEngine._local_file_changed(item) is True

    # _local_snapshot 对符号链接返回空快照
    assert UploadEngine._local_snapshot(path) == (0, None, None, None)


def test_local_snapshot_and_change_fstat_error(tmp_path: Path, monkeypatch) -> None:
    """fstat 失败时快照返回空值、变化检测返回 True"""
    import nas_photosync.target.uploader as uploader_module

    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")
    info = path.lstat()
    item = UploadItem(
        local_path=path,
        remote_name="a.JPG",
        size=info.st_size,
        expected_size=info.st_size,
        expected_mtime_ns=info.st_mtime_ns,
        expected_inode=info.st_ino,
        expected_device=info.st_dev,
    )
    real_fstat = uploader_module.os.fstat
    calls = 0

    def fail_second_fstat(fd: int):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("fstat failed")
        return real_fstat(fd)

    monkeypatch.setattr(uploader_module.os, "fstat", fail_second_fstat)
    assert UploadEngine._local_snapshot(path) == (0, None, None, None)
    calls = 0
    assert UploadEngine._local_file_changed(item) is True


def test_resolve_photo_time_without_timezone() -> None:
    """EXIF 时间存在但无时区映射时原样返回"""
    from datetime import datetime

    engine = _engine()
    photo_time = datetime(2026, 12, 1, 12, 30, 0)
    from nas_photosync.media.scanner import PhotoFile

    photo = PhotoFile(
        path=Path("/tmp/a.JPG"),
        filename="a.JPG",
        size=1,
        modification_time=0.0,
        exif_datetime=photo_time,
    )
    assert engine._resolve_photo_time(photo, None) == photo_time
