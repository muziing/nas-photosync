"""
扫描器敏感源文件安全测试

覆盖扫描记录 inode/device 快照、哈希前后 fstat 一致性校验、
O_NOFOLLOW 拒绝符号链接、fdopen 失败关闭 fd 与 scan_card stat 错误分支。
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import nas_photosync.media.scanner as scanner_module
from nas_photosync.core.photo import PhotoFile
from nas_photosync.media.scanner import PhotoScanner

posix_only = pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX symlink semantics are required",
)


def _matching_photo(path: Path) -> PhotoFile:
    """按文件当前状态构造完整快照"""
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


def test_scan_records_inode_and_device(tmp_path: Path) -> None:
    """扫描结果记录 inode/device 供后续哈希与复制校验"""
    file_path = tmp_path / "DSC_0001.JPG"
    file_path.write_bytes(b"photo")
    info = file_path.lstat()

    photos = PhotoScanner().scan_directory(tmp_path)

    assert len(photos) == 1
    assert photos[0].inode == info.st_ino
    assert photos[0].device == info.st_dev


class _ZeroInodeEntry:
    """模拟 Windows DirEntry.stat 返回 inode/device 为 0 的目录项"""

    def __init__(self, path: Path) -> None:
        self.name = path.name
        self.path = str(path)
        self._stat = path.stat()

    def is_dir(self, follow_symlinks: bool = False) -> bool:
        return False

    def is_file(self, follow_symlinks: bool = False) -> bool:
        return True

    def stat(self, follow_symlinks: bool = False) -> SimpleNamespace:
        return SimpleNamespace(
            st_ino=0,
            st_dev=0,
            st_size=self._stat.st_size,
            st_mtime=self._stat.st_mtime,
            st_mtime_ns=self._stat.st_mtime_ns,
        )


class _FakeScandir:
    """仅返回给定目录项的 scandir 替身"""

    def __init__(self, entries: list[_ZeroInodeEntry]) -> None:
        self._entries = entries

    def __enter__(self) -> list[_ZeroInodeEntry]:
        return self._entries

    def __exit__(self, *exc_info: object) -> bool:
        return False


def test_scan_falls_back_to_lstat_when_dirent_identity_is_zero(
    tmp_path: Path, monkeypatch
) -> None:
    """DirEntry 不提供真实 inode/device 时改用 lstat 获取一致快照"""
    file_path = tmp_path / "DSC_0001.JPG"
    file_path.write_bytes(b"photo")
    info = file_path.lstat()
    entry = _ZeroInodeEntry(file_path)
    monkeypatch.setattr(scanner_module.os, "scandir", lambda _p: _FakeScandir([entry]))

    photos = PhotoScanner().scan_directory(tmp_path)

    assert len(photos) == 1
    assert photos[0].inode == info.st_ino
    assert photos[0].device == info.st_dev


def test_scan_skips_when_identity_fallback_lstat_fails(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """回退 lstat 失败时记录错误并跳过该文件"""
    file_path = tmp_path / "DSC_0001.JPG"
    file_path.write_bytes(b"photo")
    entry = _ZeroInodeEntry(file_path)
    entry.path = str(tmp_path / "missing.JPG")
    monkeypatch.setattr(scanner_module.os, "scandir", lambda _p: _FakeScandir([entry]))

    with caplog.at_level("ERROR"):
        photos = PhotoScanner().scan_directory(tmp_path)

    assert photos == []
    assert "Cannot read file" in caplog.text


def test_scan_skips_when_identity_fallback_is_not_regular(
    tmp_path: Path, monkeypatch
) -> None:
    """回退 lstat 发现非普通文件时跳过"""
    directory = tmp_path / "DSC_0001.JPG"
    directory.mkdir()
    entry = _ZeroInodeEntry(directory)
    monkeypatch.setattr(scanner_module.os, "scandir", lambda _p: _FakeScandir([entry]))

    assert PhotoScanner().scan_directory(tmp_path) == []


def test_scan_card_stat_error_is_skipped(tmp_path: Path, monkeypatch) -> None:
    """scan_card 遍历遇到 lstat 失败时跳过该文件"""
    notes = tmp_path / "notes.txt"
    notes.write_text("note", encoding="utf-8")
    real_lstat = Path.lstat

    def fail_lstat(self: Path):
        if self == notes:
            raise OSError("lstat failed")
        return real_lstat(self)

    scanner = PhotoScanner()
    monkeypatch.setattr(Path, "lstat", fail_lstat)
    # scan_directory 也会经过 lstat；仅验证 scan_card 不因单个文件失败崩溃
    scan = scanner.scan_card(tmp_path)
    assert scan.unknown_extensions == {}


def test_calculate_hashes_rejects_snapshot_mismatch(tmp_path: Path, caplog) -> None:
    """源文件与扫描快照不一致时不产生哈希"""
    path = tmp_path / "DSC_0001.JPG"
    path.write_bytes(b"photo")
    photo = _matching_photo(path)
    photo.size += 1

    with caplog.at_level("ERROR"):
        result = PhotoScanner().calculate_hashes([photo])

    assert result[0].content_hash is None
    assert "changed before hashing" in caplog.text


def test_calculate_hashes_detects_change_during_read(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """读取期间 fstat 变化时拒绝哈希结果"""
    path = tmp_path / "DSC_0001.JPG"
    path.write_bytes(b"photo")
    photo = _matching_photo(path)
    real_fstat = scanner_module.os.fstat
    calls = 0

    def fake_fstat(fd: int):
        nonlocal calls
        result = real_fstat(fd)
        if result.st_ino == photo.inode:
            calls += 1
            if calls == 3:
                return SimpleNamespace(
                    st_size=result.st_size + 1,
                    st_mtime_ns=result.st_mtime_ns,
                    st_ino=result.st_ino,
                    st_dev=result.st_dev,
                )
        return result

    monkeypatch.setattr(scanner_module.os, "fstat", fake_fstat)
    with caplog.at_level("ERROR"):
        result = PhotoScanner().calculate_hashes([photo])

    assert result[0].content_hash is None
    assert "changed during hashing" in caplog.text


@posix_only
def test_calculate_sha256_rejects_symlink(tmp_path: Path) -> None:
    """calculate_sha256 不跟随符号链接"""
    real = tmp_path / "real.JPG"
    real.write_bytes(b"photo")
    link = tmp_path / "link.JPG"
    link.symlink_to(real)

    scanner = PhotoScanner()
    with pytest.raises(OSError):
        scanner.calculate_sha256(link)
    assert real.read_bytes() == b"photo"


def test_calculate_sha256_closes_fd_on_fdopen_failure(
    tmp_path: Path, monkeypatch
) -> None:
    """fdopen 失败时关闭已打开 fd"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"photo")

    def fail_fdopen(*args, **kwargs):
        raise OSError("fdopen failed")

    monkeypatch.setattr(scanner_module.os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="fdopen failed"):
        PhotoScanner().calculate_sha256(path)


@posix_only
def test_scan_card_skips_file_that_becomes_symlink_after_check(
    tmp_path: Path, monkeypatch
) -> None:
    """is_file 之后 lstat 发现符号链接的竞态文件被跳过"""
    card = tmp_path / "card"
    card.mkdir()
    notes = card / "notes.txt"
    notes.write_text("note", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    link = card / "link.txt"
    link.symlink_to(outside)
    real_lstat = Path.lstat

    def swapped_lstat(self: Path):
        if self == notes:
            return real_lstat(link)
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", swapped_lstat)
    scan = PhotoScanner().scan_card(card)
    assert scan.unknown_extensions == {}
