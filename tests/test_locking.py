"""
本地操作锁测试
"""

from __future__ import annotations

import stat
import threading

import pytest

from snapsync.config import Config
from snapsync.locking import LockBusyError, lock_path, operation_lock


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
        assert lock_path(config) == tmp_path / "state" / "snapsync.lock"


class TestOperationLock:
    """本地 flock 行为测试"""

    def test_nonblocking_conflict_raises(self, tmp_path):
        """非阻塞模式下，已持锁时立即失败"""
        config = make_config(tmp_path)
        with operation_lock(config, blocking=False):
            with pytest.raises(LockBusyError):
                with operation_lock(config, blocking=False):
                    pass

    def test_released_after_context_exit(self, tmp_path):
        """退出上下文后锁会被释放"""
        config = make_config(tmp_path)
        with operation_lock(config, blocking=False):
            pass
        with operation_lock(config, blocking=False):
            pass

    def test_lock_file_permissions(self, tmp_path):
        """锁文件权限为 600"""
        config = make_config(tmp_path)
        with operation_lock(config, blocking=False):
            mode = stat.S_IMODE(lock_path(config).stat().st_mode)
        assert mode == 0o600

    def test_blocking_waits_for_holder(self, tmp_path):
        """阻塞模式会等待其他持锁者释放"""
        config = make_config(tmp_path)
        acquired = threading.Event()
        release = threading.Event()

        def holder():
            with operation_lock(config, blocking=True):
                acquired.set()
                release.wait(timeout=5)

        thread = threading.Thread(target=holder)
        thread.start()
        assert acquired.wait(timeout=5)

        timer = threading.Timer(0.2, release.set)
        timer.start()
        try:
            with operation_lock(config, blocking=True):
                pass
        finally:
            timer.join()
            thread.join(timeout=5)

        assert not thread.is_alive()
