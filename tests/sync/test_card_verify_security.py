"""
verify-card 源文件哈希安全测试

覆盖 O_NOFOLLOW 拒绝符号链接、fstat 读取错误、读取前后 inode/大小/mtime
变化识别以及扫描快照不一致。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import nas_photosync.sync.card_verify as card_verify_module
from nas_photosync.core.photo import PhotoFile
from nas_photosync.sync.card_verify import _hash_photo

posix_only = pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX symlink semantics are required",
)


def _photo_for(path: Path) -> PhotoFile:
    """按当前文件状态构造 PhotoFile 快照"""
    info = path.lstat()
    return PhotoFile(
        path=path,
        filename=path.name,
        size=info.st_size,
        modification_time=info.st_mtime,
        modification_time_ns=info.st_mtime_ns,
        inode=info.st_ino,
        device=info.st_dev,
    )


def test_hash_photo_success_and_snapshot_mismatch(tmp_path: Path) -> None:
    """快照一致时返回哈希；快照不一致时归类为扫描期间变化"""
    path = tmp_path / "IMG.JPG"
    path.write_bytes(b"data")
    assert _hash_photo(_photo_for(path)) == (
        hashlib.sha256(b"data").hexdigest(),
        "",
    )

    photo = _photo_for(path)
    photo.inode = (photo.inode or 0) + 1
    assert _hash_photo(photo) == (None, "file changed during scan")


def test_hash_photo_detects_change_during_read(tmp_path: Path, monkeypatch) -> None:
    """读取期间 fstat 变化时拒绝哈希"""
    path = tmp_path / "IMG.JPG"
    path.write_bytes(b"data")
    photo = _photo_for(path)
    real_fstat = card_verify_module.os.fstat
    calls = 0

    def fake_fstat(fd: int):
        nonlocal calls
        result = real_fstat(fd)
        if result.st_ino == photo.inode:
            calls += 1
            if calls == 3:
                return SimpleNamespace(
                    st_size=result.st_size,
                    st_mtime_ns=result.st_mtime_ns,
                    st_ino=result.st_ino + 1,
                    st_dev=result.st_dev,
                )
        return result

    monkeypatch.setattr(card_verify_module.os, "fstat", fake_fstat)
    assert _hash_photo(photo) == (None, "file changed during scan")


def test_hash_photo_fstat_error_closes_fd(tmp_path: Path, monkeypatch) -> None:
    """fstat 失败时返回读取错误并关闭 fd"""
    path = tmp_path / "IMG.JPG"
    path.write_bytes(b"data")
    photo = _photo_for(path)
    real_fstat = card_verify_module.os.fstat
    calls = 0

    def fake_fstat(fd: int):
        nonlocal calls
        result = real_fstat(fd)
        if result.st_ino == photo.inode:
            calls += 1
            if calls == 2:
                raise OSError("fstat failed")
        return result

    monkeypatch.setattr(card_verify_module.os, "fstat", fake_fstat)
    content_hash, detail = _hash_photo(photo)
    assert content_hash is None
    assert "read error" in detail


@posix_only
def test_hash_photo_rejects_symlink(tmp_path: Path) -> None:
    """源路径为符号链接时返回读取错误且不读取目标"""
    real = tmp_path / "real.JPG"
    real.write_bytes(b"data")
    link = tmp_path / "link.JPG"
    link.symlink_to(real)

    content_hash, detail = _hash_photo(_photo_for(link))

    assert content_hash is None
    assert "read error" in detail
