"""
``watch --loop`` 常驻流程测试

用注入的同步函数和假的等待/休眠函数验证循环、超时和预检分支，不访问真实
硬件或 NAS。
"""

from __future__ import annotations

import logging
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import nas_photosync.app.watch as watch_module
import nas_photosync.app.watch_loop as loop_module
from nas_photosync.app.config import Config
from nas_photosync.app.watch import INTERRUPTIBLE_SLEEP_STEP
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
    config._config["destination"]["local"] = {
        "photos_dir": str(tmp_path / "photos"),
        "ledger_dir": str(tmp_path / "ledger"),
    }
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
        monkeypatch.setattr(watch_module, "_apply_eject_override", lambda *a: False)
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


class TestWatchLoopRobustness:
    """watch --loop 数值配置与信号/等待健壮性"""

    @pytest.mark.parametrize(
        ("key", "value"),
        [
            ("loop_interval_sec", float("nan")),
            ("loop_interval_sec", float("inf")),
            ("loop_interval_sec", 10**400),
            ("loop_interval_sec", 1e12),
            ("removed_settle_sec", float("nan")),
            ("removed_settle_sec", -1),
            ("removed_settle_sec", 1e12),
        ],
    )
    def test_invalid_loop_config_returns_two(self, tmp_path, key, value):
        """非法 loop_interval_sec/removed_settle_sec 配置返回 2"""
        config = make_config(tmp_path)
        config._config["source"]["watch"][key] = value
        notify = MagicMock()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(watch_module, "_notify_watch_issue", notify)
            assert watch_loop(config) == 2
        assert notify.call_args.kwargs["hook_status"] == "watch_config_error"

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"interval": float("nan")},
            {"interval": float("inf")},
            {"interval": 1e12},
            {"interval": 10**400},
            {"timeout": float("nan")},
            {"timeout": float("inf")},
            {"timeout": 1e12},
            {"timeout": 10**400},
        ],
    )
    def test_non_finite_override_returns_two(self, tmp_path, kwargs):
        """NaN/Infinity/溢出/超大的 CLI 覆盖值返回 2"""
        config = make_config(tmp_path)
        notify = MagicMock()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(watch_module, "_notify_watch_issue", notify)
            assert watch_loop(config, **kwargs) == 2
        assert notify.call_args.kwargs["hook_status"] == "watch_config_error"

    def test_wait_for_removal_interruptible_sleep(self, tmp_path, monkeypatch):
        """等待卡片移除的轮询分段可被停止请求中断"""
        config = make_config(tmp_path)
        detector = MagicMock()
        card = tmp_path / "card"
        slept: list[float] = []
        stopped = {"value": False}

        def fake_sleep(seconds: float) -> None:
            """记录分段休眠并在首次休眠后请求停止"""
            slept.append(seconds)
            stopped["value"] = True

        monkeypatch.setattr(loop_module, "_scan_candidates", lambda *a, **k: [card])
        monkeypatch.setattr(loop_module, "_sleep", fake_sleep)
        _wait_for_removal(
            config,
            detector,
            card,
            settle_sec=0,
            interval=5,
            policy="manual",
            should_stop=lambda: stopped["value"],
        )
        assert slept == [INTERRUPTIBLE_SLEEP_STEP]

    @POSIX_SIGNALS_ONLY
    def test_lock_busy_wait_is_interruptible_and_logs_outside_handler(
        self, tmp_path, monkeypatch, caplog
    ):
        """锁冲突的长等待按短分段响应 SIGTERM，且信号日志在处理器外记录"""
        import os
        import signal

        from nas_photosync.platforms.locking import LockBusyError

        config = make_config(tmp_path)
        config._config["source"]["watch"]["loop_interval_sec"] = 30.0
        card = tmp_path / "card"
        card.mkdir()
        slept: list[float] = []

        def busy_lock(config):
            raise LockBusyError("busy")

        in_kill = {"active": False}
        logged: list[str] = []
        original_info = loop_module.logger.info

        def guarded_info(message, *args, **kwargs):
            """信号处理器执行期间禁止记录日志"""
            if in_kill["active"]:
                raise AssertionError("signal handler must not log")
            logged.append(str(message))
            original_info(message, *args, **kwargs)

        def fake_sleep(seconds):
            slept.append(seconds)
            in_kill["active"] = True
            try:
                os.kill(os.getpid(), signal.SIGTERM)
            finally:
                in_kill["active"] = False

        monkeypatch.setattr(loop_module, "_wait_for_card", lambda *a, **k: card)
        monkeypatch.setattr(loop_module, "_sync_lock", busy_lock)
        monkeypatch.setattr(loop_module, "_sleep", fake_sleep)
        monkeypatch.setattr(loop_module.logger, "info", guarded_info)

        with caplog.at_level(logging.INFO):
            assert watch_loop(config) == 0

        assert slept == [INTERRUPTIBLE_SLEEP_STEP]
        assert any("Received signal" in message for message in logged)

    def test_wait_for_removal_returns_immediately_when_stopped(self, tmp_path):
        """进入等待移除前已停止时不做扫描和休眠"""
        config = make_config(tmp_path)
        slept: list[float] = []
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                loop_module,
                "_scan_candidates",
                lambda *a, **k: pytest.fail("should not scan"),
            )
            mp.setattr(loop_module, "_sleep", slept.append)
            _wait_for_removal(
                config,
                MagicMock(),
                tmp_path / "card",
                settle_sec=0,
                interval=1,
                policy="manual",
                should_stop=lambda: True,
            )
        assert slept == []

    def test_lock_busy_waits_then_syncs(self, tmp_path, monkeypatch):
        """锁冲突时等待下一轮并在锁可用后继续同步"""
        from nas_photosync.platforms.locking import LockBusyError

        config = make_config(tmp_path)
        config._config["source"]["watch"]["loop_interval_sec"] = 0.0
        card = tmp_path / "card"
        card.mkdir()
        attempts = {"count": 0}

        def lock(_config):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise LockBusyError("busy")
            return nullcontext()

        sync = MagicMock(return_value=SyncResult(status=SyncStatus.SUCCESS))
        monkeypatch.setattr(loop_module, "_wait_for_card", lambda *a, **k: card)
        monkeypatch.setattr(loop_module, "_sync_lock", lock)
        monkeypatch.setattr(loop_module, "_sleep", lambda seconds: None)
        assert watch_loop(config, max_iterations=1, sync_func=sync) == 0
        assert attempts["count"] == 2
        assert sync.call_count == 1

    def test_keyboard_interrupt_during_sync_returns_130(self, tmp_path, monkeypatch):
        """同步阶段 Ctrl+C 返回 130"""
        config = make_config(tmp_path)
        card = tmp_path / "card"
        card.mkdir()
        monkeypatch.setattr(loop_module, "_wait_for_card", lambda *a, **k: card)
        monkeypatch.setattr(loop_module, "_sync_lock", lambda config: nullcontext())
        sync = MagicMock(side_effect=KeyboardInterrupt)
        assert watch_loop(config, sync_func=sync) == 130

    @POSIX_SIGNALS_ONLY
    def test_sigterm_during_removal_wait_stops(self, tmp_path, monkeypatch):
        """同步后在等待卡片移除期间收到 SIGTERM 时退出"""
        import os
        import signal

        config = make_config(tmp_path)
        card = tmp_path / "card"
        card.mkdir()
        monkeypatch.setattr(loop_module, "_wait_for_card", lambda *a, **k: card)
        monkeypatch.setattr(loop_module, "_sync_lock", lambda config: nullcontext())
        monkeypatch.setattr(
            loop_module,
            "_wait_for_removal",
            lambda *a, **k: os.kill(os.getpid(), signal.SIGTERM),
        )
        sync = MagicMock(return_value=SyncResult(status=SyncStatus.SUCCESS))
        assert watch_loop(config, sync_func=sync) == 0

    @POSIX_SIGNALS_ONLY
    def test_sigterm_during_post_removal_sleep_stops(self, tmp_path, monkeypatch):
        """卡片移除后空闲等待期间收到 SIGTERM 时退出"""
        import os
        import signal

        config = make_config(tmp_path)
        config._config["source"]["watch"]["loop_interval_sec"] = 30.0
        card = tmp_path / "card"
        card.mkdir()
        monkeypatch.setattr(loop_module, "_wait_for_card", lambda *a, **k: card)
        monkeypatch.setattr(loop_module, "_sync_lock", lambda config: nullcontext())
        monkeypatch.setattr(loop_module, "_wait_for_removal", lambda *a, **k: None)
        monkeypatch.setattr(
            loop_module,
            "_sleep",
            lambda seconds: os.kill(os.getpid(), signal.SIGTERM),
        )
        sync = MagicMock(return_value=SyncResult(status=SyncStatus.SUCCESS))
        assert watch_loop(config, sync_func=sync) == 0
