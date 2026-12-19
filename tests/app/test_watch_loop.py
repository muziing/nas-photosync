"""
``watch --loop`` 常驻流程测试

用注入的同步函数和假的等待/休眠函数验证循环、超时和预检分支，不访问真实
硬件或 NAS。
"""

from __future__ import annotations

import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import nas_photosync.app.watch_loop as loop_module
from nas_photosync.app.config import Config
from nas_photosync.app.watch_loop import _wait_for_removal, watch_loop
from nas_photosync.core.results import SyncResult, SyncStatus

# Windows 的 os.kill(pid, SIGTERM/SIGINT) 走 TerminateProcess，会直接杀掉
# pytest 进程而不是触发 Python 处理器；这些信号语义只在 POSIX 上有意义。
POSIX_SIGNALS_ONLY = pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX signal delivery is required to test the loop shutdown path",
)


def make_config(tmp_path: Path) -> Config:
    """构造不会真实等待或访问 NAS 的配置"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["destination"]["backend"] = "local"
    config._config["source"]["eject"] = "never"
    config._config["source"]["watch"].update(
        {
            "poll_interval_sec": 0.01,
            "settle_sec": 0,
            "loop_interval_sec": 0,
            "removed_settle_sec": 0,
        }
    )
    config._config["state"]["dir"] = str(tmp_path / "state")
    config._config["cache"]["dir"] = str(tmp_path / "cache")
    return config


class TestWatchLoop:
    """常驻流程主要分支"""

    def test_syncs_until_max_iterations(self, tmp_path, monkeypatch):
        """成功同步达到上限后正常返回"""
        config = make_config(tmp_path)
        card = tmp_path / "card"
        card.mkdir()
        sync = MagicMock(return_value=SyncResult(status=SyncStatus.SUCCESS))

        monkeypatch.setattr(loop_module, "_sleep", lambda seconds: None)
        monkeypatch.setattr(loop_module, "_wait_for_card", lambda *a, **k: card)
        monkeypatch.setattr(loop_module, "_scan_candidates", lambda *a, **k: [])
        monkeypatch.setattr(loop_module, "_sync_lock", lambda config: nullcontext())

        assert watch_loop(config, max_iterations=2, sync_func=sync) == 0
        assert sync.call_count == 2

    def test_timeout_returns_three(self, tmp_path, monkeypatch):
        """等待超时返回 3"""
        config = make_config(tmp_path)
        monkeypatch.setattr(loop_module, "_wait_for_card", lambda *a, **k: None)

        assert watch_loop(config, timeout=0.01) == 3

    def test_preflight_failure_returns_two(self, tmp_path):
        """预检失败返回 2"""
        config = make_config(tmp_path)
        config._config["destination"]["backend"] = "smb"
        assert watch_loop(config) == 2

    def test_wait_for_removal_returns_after_settle(self, tmp_path, monkeypatch):
        """卡片消失并稳定后结束等待"""
        config = make_config(tmp_path)
        detector = MagicMock()
        card = tmp_path / "card"
        calls = iter([[card], [], []])
        monkeypatch.setattr(
            loop_module, "_scan_candidates", lambda *a, **k: next(calls)
        )
        monkeypatch.setattr(loop_module, "_sleep", lambda seconds: None)
        monkeypatch.setattr(loop_module, "_monotonic", lambda: 10.0)

        _wait_for_removal(
            config,
            detector,
            card,
            settle_sec=0,
            interval=0.01,
            policy="manual",
            should_stop=lambda: False,
        )

    def test_invalid_interval_returns_two(self, tmp_path):
        """非法轮询间隔返回 2"""
        config = make_config(tmp_path)
        assert watch_loop(config, interval=0) == 2

    def test_invalid_timeout_returns_two(self, tmp_path):
        """非法等待超时返回 2"""
        config = make_config(tmp_path)
        assert watch_loop(config, timeout=-1) == 2

    def test_invalid_watch_settings_returns_two(self, tmp_path, monkeypatch):
        """watch_settings 抛错时返回 2"""
        config = make_config(tmp_path)

        def fail():
            raise ValueError("bad")

        monkeypatch.setattr(config, "watch_settings", fail)
        assert watch_loop(config) == 2

    def test_invalid_eject_override_returns_two(self, tmp_path, monkeypatch):
        """卸载覆盖失败时返回 2"""
        config = make_config(tmp_path)
        monkeypatch.setattr(loop_module, "_apply_eject_override", lambda *a: False)
        assert watch_loop(config) == 2

    @POSIX_SIGNALS_ONLY
    def test_sigterm_stops_loop(self, tmp_path, monkeypatch):
        """SIGTERM 让循环在等待后正常退出"""
        import os
        import signal

        config = make_config(tmp_path)
        card = tmp_path / "card"
        card.mkdir()

        def fake_wait(*args, **kwargs):
            os.kill(os.getpid(), signal.SIGTERM)
            return card

        monkeypatch.setattr(loop_module, "_wait_for_card", fake_wait)
        monkeypatch.setattr(loop_module, "_sleep", lambda seconds: None)

        assert watch_loop(config) == 0

    @POSIX_SIGNALS_ONLY
    def test_sigint_returns_130(self, tmp_path, monkeypatch):
        """SIGINT 返回 130"""
        import os
        import signal

        config = make_config(tmp_path)
        card = tmp_path / "card"
        card.mkdir()

        def fake_wait(*args, **kwargs):
            os.kill(os.getpid(), signal.SIGINT)
            return card

        monkeypatch.setattr(loop_module, "_wait_for_card", fake_wait)
        assert watch_loop(config) == 130

    @POSIX_SIGNALS_ONLY
    def test_lock_busy_waits_and_stops(self, tmp_path, monkeypatch):
        """锁冲突时继续等待，收到信号后退出"""
        import os
        import signal

        from nas_photosync.platforms.locking import LockBusyError

        config = make_config(tmp_path)
        card = tmp_path / "card"
        card.mkdir()

        monkeypatch.setattr(loop_module, "_wait_for_card", lambda *a, **k: card)

        def busy_lock(config):
            raise LockBusyError("busy")

        def fake_sleep(seconds):
            os.kill(os.getpid(), signal.SIGTERM)

        monkeypatch.setattr(loop_module, "_sync_lock", busy_lock)
        monkeypatch.setattr(loop_module, "_sleep", fake_sleep)

        assert watch_loop(config) == 0

    def test_lock_path_error_returns_two(self, tmp_path, monkeypatch):
        """锁路径不可用时 loop 立即返回 2，不继续等待"""
        from nas_photosync.platforms.locking import LockPathError

        config = make_config(tmp_path)
        card = tmp_path / "card"
        card.mkdir()
        monkeypatch.setattr(loop_module, "_wait_for_card", lambda *a, **k: card)

        def broken_lock(_config):
            raise LockPathError("Cannot use lock file /bad/lock")

        monkeypatch.setattr(loop_module, "_sync_lock", broken_lock)
        assert watch_loop(config, sync_func=MagicMock()) == 2

    def test_wait_for_removal_resets_when_present(self, tmp_path, monkeypatch):
        """卡片仍存在时重置消失计时，停止信号可退出"""
        config = make_config(tmp_path)
        detector = MagicMock()
        card = tmp_path / "card"
        checks = iter([False, False, True])
        seen: list[dict[str, object]] = []

        def fake_scan(*args: object, **kwargs: object) -> list[Path]:
            seen.append(dict(kwargs))
            return [card]

        monkeypatch.setattr(loop_module, "_scan_candidates", fake_scan)
        monkeypatch.setattr(loop_module, "_sleep", lambda seconds: None)

        _wait_for_removal(
            config,
            detector,
            card,
            settle_sec=1,
            interval=0.01,
            policy="manual",
            should_stop=lambda: next(checks, True),
        )

        # 轮询"卡是否还在"时不能每秒输出命中日志
        assert seen and all(item.get("log_detection") is False for item in seen)

    def test_wait_for_removal_waits_for_settle(self, tmp_path, monkeypatch):
        """消失后未满稳定时间继续等待，满后返回"""
        config = make_config(tmp_path)
        detector = MagicMock()
        card = tmp_path / "card"
        times = iter([0.0, 0.1, 2.0])
        monkeypatch.setattr(loop_module, "_scan_candidates", lambda *a, **k: [])
        monkeypatch.setattr(loop_module, "_sleep", lambda seconds: None)
        monkeypatch.setattr(loop_module, "_monotonic", lambda: next(times))

        _wait_for_removal(
            config,
            detector,
            card,
            settle_sec=1,
            interval=0.01,
            policy="manual",
            should_stop=lambda: False,
        )
