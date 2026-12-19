"""
本地缓存敏感权限、符号链接与源文件一致性测试

覆盖 0o700/0o600 权限（含 umask 022/002）、预置 .part/源文件符号链接、
inode 快照不一致、fdopen/fstat 失败清理以及 get_cache_size 跳过异常项。
"""

from __future__ import annotations

import os
import stat
from contextlib import contextmanager
from pathlib import Path

import pytest

import nas_photosync.sync.cache as cache_module
from nas_photosync.core.photo import PhotoFile
from nas_photosync.sync.cache import LocalCache, SourceChangedError

posix_only = pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX permission and symlink semantics are required",
)


@contextmanager
def _umask(value: int):
    """临时设置进程 umask 并在退出时恢复"""
    previous = os.umask(value)
    try:
        yield
    finally:
        os.umask(previous)


def _make_cache(tmp_path: Path, name: str = "cache") -> LocalCache:
    """创建并开启一次缓存会话"""
    cache = LocalCache(
        str(tmp_path / name),
        max_cache_size_gb=10.0,
        min_free_gb=0.0,
        check_ssd=False,
    )
    cache.create_session("session")
    return cache


def _make_photo(source: Path, **overrides: object) -> PhotoFile:
    """按源文件当前状态构造 PhotoFile 快照"""
    info = source.lstat()
    values: dict[str, object] = {
        "path": source,
        "filename": source.name,
        "size": info.st_size,
        "modification_time": info.st_mtime,
        "modification_time_ns": info.st_mtime_ns,
        "inode": info.st_ino,
        "device": info.st_dev,
    }
    values.update(overrides)
    return PhotoFile(**values)  # type: ignore[arg-type]


@posix_only
@pytest.mark.parametrize("mask", [0o022, 0o002])
def test_cache_dirs_and_files_are_private(tmp_path: Path, mask: int) -> None:
    """严格与宽松 umask 下缓存目录 0700、.part 与最终照片 0600"""
    source = tmp_path / "DSC_0001.JPG"
    source.write_bytes(b"photo-data")

    with _umask(mask):
        cache = _make_cache(tmp_path, f"cache-{mask:o}")
        session = cache.session_dir
        assert session is not None
        staged = cache.stage_photo(_make_photo(source))
        cached = cache.commit_staged(staged)

    assert stat.S_IMODE(cache.cache_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(session.stat().st_mode) == 0o700
    assert stat.S_IMODE(cached.cached_path.stat().st_mode) == 0o600


@posix_only
def test_preset_part_symlink_is_not_followed(tmp_path: Path) -> None:
    """预置 .part 符号链接时 O_EXCL/O_NOFOLLOW 失败且不写穿目标"""
    source = tmp_path / "DSC_0001.JPG"
    source.write_bytes(b"photo-data")
    cache = _make_cache(tmp_path)
    session = cache.session_dir
    assert session is not None
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"keep")
    part = session / "00001-DSC_0001.JPG.part"
    part.symlink_to(outside)

    with pytest.raises(FileExistsError):
        cache.stage_photo(_make_photo(source))

    assert outside.read_bytes() == b"keep"
    assert not (session / "00001-DSC_0001.JPG").exists()


@posix_only
def test_symlink_source_is_rejected(tmp_path: Path) -> None:
    """源文件被替换为符号链接时以 O_NOFOLLOW 拒绝并归类为源变化"""
    real = tmp_path / "real.JPG"
    real.write_bytes(b"photo-data")
    link = tmp_path / "linked.JPG"
    link.symlink_to(real)
    cache = _make_cache(tmp_path)

    with pytest.raises(SourceChangedError, match="cannot be opened safely"):
        cache.stage_photo(_make_photo(link))

    assert real.read_bytes() == b"photo-data"


def test_inode_change_before_copy_is_rejected(tmp_path: Path) -> None:
    """扫描记录的 inode 与打开后的 fstat 不一致时拒绝复制"""
    source = tmp_path / "DSC_0001.JPG"
    source.write_bytes(b"photo-data")
    cache = _make_cache(tmp_path)
    info = source.lstat()
    photo = _make_photo(source, inode=info.st_ino + 1)

    with pytest.raises(SourceChangedError, match="inode changed"):
        cache.stage_photo(photo)

    session = cache.session_dir
    assert session is not None
    assert list(session.iterdir()) == []


def test_fstat_failure_closes_source_fd_and_cleans_part(
    tmp_path: Path, monkeypatch
) -> None:
    """复制前 fstat 失败时关闭已打开源 fd 且不留 .part"""
    source = tmp_path / "DSC_0001.JPG"
    source.write_bytes(b"photo-data")
    cache = _make_cache(tmp_path)
    photo = _make_photo(source)
    real_fstat = cache_module.os.fstat
    calls = 0

    def fake_fstat(fd: int):
        nonlocal calls
        result = real_fstat(fd)
        if result.st_ino == photo.inode:
            calls += 1
            if calls == 2:
                raise OSError("fstat denied")
        return result

    monkeypatch.setattr(cache_module.os, "fstat", fake_fstat)
    with pytest.raises(OSError, match="fstat denied"):
        cache.stage_photo(photo)

    session = cache.session_dir
    assert session is not None
    assert list(session.iterdir()) == []


def test_dst_fdopen_failure_cleans_up(tmp_path: Path, monkeypatch) -> None:
    """目标 fdopen 失败时关闭源句柄、目标 fd 并清理半成品"""
    source = tmp_path / "DSC_0001.JPG"
    source.write_bytes(b"photo-data")
    cache = _make_cache(tmp_path)
    real_fdopen = os.fdopen
    calls = 0

    def fake_fdopen(fd: int, mode: str = "r", *args, **kwargs):
        nonlocal calls
        calls += 1
        if mode == "wb":
            raise OSError("fdopen failed")
        return real_fdopen(fd, mode, *args, **kwargs)

    monkeypatch.setattr(cache_module.os, "fdopen", fake_fdopen)
    with pytest.raises(OSError, match="fdopen failed"):
        cache.stage_photo(_make_photo(source))

    session = cache.session_dir
    assert session is not None
    assert list(session.iterdir()) == []
    assert calls >= 2


def test_hash_file_closes_fd_when_fdopen_fails(tmp_path: Path, monkeypatch) -> None:
    """_hash_file 在 fdopen 失败时关闭已打开 fd"""
    path = tmp_path / "data.bin"
    path.write_bytes(b"data")

    def fail_fdopen(*args, **kwargs):
        raise OSError("fdopen boom")

    monkeypatch.setattr(cache_module.os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="fdopen boom"):
        cache_module._hash_file(path)


@posix_only
def test_commit_rejects_symlinked_part(tmp_path: Path) -> None:
    """commit_staged 发现 .part 被替换为符号链接时拒绝写穿目标"""
    source = tmp_path / "DSC_0001.JPG"
    source.write_bytes(b"photo-data")
    cache = _make_cache(tmp_path)
    staged = cache.stage_photo(_make_photo(source))
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"keep")
    staged.part_path.unlink()
    staged.part_path.symlink_to(outside)

    with pytest.raises(OSError):
        cache.commit_staged(staged)

    assert outside.read_bytes() == b"keep"


@posix_only
def test_get_cache_size_skips_lstat_errors_and_symlinks(
    tmp_path: Path, monkeypatch
) -> None:
    """缓存大小统计跳过 lstat 失败与符号链接项"""
    cache = _make_cache(tmp_path)
    session = cache.session_dir
    assert session is not None
    real = session / "real.bin"
    real.write_bytes(b"12345")
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"x" * 100)
    (session / "link.bin").symlink_to(outside)

    assert cache.get_cache_size() == 5
    real_lstat = Path.lstat

    def fail_lstat(self: Path):
        if self == real:
            raise OSError("lstat failed")
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fail_lstat)
    assert cache.get_cache_size() == 0
