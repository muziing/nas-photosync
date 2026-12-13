"""
文件持久化辅助测试
"""

from __future__ import annotations

import os

import pytest

import nas_photosync.platforms.fs as fs


class TestFsyncDirectory:
    """目录 fsync 测试"""

    def test_fsync_directory_posix(self, tmp_path, monkeypatch):
        """POSIX 下目录会执行 fsync"""
        monkeypatch.setattr(fs, "IS_WINDOWS", False)
        opened: list[tuple[object, int]] = []
        calls: list[int] = []

        def fake_open(path, flags, *args, **kwargs):
            opened.append((path, flags))
            return 123

        monkeypatch.setattr(fs.os, "open", fake_open)
        monkeypatch.setattr(fs.os, "close", lambda fd: None)
        monkeypatch.setattr(fs.os, "fsync", lambda fd: calls.append(fd))

        fs.fsync_directory(tmp_path)

        assert calls == [123]
        assert opened
        assert opened[0][1] == os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)

    def test_fsync_directory_windows_is_noop(self, tmp_path, monkeypatch):
        """Windows 下跳过目录 fsync，不打开目录"""
        monkeypatch.setattr(fs, "IS_WINDOWS", True)

        def fail_open(*args, **kwargs):
            raise AssertionError("os.open should not be called on Windows")

        monkeypatch.setattr(fs.os, "open", fail_open)

        fs.fsync_directory(tmp_path)

    def test_fsync_directory_propagates_oserror(self, tmp_path, monkeypatch):
        """目录同步失败时抛出 OSError，由调用方决定如何处理"""
        monkeypatch.setattr(fs, "IS_WINDOWS", False)
        monkeypatch.setattr(fs.os, "open", lambda *args, **kwargs: 123)
        monkeypatch.setattr(fs.os, "close", lambda fd: None)

        def raise_error(fd):
            raise OSError("disk error")

        monkeypatch.setattr(fs.os, "fsync", raise_error)

        with pytest.raises(OSError):
            fs.fsync_directory(tmp_path)


class TestAtomicReplace:
    """原子替换测试"""

    def test_atomic_replace_moves_file_and_syncs_directory(self, tmp_path, monkeypatch):
        """替换后源文件消失、目标内容正确，并同步父目录"""
        source = tmp_path / "sample.bin.part"
        destination = tmp_path / "sample.bin"
        source.write_bytes(b"payload")

        synced: list[object] = []
        monkeypatch.setattr(fs, "fsync_directory", lambda path: synced.append(path))

        fs.atomic_replace(source, destination)

        assert not source.exists()
        assert destination.read_bytes() == b"payload"
        assert synced == [tmp_path]

    def test_atomic_replace_fsync_failure_leaves_replaced_file(
        self, tmp_path, monkeypatch
    ):
        """目录 fsync 失败时异常向上传播，但替换本身已完成"""
        source = tmp_path / "sample.bin.part"
        destination = tmp_path / "sample.bin"
        source.write_bytes(b"payload")

        def raise_error(path):
            raise OSError("disk error")

        monkeypatch.setattr(fs, "fsync_directory", raise_error)

        with pytest.raises(OSError):
            fs.atomic_replace(source, destination)

        assert destination.read_bytes() == b"payload"
