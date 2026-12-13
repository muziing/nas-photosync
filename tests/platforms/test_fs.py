"""
文件持久化辅助测试
"""

from __future__ import annotations

import os

import pytest

import nas_photosync.platforms.fs as fs


class TestFsyncFile:
    """文件 fsync 测试"""

    def test_fsync_file_calls_os_fsync(self, tmp_path, monkeypatch):
        """fsync_file 会打开文件并调用 os.fsync"""
        path = tmp_path / "sample.bin"
        path.write_bytes(b"data")

        calls: list[int] = []
        monkeypatch.setattr(fs.os, "fsync", lambda fd: calls.append(fd))

        fs.fsync_file(path)

        assert len(calls) == 1


class TestFsyncDirectory:
    """目录 fsync 测试"""

    def test_fsync_directory_posix(self, tmp_path, monkeypatch):
        """POSIX 下目录会执行 fsync"""
        monkeypatch.setattr(fs, "IS_WINDOWS", False)
        calls: list[int] = []
        monkeypatch.setattr(fs.os, "fsync", lambda fd: calls.append(fd))

        fs.fsync_directory(tmp_path)

        assert len(calls) == 1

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

        def raise_error(fd):
            raise OSError("disk error")

        monkeypatch.setattr(fs, "IS_WINDOWS", False)
        monkeypatch.setattr(fs.os, "fsync", raise_error)

        with pytest.raises(OSError):
            fs.atomic_replace(source, destination)

        assert destination.read_bytes() == b"payload"

    def test_fsync_file_uses_read_only_open(self, tmp_path, monkeypatch):
        """fsync_file 以只读方式打开，不修改文件内容"""
        path = tmp_path / "sample.bin"
        path.write_bytes(b"data")

        opened: list[tuple[object, int]] = []
        real_open = os.open

        def tracking_open(target, flags, *args, **kwargs):
            opened.append((target, flags))
            return real_open(target, flags, *args, **kwargs)

        monkeypatch.setattr(fs.os, "open", tracking_open)

        fs.fsync_file(path)

        assert opened
        assert opened[0][1] == os.O_RDONLY
