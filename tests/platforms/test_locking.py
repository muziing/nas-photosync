"""本地操作锁测试"""

from __future__ import annotations

import importlib.util
import os
import stat
import sys
import threading
import types
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.platforms.locking as locking
from nas_photosync.app.config import Config
from nas_photosync.platforms.locking import LockBusyError, operation_lock

# Windows 专属测试标记：非 Windows 环境自动跳过
windows_only = pytest.mark.skipif(
    sys.platform != "win32",
    reason="仅在 Windows 上验证 msvcrt 字节范围锁",
)


def make_config(tmp_path):
    """创建使用临时账本目录的配置"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
    config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
    return config


class TestLockPath:
    """锁文件路径测试"""

    def test_lock_path_next_to_ledger(self, tmp_path):
        """锁文件位于账本本地目录的父目录"""
        config = make_config(tmp_path)
        assert config.lock_path == tmp_path / "state" / "nas-photosync.lock"


class TestOperationLock:
    """本地文件锁行为测试"""

    def test_nonblocking_conflict_raises(self, tmp_path):
        """非阻塞模式下，已持锁时立即失败"""
        config = make_config(tmp_path)
        with operation_lock(config.lock_path, blocking=False):
            with pytest.raises(LockBusyError):
                with operation_lock(config.lock_path, blocking=False):
                    pass

    def test_released_after_context_exit(self, tmp_path):
        """退出上下文后锁会被释放"""
        config = make_config(tmp_path)
        with operation_lock(config.lock_path, blocking=False):
            pass
        with operation_lock(config.lock_path, blocking=False):
            pass

    def test_nonexistent_ledger_dir_is_created(self, tmp_path):
        """首次加锁时会创建锁文件所在目录"""
        config = make_config(tmp_path)
        with operation_lock(config.lock_path, blocking=False):
            assert config.lock_path.exists()

    @pytest.mark.skipif(
        sys.platform == "win32",
        reason="Windows 下 chmod 权限位语义与 POSIX 不同",
    )
    def test_lock_file_permissions(self, tmp_path):
        """锁文件权限为 600"""
        config = make_config(tmp_path)
        with operation_lock(config.lock_path, blocking=False):
            mode = stat.S_IMODE(config.lock_path.stat().st_mode)
        assert mode == 0o600

    def test_blocking_waits_for_holder(self, tmp_path):
        """阻塞模式会等待其他持锁者释放"""
        config = make_config(tmp_path)
        acquired = threading.Event()
        release = threading.Event()

        def holder():
            with operation_lock(config.lock_path, blocking=True):
                acquired.set()
                release.wait(timeout=5)

        thread = threading.Thread(target=holder)
        thread.start()
        assert acquired.wait(timeout=5)

        timer = threading.Timer(0.2, release.set)
        timer.start()
        try:
            with operation_lock(config.lock_path, blocking=True):
                pass
        finally:
            timer.join()
            thread.join(timeout=5)

        assert not thread.is_alive()


@windows_only
class TestWindowsLock:
    """Windows 下 msvcrt 文件锁行为测试

    当前开发环境为 Linux，本类属于“单元测试已覆盖、实机待验证”：

    - 验证加锁、释放、重复加锁的完整流程；
    - 验证非阻塞冲突会转换为 ``LockBusyError``；
    - 验证阻塞模式在锁空闲时立即返回。
    """

    def test_acquire_release_roundtrip(self, tmp_path):
        """加锁 → 释放 → 再次加锁应成功"""
        config = make_config(tmp_path)
        with operation_lock(config.lock_path, blocking=False):
            assert config.lock_path.exists()
        # 释放后同一进程应能立刻重新获取
        with operation_lock(config.lock_path, blocking=False):
            pass

    def test_nonblocking_conflict_raises(self, tmp_path):
        """非阻塞模式下第二次加锁应抛出 LockBusyError"""
        config = make_config(tmp_path)
        with operation_lock(config.lock_path, blocking=False):
            with pytest.raises(LockBusyError):
                with operation_lock(config.lock_path, blocking=False):
                    pass

    def test_blocking_acquire_when_free(self, tmp_path):
        """锁空闲时阻塞模式应立即获取成功"""
        config = make_config(tmp_path)
        with operation_lock(config.lock_path, blocking=True):
            pass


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


class TestLockingEdgeWindowsLock:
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


@posix_only
@pytest.mark.parametrize("mask", [0o022, 0o002])
def test_lock_parent_and_file_permissions(tmp_path: Path, mask: int) -> None:
    """严格与宽松 umask 下锁目录 0700、锁文件 0600"""
    state = tmp_path / f"state-{mask:o}"
    lock_path = state / "nas-photosync.lock"
    with _umask(mask):
        with locking.operation_lock(lock_path, blocking=False):
            assert lock_path.exists()
    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600


@posix_only
def test_loose_lock_parent_is_tightened(tmp_path: Path, caplog) -> None:
    """已有宽松锁父目录被收紧并告警"""
    state = tmp_path / "state"
    state.mkdir(mode=0o755)
    os.chmod(state, 0o755)
    lock_path = state / "nas-photosync.lock"

    with caplog.at_level("WARNING"):
        with locking.operation_lock(lock_path, blocking=False):
            pass

    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    assert "Tightening permissions of lock directory" in caplog.text


@posix_only
def test_symlink_lock_file_is_rejected(tmp_path: Path) -> None:
    """预置锁文件符号链接被 O_NOFOLLOW 拒绝且不写穿目标"""
    outside = tmp_path / "outside.lock"
    outside.write_text("keep\n", encoding="utf-8")
    lock_path = tmp_path / "nas-photosync.lock"
    lock_path.symlink_to(outside)

    with pytest.raises(locking.LockPathError) as exc_info:
        with locking.operation_lock(lock_path, blocking=False):
            pass
    assert "Cannot use lock file" in str(exc_info.value)
    assert isinstance(exc_info.value, OSError)
    assert outside.read_text(encoding="utf-8") == "keep\n"


@posix_only
def test_lock_file_owner_mismatch_rejected(tmp_path: Path) -> None:
    """锁文件属主与当前用户不一致时拒绝加锁"""
    lock_path = tmp_path / "nas-photosync.lock"
    real_fstat = locking.os.fstat

    def fake_fstat(fd: int):
        result = real_fstat(fd)
        return SimpleNamespace(
            st_mode=result.st_mode,
            st_uid=os.geteuid() + 1,
        )

    locking.os.fstat = fake_fstat  # type: ignore[assignment]
    try:
        with pytest.raises(OSError, match="owned by uid"):
            with locking.operation_lock(lock_path, blocking=False):
                pass
    finally:
        locking.os.fstat = real_fstat  # type: ignore[assignment]


@posix_only
def test_lock_fchmod_failure_is_tolerated(tmp_path: Path, monkeypatch, caplog) -> None:
    """fchmod 失败只记录 debug，不影响加锁"""
    lock_path = tmp_path / "nas-photosync.lock"

    def fail_fchmod(fd: int, mode: int) -> None:
        raise OSError("chmod unsupported")

    monkeypatch.setattr(locking.os, "fchmod", fail_fchmod)
    with caplog.at_level("DEBUG"):
        with locking.operation_lock(lock_path, blocking=False):
            assert lock_path.exists()
    assert "Cannot adjust lock file permissions" in caplog.text


def test_lock_fdopen_failure_closes_fd(tmp_path: Path, monkeypatch) -> None:
    """fdopen 失败时关闭已打开的锁文件 fd"""
    lock_path = tmp_path / "nas-photosync.lock"
    closed: list[int] = []
    real_close = os.close

    def fake_close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    def fail_fdopen(*args, **kwargs):
        raise OSError("fdopen failed")

    monkeypatch.setattr(locking.os, "close", fake_close)
    monkeypatch.setattr(locking.os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="fdopen failed"):
        with locking.operation_lock(lock_path, blocking=False):
            pass
    assert closed


def test_locking_windows_branch_skips_owner_and_fchmod(
    tmp_path: Path, monkeypatch
) -> None:
    """IS_WINDOWS 为真时跳过属主与 fchmod 检查"""
    lock_path = tmp_path / "nas-photosync.lock"
    monkeypatch.setattr(locking, "IS_WINDOWS", True)
    with locking.operation_lock(lock_path, blocking=False):
        assert lock_path.exists()
