"""
源文件安全哈希原语测试

覆盖文件 SHA-256、源照片快照校验、fstat 一致性比较、符号链接拒绝以及
打开或读取失败时的描述符清理。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import nas_photosync.media.hashing as hashing_module
from nas_photosync.core.photo import PhotoFile
from nas_photosync.media.hashing import (
    SourceFileChangedError,
    hash_photo_file,
    sha256_regular_file,
    stat_snapshot_unchanged,
)

posix_only = pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX symlink semantics are required",
)


def _photo_for(path: Path) -> PhotoFile:
    """按文件当前状态构造完整扫描快照"""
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


def test_sha256_regular_file_chunked(tmp_path: Path) -> None:
    """分块读取与单次读取得到相同摘要"""
    path = tmp_path / "a.JPG"
    data = b"photo-payload" * 10
    path.write_bytes(data)

    assert sha256_regular_file(path, chunk_size=7) == hashlib.sha256(data).hexdigest()


@posix_only
def test_sha256_regular_file_rejects_symlink(tmp_path: Path) -> None:
    """不跟随符号链接读取目标文件"""
    real = tmp_path / "real.JPG"
    real.write_bytes(b"data")
    link = tmp_path / "link.JPG"
    link.symlink_to(real)

    with pytest.raises(OSError):
        sha256_regular_file(link)
    assert real.read_bytes() == b"data"


def test_sha256_regular_file_closes_fd_on_fdopen_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """fdopen 失败时关闭已打开的文件描述符"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")

    def fail_fdopen(*args: object, **kwargs: object) -> None:
        """模拟 fdopen 失败"""
        raise OSError("fdopen failed")

    real_close = os.close
    closed: list[int] = []

    def tracking_close(fd: int) -> None:
        """记录被关闭的文件描述符"""
        closed.append(fd)
        real_close(fd)

    monkeypatch.setattr(hashing_module.os, "fdopen", fail_fdopen)
    monkeypatch.setattr(hashing_module.os, "close", tracking_close)
    with pytest.raises(OSError, match="fdopen failed"):
        sha256_regular_file(path)
    assert closed


def test_stat_snapshot_unchanged_compares_all_fields() -> None:
    """大小、mtime、inode 或设备号任一变化都判定为已变化"""
    base = SimpleNamespace(
        st_size=10,
        st_mtime_ns=100,
        st_ino=1,
        st_dev=2,
    )
    assert stat_snapshot_unchanged(base, base) is True  # type: ignore[arg-type]

    for field, value in (
        ("st_size", 11),
        ("st_mtime_ns", 101),
        ("st_ino", 3),
        ("st_dev", 4),
    ):
        changed = SimpleNamespace(
            st_size=10,
            st_mtime_ns=100,
            st_ino=1,
            st_dev=2,
        )
        setattr(changed, field, value)
        assert (
            stat_snapshot_unchanged(base, changed) is False  # type: ignore[arg-type]
        )


def test_hash_photo_file_success(tmp_path: Path) -> None:
    """快照一致时返回完整 SHA-256"""
    path = tmp_path / "a.JPG"
    data = b"photo-data"
    path.write_bytes(data)

    assert hash_photo_file(_photo_for(path)) == hashlib.sha256(data).hexdigest()


def test_hash_photo_file_detects_snapshot_mismatch(tmp_path: Path) -> None:
    """打开后与扫描快照不一致时抛出 SourceFileChangedError"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")
    photo = _photo_for(path)
    photo.size += 1

    with pytest.raises(SourceFileChangedError, match="before hashing"):
        hash_photo_file(photo)


def test_hash_photo_file_detects_change_during_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """读取期间 fstat 变化时拒绝哈希结果"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")
    photo = _photo_for(path)
    real_fstat = hashing_module.os.fstat
    calls = 0

    def fake_fstat(fd: int) -> os.stat_result:
        """读取后 fstat 返回变化的 inode"""
        nonlocal calls
        result = real_fstat(fd)
        calls += 1
        if calls == 3:
            return SimpleNamespace(  # type: ignore[return-value]
                st_size=result.st_size,
                st_mtime_ns=result.st_mtime_ns,
                st_ino=result.st_ino + 1,
                st_dev=result.st_dev,
            )
        return result

    monkeypatch.setattr(hashing_module.os, "fstat", fake_fstat)
    with pytest.raises(SourceFileChangedError, match="during hashing"):
        hash_photo_file(photo, chunk_size=2)


def test_hash_photo_file_fstat_error_closes_fd(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """快照校验 fstat 失败时向上抛出错误并关闭文件描述符"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")
    photo = _photo_for(path)
    real_fstat = hashing_module.os.fstat
    calls = 0

    def fake_fstat(fd: int) -> os.stat_result:
        """open_regular_file 打开后，快照 fstat 失败"""
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("fstat failed")
        return real_fstat(fd)

    real_close = os.close
    closed: list[int] = []

    def tracking_close(fd: int) -> None:
        """记录被关闭的文件描述符"""
        closed.append(fd)
        real_close(fd)

    monkeypatch.setattr(hashing_module.os, "fstat", fake_fstat)
    monkeypatch.setattr(hashing_module.os, "close", tracking_close)
    with pytest.raises(OSError, match="fstat failed"):
        hash_photo_file(photo)
    assert closed


@posix_only
def test_hash_photo_file_rejects_symlink(tmp_path: Path) -> None:
    """源路径被替换为符号链接时拒绝读取"""
    real = tmp_path / "real.JPG"
    real.write_bytes(b"data")
    link = tmp_path / "link.JPG"
    link.symlink_to(real)

    with pytest.raises(OSError):
        hash_photo_file(_photo_for(link))
