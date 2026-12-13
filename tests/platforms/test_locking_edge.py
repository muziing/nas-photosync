"""
本地操作锁补充测试

覆盖锁文件写入失败、权限调整失败以及 Windows 字节范围锁分支。
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.platforms.locking as locking


class BrokenHandle:
    """写入时抛出 OSError 的文件句柄替身"""

    def seek(self, *_args):
        raise OSError("seek failed")


class TestPosixLockEdges:
    """POSIX 锁辅助分支测试"""

    def test_write_holder_pid_ignores_os_error(self, tmp_path, caplog):
        """写入 PID 失败只记录 debug，不影响加锁"""
        import logging

        with caplog.at_level(logging.DEBUG):
            locking._write_holder_pid(BrokenHandle(), tmp_path / "lock")

        assert "Cannot write lock file" in caplog.text

    def test_chmod_failure_does_not_block_lock(self, tmp_path):
        """chmod 失败时仍可加锁"""
        lock_path = tmp_path / "nas-photosync.lock"
        with patch.object(locking.os, "chmod", side_effect=OSError("denied")):
            with locking.operation_lock(lock_path, blocking=False):
                assert lock_path.exists()


class FakeMsvcrt(types.ModuleType):
    """模拟 msvcrt 字节范围锁"""

    LK_NBLCK = 2
    LK_UNLCK = 0

    def __init__(self) -> None:
        super().__init__("msvcrt")
        self.fail_acquire = 0
        self.fail_release = False
        self.calls: list[tuple[int, int]] = []

    def locking(self, fd: int, mode: int, length: int) -> None:
        self.calls.append((mode, length))
        if mode == self.LK_NBLCK and self.fail_acquire > 0:
            self.fail_acquire -= 1
            raise OSError("locked")
        if mode == self.LK_UNLCK and self.fail_release:
            raise OSError("unlock failed")


def load_windows_locking(monkeypatch) -> tuple[types.ModuleType, FakeMsvcrt]:
    """在伪 Windows 环境下按源码加载 locking 模块"""
    fake = FakeMsvcrt()
    monkeypatch.setitem(sys.modules, "msvcrt", fake)
    monkeypatch.setattr(sys, "platform", "win32")

    path = (
        Path(__file__).parents[2] / "src" / "nas_photosync" / "platforms" / "locking.py"
    )
    spec = importlib.util.spec_from_file_location("nasphotosync_locking_windows", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, fake


class TestWindowsLock:
    """Windows msvcrt 分支测试"""

    def test_acquire_writes_pid_and_releases(self, tmp_path, monkeypatch):
        module, fake = load_windows_locking(monkeypatch)
        lock_path = tmp_path / "nas-photosync.lock"

        with module.operation_lock(lock_path, blocking=False):
            # 首次写入会先初始化一个字节，然后写入 PID
            assert lock_path.read_text(encoding="utf-8").strip().isdigit()

        assert (fake.LK_NBLCK, 1) in fake.calls
        assert (fake.LK_UNLCK, 1) in fake.calls

    def test_nonblocking_conflict_raises(self, tmp_path, monkeypatch):
        module, fake = load_windows_locking(monkeypatch)
        lock_path = tmp_path / "nas-photosync.lock"

        with module.operation_lock(lock_path, blocking=False):
            fake.fail_acquire = 1
            with pytest.raises(module.LockBusyError):
                with module.operation_lock(lock_path, blocking=False):
                    pass

    def test_blocking_retries_until_acquired(self, tmp_path, monkeypatch):
        module, fake = load_windows_locking(monkeypatch)
        lock_path = tmp_path / "nas-photosync.lock"
        fake.fail_acquire = 1

        with patch.object(module.time, "sleep") as sleep:
            with module.operation_lock(lock_path, blocking=True):
                pass

        sleep.assert_called_once_with(module.WINDOWS_LOCK_RETRY_INTERVAL)
        assert (fake.LK_NBLCK, 1) in fake.calls

    def test_release_failure_is_ignored(self, tmp_path, monkeypatch):
        module, fake = load_windows_locking(monkeypatch)
        lock_path = tmp_path / "nas-photosync.lock"
        fake.fail_release = True

        # 释放失败不应影响上下文退出
        with module.operation_lock(lock_path, blocking=False):
            pass

    def test_lock_file_initialization_error_is_ignored(self, tmp_path, monkeypatch):
        """初始化锁文件失败时仍继续尝试加锁"""
        module, _fake = load_windows_locking(monkeypatch)
        lock_path = tmp_path / "nas-photosync.lock"

        fake_handle = MagicMock()
        fake_handle.fileno.return_value = 1
        fake_handle.write.side_effect = OSError("read-only")
        fake_handle.seek.return_value = 0

        with (
            patch.object(module.os, "fstat", return_value=MagicMock(st_size=0)),
            patch.object(module.os, "fdopen", return_value=fake_handle),
        ):
            module._acquire_platform_lock(
                fake_handle,
                blocking=False,
                path=lock_path,
            )

        assert fake_handle.write.called
