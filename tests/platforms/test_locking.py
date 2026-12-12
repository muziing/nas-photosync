"""
本地操作锁测试
"""

from __future__ import annotations

import stat
import sys
import threading

import pytest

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
    config._config["ledger"]["local_dir"] = str(tmp_path / "state" / "ledger")
    config._config["ledger"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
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
