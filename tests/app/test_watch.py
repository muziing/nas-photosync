"""``watch`` 单次流程测试

所有时间相关逻辑通过替换 ``nas_photosync.app.watch._monotonic`` 与
``nas_photosync.app.watch._sleep`` 注入假时钟，测试中不会真实休眠。"""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.app.watch as watch
import nas_photosync.app.watch as watch_module
from nas_photosync.app.config import Config
from nas_photosync.app.hooks import (
    HOOK_WATCH_STATUS_CONFIG_ERROR,
    HOOK_WATCH_STATUS_PREFLIGHT_FAILED,
    HOOK_WATCH_STATUS_TIMEOUT,
)
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.platforms.locking import LockBusyError, operation_lock


class FakeClock:
    """可手动推进的单调时钟"""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    """替换 watch 模块的时钟与休眠"""
    fake = FakeClock()
    monkeypatch.setattr(watch, "_monotonic", fake.monotonic)
    monkeypatch.setattr(watch, "_sleep", fake.sleep)
    return fake


@pytest.fixture
def watch_config(tmp_path, monkeypatch):
    """创建 watch 测试配置，并模拟 OpenSSH 命令可用"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
    config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
    config._config["logging"]["file"] = str(tmp_path / "logs" / "nasphotosync.log")
    config._config["logging"]["level"] = "INFO"
    config._config["feedback"]["sound"]["mode"] = "off"
    config._config["feedback"]["notifications"]["mode"] = "off"
    config._config["source"]["watch"]["settle_sec"] = 0
    config._config["source"]["watch"]["poll_interval_sec"] = 1.0
    config._config["source"]["watch"]["timeout_sec"] = 0

    key_path = tmp_path / "key"
    key_path.write_text("fake-key", encoding="utf-8")
    known_hosts = tmp_path / "known_hosts"
    known_hosts.write_text("fake-host-key", encoding="utf-8")
    config._config["destination"]["photos_root"] = "/photos"
    config._config["destination"]["ledger_root"] = "/ledger"
    config._config["destination"]["sftp"]["host"] = "nas.local"
    config._config["destination"]["sftp"]["username"] = "user"
    config._config["destination"]["sftp"]["key_path"] = str(key_path)
    config._config["destination"]["sftp"]["known_hosts"] = str(known_hosts)

    monkeypatch.setattr(watch, "_check_openssh_commands", lambda: [])
    return config


@pytest.fixture
def card(tmp_path):
    """创建一个模拟相机卡目录"""
    path = tmp_path / "SD_CARD"
    path.mkdir()
    return path


def success_result(mount_point: Path | None = None) -> SyncResult:
    """构造成功结果"""
    return SyncResult(
        status=SyncStatus.SUCCESS,
        uploaded=1,
        message="同步完成",
        mount_point=mount_point,
    )


class TestWatchHelpers:
    """watch 内部辅助函数测试"""

    def test_monotonic_and_sleep_delegate(self, monkeypatch):
        """时钟与休眠封装委托给 time 模块"""
        monkeypatch.setattr(watch.time, "monotonic", lambda: 12.5)
        slept: list[float] = []
        monkeypatch.setattr(watch.time, "sleep", slept.append)

        assert watch._monotonic() == 12.5
        watch._sleep(0.25)
        assert slept == [0.25]

    def test_check_openssh_commands_reports_missing(self, monkeypatch):
        """只返回缺失的 OpenSSH 命令"""
        monkeypatch.setattr(
            watch.shutil,
            "which",
            lambda command: None if command == "sftp" else f"/usr/bin/{command}",
        )
        assert watch._check_openssh_commands() == ["sftp"]

    def test_is_file_handles_oserror(self, tmp_path, monkeypatch):
        """文件检查遇到 OSError 时返回 False"""

        def broken(_self) -> bool:
            raise OSError("denied")

        monkeypatch.setattr(Path, "is_file", broken)
        assert watch._is_file(tmp_path) is False

    def test_is_valid_card_uses_watch_semantics(self):
        """watch 识别不要求照片"""
        detector = MagicMock()
        detector.detect_camera_sd_card.return_value = True
        card = Path("/mnt/card")

        assert watch._is_valid_card(detector, card) is True
        detector.detect_camera_sd_card.assert_called_once_with(
            card,
            policy="balanced",
            log=True,
            include_videos=True,
        )

    def test_scan_candidates_invalid_mount_point(self):
        """显式挂载点无效时返回空候选"""
        detector = MagicMock()
        with patch("nas_photosync.app.watch._is_valid_card", return_value=False):
            assert (
                watch._scan_candidates(MagicMock(), detector, Path("/mnt/card")) == []
            )


class TestWatchTimeoutAndPolling:
    """等待、轮询与超时测试"""

    def test_timeout_returns_3(self, watch_config, clock):
        """无卡且超时返回 3，不调用同步"""
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[]),
            patch("nas_photosync.app.watch.run") as run_mock,
        ):
            assert watch.watch_once(watch_config, timeout=5, interval=1) == 3
        run_mock.assert_not_called()

    def test_timeout_sends_notification(self, watch_config, clock):
        """等待超时时发送通知"""
        notify = MagicMock()
        with patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[]):
            assert (
                watch.watch_once(
                    watch_config,
                    timeout=5,
                    interval=1,
                    notify_func=notify,
                )
                == 3
            )

        notification = notify.call_args.args[0]
        assert notification.title == "NAS PhotoSync：等待超时"
        assert "5 秒" in notification.body
        assert notification.urgency == "normal"

    def test_notification_failure_does_not_change_exit_code(self, watch_config, clock):
        """通知发送异常不影响超时退出码"""
        notify = MagicMock(side_effect=RuntimeError("notify failed"))
        with patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[]):
            assert (
                watch.watch_once(
                    watch_config,
                    timeout=5,
                    interval=1,
                    notify_func=notify,
                )
                == 3
            )

    def test_desktop_notifications_are_stubbed(self, watch_config):
        """测试环境不会构建真实桌面通知器（conftest 统一替换）"""
        notifier = watch.build_notifier(watch_config)
        assert isinstance(notifier, MagicMock)

    def test_scan_candidates_can_be_quiet(self, watch_config, card, caplog):
        """轮询扫描可以关闭命中日志，避免常驻容器每秒刷屏"""
        detector = MagicMock()
        detector.detect_camera_sd_card.return_value = True

        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[card]),
            caplog.at_level(logging.INFO),
        ):
            found = watch._scan_candidates(
                watch_config,
                detector,
                None,
                log_detection=False,
            )

        assert found == [card]
        detector.detect_camera_sd_card.assert_called_once_with(
            card,
            policy="balanced",
            log=False,
            include_videos=True,
        )
        assert not [
            record
            for record in caplog.records
            if "Camera SD card detected" in record.getMessage()
        ]

    def test_detected_logged_once_per_card(self, watch_config, clock, card, caplog):
        """同一张卡在等待期间只记录一条命中日志"""
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[card]),
            patch("nas_photosync.app.watch._is_valid_card", return_value=True),
            patch("nas_photosync.app.watch.run", return_value=success_result(card)),
            caplog.at_level(logging.INFO),
        ):
            assert watch.watch_once(watch_config) == 0

        detected = [
            record
            for record in caplog.records
            if "Camera card detected" in record.getMessage()
        ]
        assert len(detected) == 1

    def test_waiting_logged_once(self, watch_config, clock, caplog):
        """空闲轮询只记录一次等待日志，避免刷屏"""
        with caplog.at_level(logging.INFO):
            with patch(
                "nas_photosync.app.watch.list_candidate_mounts", return_value=[]
            ):
                assert watch.watch_once(watch_config, timeout=5, interval=1) == 3

        waiting = [
            record
            for record in caplog.records
            if "Waiting for an SD card" in record.getMessage()
        ]
        assert len(waiting) == 1

    def test_detail_mount_point_invalid_falls_back_to_polling(
        self, watch_config, clock, card, caplog
    ):
        """卡在稳定等待期间拔出时回到轮询，而不是直接退出"""
        watch_config._config["source"]["watch"]["settle_sec"] = 2
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[card]),
            patch(
                "nas_photosync.app.watch._is_valid_card",
                side_effect=[True, False, True, True],
            ),
            patch(
                "nas_photosync.app.watch.run",
                return_value=success_result(card),
            ),
            caplog.at_level(logging.INFO),
        ):
            assert watch.watch_once(watch_config) == 0

        assert "Card removed or invalid during settle wait" in caplog.text


class TestWatchDetection:
    """卡识别、多卡与空卡测试"""

    def test_existing_card_syncs_once(self, watch_config, clock, card):
        """启动时卡已插入，立即同步一次并退出 0"""
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[card]),
            patch("nas_photosync.app.watch._is_valid_card", return_value=True),
            patch(
                "nas_photosync.app.watch.run",
                return_value=success_result(card),
            ) as run_mock,
        ):
            assert watch.watch_once(watch_config) == 0

        run_mock.assert_called_once_with(
            mount_point=card,
            config=watch_config,
            policy="balanced",
            full_hash=False,
            verify_sample=None,
            dry_run=False,
        )

    def test_lock_path_error_returns_two(
        self, watch_config, clock, card, monkeypatch, caplog
    ):
        """锁路径不可用时 watch 返回 2 并记录错误，不调用同步"""
        from nas_photosync.platforms.locking import LockPathError

        def broken_lock(_config):
            raise LockPathError("Cannot use lock file /bad/lock")

        sync_mock = MagicMock(return_value=success_result(card))
        monkeypatch.setattr(watch, "_sync_lock", broken_lock)
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[card]),
            patch("nas_photosync.app.watch._is_valid_card", return_value=True),
            caplog.at_level(logging.ERROR),
        ):
            assert watch.watch_once(watch_config, sync_func=sync_mock) == 2
        assert "Cannot use local operation lock" in caplog.text
        sync_mock.assert_not_called()

    def test_sync_func_injection_avoids_patch(self, watch_config, clock, card):
        """通过 sync_func 注入同步函数，避免 patch 模块全局变量"""
        sync_mock = MagicMock(return_value=success_result(card))
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[card]),
            patch("nas_photosync.app.watch._is_valid_card", return_value=True),
        ):
            assert watch.watch_once(watch_config, sync_func=sync_mock) == 0

        sync_mock.assert_called_once()
        assert sync_mock.call_args.kwargs["mount_point"] == card

    def test_card_inserted_after_start(self, watch_config, clock, card):
        """启动时无卡，插入后识别并同步"""
        with (
            patch(
                "nas_photosync.app.watch.list_candidate_mounts",
                side_effect=[[], [card]],
            ),
            patch("nas_photosync.app.watch._is_valid_card", return_value=True),
            patch(
                "nas_photosync.app.watch.run",
                return_value=success_result(card),
            ),
        ):
            assert watch.watch_once(watch_config) == 0

    def test_normal_usb_is_ignored(self, watch_config, clock, tmp_path):
        """普通 U 盘被识别为无效卡，继续等待直到超时"""
        usb = tmp_path / "USB"
        usb.mkdir()
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[usb]),
            patch("nas_photosync.app.watch._is_valid_card", return_value=False),
            patch("nas_photosync.app.watch.run") as run_mock,
        ):
            assert watch.watch_once(watch_config, timeout=3, interval=1) == 3
        run_mock.assert_not_called()

    def test_empty_card_returns_zero(self, watch_config, clock, card):
        """空卡进入同步流程，NO_PHOTOS 返回 0"""
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[card]),
            patch("nas_photosync.app.watch._is_valid_card", return_value=True),
            patch(
                "nas_photosync.app.watch.run",
                return_value=SyncResult(
                    status=SyncStatus.NO_PHOTOS,
                    message="SD 卡中没有照片",
                    mount_point=card,
                ),
            ),
        ):
            assert watch.watch_once(watch_config) == 0

    def test_multiple_cards_use_first_and_ignore_others(
        self, watch_config, clock, tmp_path, caplog
    ):
        """多张有效卡只处理排序第一张，其余记录忽略"""
        first = tmp_path / "SD_A"
        second = tmp_path / "SD_B"
        first.mkdir()
        second.mkdir()

        with (
            patch(
                "nas_photosync.app.watch.list_candidate_mounts",
                return_value=[first, second],
            ),
            patch("nas_photosync.app.watch._is_valid_card", return_value=True),
            patch(
                "nas_photosync.app.watch.run",
                return_value=success_result(first),
            ) as run_mock,
            caplog.at_level(logging.INFO),
        ):
            assert watch.watch_once(watch_config) == 0

        assert run_mock.call_args.kwargs["mount_point"] == first
        assert f"Ignoring other candidate cards: {second}" in caplog.text

    def test_mount_point_mode_does_not_enumerate(self, watch_config, clock, card):
        """--mount-point 模式只检查指定路径，不做平台枚举"""
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts") as list_mock,
            patch("nas_photosync.app.watch._is_valid_card", return_value=True),
            patch(
                "nas_photosync.app.watch.run",
                return_value=success_result(card),
            ) as run_mock,
        ):
            assert watch.watch_once(watch_config, mount_point=card) == 0

        list_mock.assert_not_called()
        assert run_mock.call_args.kwargs["policy"] == "manual"


class TestWatchLockAndResults:
    """操作锁与同步结果测试"""

    def test_waiting_does_not_hold_operation_lock(self, watch_config, clock, card):
        """空闲等待期间可以获取操作锁，status 不会被阻塞"""
        acquired: list[bool] = []

        def fake_wait(*args, **kwargs):
            # 等待期间若能非阻塞获取锁，说明 watch 没有持有操作锁
            with operation_lock(watch_config.lock_path, blocking=False):
                acquired.append(True)
            return card

        with (
            patch("nas_photosync.app.watch._wait_for_card", side_effect=fake_wait),
            patch(
                "nas_photosync.app.watch.run",
                return_value=success_result(card),
            ),
        ):
            assert watch.watch_once(watch_config) == 0

        assert acquired == [True]

    def test_lock_busy_returns_1_without_queue(
        self, watch_config, clock, card, monkeypatch, caplog
    ):
        """锁被占用时直接警告退出，不排队等待"""
        blocking_calls: list[bool] = []

        @contextmanager
        def fake_lock(config, *, blocking=True):
            blocking_calls.append(blocking)
            raise LockBusyError("另一个操作正在运行")

        monkeypatch.setattr(watch, "operation_lock", fake_lock)
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[card]),
            patch("nas_photosync.app.watch._is_valid_card", return_value=True),
            patch("nas_photosync.app.watch.run") as run_mock,
            caplog.at_level(logging.INFO),
        ):
            assert watch.watch_once(watch_config) == 1

        assert blocking_calls == [False]
        run_mock.assert_not_called()
        assert "multi-card/concurrency is not supported" in caplog.text

    def test_sync_failure_returns_1(self, watch_config, clock, card):
        """同步失败返回 1"""
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[card]),
            patch("nas_photosync.app.watch._is_valid_card", return_value=True),
            patch(
                "nas_photosync.app.watch.run",
                return_value=SyncResult(
                    status=SyncStatus.UPLOAD_FAILED,
                    failed=1,
                    message="上传失败",
                ),
            ),
        ):
            assert watch.watch_once(watch_config) == 1

    def test_ctrl_c_while_waiting_returns_130(self, watch_config, clock):
        """等待期间 Ctrl+C 返回 130"""
        with patch(
            "nas_photosync.app.watch._wait_for_card",
            side_effect=KeyboardInterrupt,
        ):
            assert watch.watch_once(watch_config) == 130

    def test_ctrl_c_during_sync_returns_130(self, watch_config, clock, card):
        """同步期间 Ctrl+C 返回 130"""
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[card]),
            patch("nas_photosync.app.watch._is_valid_card", return_value=True),
            patch(
                "nas_photosync.app.watch.run",
                side_effect=KeyboardInterrupt,
            ),
        ):
            assert watch.watch_once(watch_config) == 130


class TestWatchPreflightAndOverrides:
    """启动预检、参数校验与卸载覆盖测试"""

    def test_missing_openssh_returns_2(self, watch_config, monkeypatch):
        """缺少 OpenSSH 命令时退出 2"""
        monkeypatch.setattr(watch, "_check_openssh_commands", lambda: ["ssh"])
        with patch("nas_photosync.app.watch.run") as run_mock:
            assert watch.watch_once(watch_config) == 2
        run_mock.assert_not_called()

    def test_missing_openssh_sends_notification(self, watch_config, monkeypatch):
        """预检失败时发送通知"""
        monkeypatch.setattr(watch, "_check_openssh_commands", lambda: ["ssh"])
        notify = MagicMock()

        assert watch.watch_once(watch_config, notify_func=notify) == 2

        notification = notify.call_args.args[0]
        assert notification.title == "NAS PhotoSync：watch 启动预检失败"
        assert "预检失败" in notification.body
        assert notification.urgency == "critical"

    def test_missing_key_only_warns(self, watch_config, clock, tmp_path, caplog):
        """私钥缺失只在启动时告警，不阻止继续等待"""
        watch_config._config["destination"]["sftp"]["key_path"] = str(
            tmp_path / "missing-key"
        )
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[]),
            caplog.at_level(logging.INFO),
        ):
            assert watch.watch_once(watch_config, timeout=2, interval=1) == 3

        assert "SSH private key not found" in caplog.text

    def test_missing_known_hosts_warns(self, watch_config, clock, tmp_path, caplog):
        """known_hosts 缺失只在启动时告警"""
        watch_config._config["destination"]["sftp"]["known_hosts"] = str(
            tmp_path / "missing-known-hosts"
        )
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[]),
            caplog.at_level(logging.INFO),
        ):
            assert watch.watch_once(watch_config, timeout=2, interval=1) == 3

        assert "known_hosts not found" in caplog.text

    def test_invalid_interval_returns_2(self, watch_config):
        """轮询间隔非法时退出 2"""
        notify = MagicMock()
        assert watch.watch_once(watch_config, interval=0, notify_func=notify) == 2
        assert watch.watch_once(watch_config, interval=-1, notify_func=notify) == 2
        assert notify.call_args.args[0].title == "NAS PhotoSync：watch 参数错误"

    def test_invalid_timeout_returns_2(self, watch_config):
        """超时为负时退出 2"""
        notify = MagicMock()
        assert watch.watch_once(watch_config, timeout=-1, notify_func=notify) == 2
        assert notify.call_args.args[0].title == "NAS PhotoSync：watch 参数错误"

    def test_invalid_watch_config_returns_2(self, watch_config):
        """watch 配置非法时退出 2"""
        watch_config._config["source"]["watch"]["poll_interval_sec"] = 0
        notify = MagicMock()
        assert watch.watch_once(watch_config, notify_func=notify) == 2
        assert notify.call_args.args[0].title == "NAS PhotoSync：watch 配置错误"

    def test_no_eject_overrides_config(self, watch_config, clock, card):
        """--no-eject 把配置临时覆盖为 never"""
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[card]),
            patch("nas_photosync.app.watch._is_valid_card", return_value=True),
            patch(
                "nas_photosync.app.watch.run",
                return_value=success_result(card),
            ),
        ):
            assert watch.watch_once(watch_config, eject=False) == 0

        assert watch_config.eject_after_sync == "never"

    def test_force_eject_overrides_config(self, watch_config, clock, card):
        """eject=True 把配置临时覆盖为 always"""
        with (
            patch("nas_photosync.app.watch.list_candidate_mounts", return_value=[card]),
            patch("nas_photosync.app.watch._is_valid_card", return_value=True),
            patch(
                "nas_photosync.app.watch.run",
                return_value=success_result(card),
            ),
        ):
            assert watch.watch_once(watch_config, eject=True) == 0

        assert watch_config.eject_after_sync == "always"

    def test_eject_override_failure_returns_2(self, watch_config, monkeypatch):
        """卸载覆盖失败时按配置错误退出 2"""

        def broken(_policy: str) -> None:
            raise ValueError("bad policy")

        monkeypatch.setattr(watch_config, "override_eject_after_sync", broken)
        notify = MagicMock()
        assert watch.watch_once(watch_config, eject=False, notify_func=notify) == 2
        assert notify.call_args.args[0].title == "NAS PhotoSync：watch 参数错误"


def test_preflight_local_backend_skips_openssh(tmp_path):
    """local 后端不要求 OpenSSH"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["destination"]["backend"] = "local"
    config._config["destination"]["local"] = {
        "photos_dir": str(tmp_path / "photos"),
        "ledger_dir": str(tmp_path / "ledger"),
    }
    assert watch._preflight(config) is True


def test_preflight_rejects_unimplemented_backend(tmp_path):
    """未实现后端在 watch 预检阶段拒绝"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["destination"]["backend"] = "smb"
    assert watch._preflight(config) is False


def test_preflight_webdav_checks_optional_dependency(tmp_path, monkeypatch):
    """webdav 预检检查可选依赖与离线配置，缺失/非法时拒绝启动"""
    from nas_photosync.target.webdav import WebDAVExtraMissingError

    password_file = tmp_path / "webdav.pass"
    password_file.write_text("secret\n", encoding="utf-8")
    if os.name != "nt":
        password_file.chmod(0o600)
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["destination"]["backend"] = "webdav"
    config._config["destination"]["photos_root"] = "/Photos"
    config._config["destination"]["ledger_root"] = "/.nas-photosync/ledger"
    config._config["destination"]["webdav"].update(
        {
            "url": "https://nas.example.test:5006",
            "username": "tester",
            "password_file": str(password_file),
        }
    )
    assert watch._preflight(config) is True

    config._config["destination"]["webdav"]["password_file"] = str(tmp_path / "missing")
    assert watch._preflight(config) is False

    def missing_httpx():
        """模拟未安装 webdav extra"""
        raise WebDAVExtraMissingError("install webdav extra")

    monkeypatch.setattr("nas_photosync.target.webdav.load_httpx", missing_httpx)
    assert watch._preflight(config) is False


class TestWatchNumericValidationAndInterruptibleWait:
    """watch 数值参数防御与可中断等待测试"""

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"interval": float("nan")},
            {"interval": float("inf")},
            {"interval": 1e12},
            {"interval": 10**400},
            {"interval": "nan"},
            {"timeout": float("nan")},
            {"timeout": float("inf")},
            {"timeout": 1e12},
            {"timeout": 10**400},
            {"timeout": "inf"},
        ],
    )
    def test_non_finite_overrides_return_two(self, watch_config, kwargs):
        """NaN/Infinity/溢出/超大参数安全返回 2 并通知"""
        notify = MagicMock()
        assert watch.watch_once(watch_config, notify_func=notify, **kwargs) == 2
        assert notify.call_args.args[0].title == "NAS PhotoSync：watch 参数错误"

    def test_sleep_interruptible_returns_early_when_already_stopped(self):
        """已请求停止时不再休眠"""
        slept: list[float] = []
        assert watch._sleep_interruptible(5, lambda: True, sleep_func=slept.append)
        assert slept == []

    def test_sleep_interruptible_splits_long_sleep(self):
        """长休眠按短分段执行并在结束后返回 False"""
        slept: list[float] = []
        assert not watch._sleep_interruptible(
            0.75, lambda: False, sleep_func=slept.append
        )
        assert slept == [0.25, 0.25, 0.25]

    def test_sleep_interruptible_stops_between_segments(self):
        """分段之间出现停止请求时立即返回 True"""
        slept: list[float] = []
        stopped = {"value": False}

        def fake_sleep(seconds: float) -> None:
            """记录分段休眠并模拟信号到达"""
            slept.append(seconds)
            stopped["value"] = True

        assert watch._sleep_interruptible(
            1.0, lambda: stopped["value"], sleep_func=fake_sleep
        )
        assert slept == [watch.INTERRUPTIBLE_SLEEP_STEP]

    def test_confirm_settle_interruptible_stops(self, monkeypatch, tmp_path):
        """稳定等待期间收到停止请求时返回 False 且不再确认卡"""
        slept: list[float] = []
        monkeypatch.setattr(watch, "_sleep", slept.append)
        detector = MagicMock()
        assert not watch._confirm_settle(
            detector, tmp_path, 2.0, should_stop=lambda: True
        )
        assert slept == []
        detector.detect_camera_sd_card.assert_not_called()

    def test_confirm_settle_interruptible_completes(self, monkeypatch, tmp_path):
        """稳定等待未收到停止请求时按分段完成并继续确认"""
        slept: list[float] = []
        monkeypatch.setattr(watch, "_sleep", slept.append)
        monkeypatch.setattr(watch, "_is_valid_card", lambda *a, **k: True)
        assert watch._confirm_settle(
            MagicMock(), tmp_path, 0.5, should_stop=lambda: False
        )
        assert slept == [0.25, 0.25]

    def test_wait_for_card_interruptible_without_timeout(
        self, watch_config, monkeypatch
    ):
        """无限等待在休眠分段期间响应停止请求"""
        stopped = {"value": False}
        slept: list[float] = []

        def fake_sleep(seconds: float) -> None:
            """记录分段休眠并设置停止请求"""
            slept.append(seconds)
            stopped["value"] = True

        monkeypatch.setattr(watch, "list_candidate_mounts", lambda *a, **k: [])
        monkeypatch.setattr(watch, "_sleep", fake_sleep)
        assert (
            watch._wait_for_card(
                watch_config,
                MagicMock(),
                mount_point=None,
                timeout=0,
                interval=5,
                settle_sec=0,
                should_stop=lambda: stopped["value"],
            )
            is None
        )
        assert slept and max(slept) <= watch.INTERRUPTIBLE_SLEEP_STEP

    def test_wait_for_card_interruptible_with_timeout(self, watch_config, monkeypatch):
        """有限超时等待在休眠分段期间响应停止请求"""
        stopped = {"value": False}

        def fake_sleep(seconds: float) -> None:
            """模拟信号在休眠期间到达"""
            stopped["value"] = True

        monkeypatch.setattr(watch, "list_candidate_mounts", lambda *a, **k: [])
        monkeypatch.setattr(watch, "_sleep", fake_sleep)
        assert (
            watch._wait_for_card(
                watch_config,
                MagicMock(),
                mount_point=None,
                timeout=5,
                interval=5,
                settle_sec=0,
                should_stop=lambda: stopped["value"],
            )
            is None
        )

    def test_wait_for_card_stops_after_settle_failure(
        self, watch_config, monkeypatch, tmp_path
    ):
        """候选卡稳定确认失败后若已请求停止则立即返回 None"""
        card = tmp_path / "card"
        card.mkdir()
        checks = iter([False, True])
        monkeypatch.setattr(watch, "_scan_candidates", lambda *a, **k: [card])
        monkeypatch.setattr(watch, "_is_valid_card", lambda *a, **k: False)
        assert (
            watch._wait_for_card(
                watch_config,
                MagicMock(),
                mount_point=card,
                timeout=5,
                interval=1,
                settle_sec=0,
                should_stop=lambda: next(checks, True),
            )
            is None
        )

    def test_wait_for_card_stops_after_confirm_settle_stopped(
        self, watch_config, monkeypatch, tmp_path
    ):
        """稳定等待期间收到停止请求时返回 None"""
        card = tmp_path / "card"
        card.mkdir()
        checks = iter([False, False, True])
        monkeypatch.setattr(watch, "_scan_candidates", lambda *a, **k: [card])
        monkeypatch.setattr(watch, "_sleep", lambda seconds: None)
        assert (
            watch._wait_for_card(
                watch_config,
                MagicMock(),
                mount_point=card,
                timeout=0,
                interval=1,
                settle_sec=2,
                should_stop=lambda: next(checks, True),
            )
            is None
        )

    def test_wait_for_card_stops_before_scanning(self, watch_config, monkeypatch):
        """进入等待前已收到停止请求时立即返回 None"""
        monkeypatch.setattr(
            watch, "_scan_candidates", lambda *a, **k: pytest.fail("should not scan")
        )
        assert (
            watch._wait_for_card(
                watch_config,
                MagicMock(),
                mount_point=None,
                timeout=0,
                interval=1,
                settle_sec=0,
                should_stop=lambda: True,
            )
            is None
        )

    def test_wait_for_card_interruptible_completes_interval(
        self, watch_config, monkeypatch
    ):
        """无限等待的间隔休眠完成后继续轮询，并在下一轮响应停止"""
        checks = iter([False, False, False, True])
        monkeypatch.setattr(watch, "list_candidate_mounts", lambda *a, **k: [])
        monkeypatch.setattr(watch, "_sleep", lambda seconds: None)
        assert (
            watch._wait_for_card(
                watch_config,
                MagicMock(),
                mount_point=None,
                timeout=0,
                interval=0.1,
                settle_sec=0,
                should_stop=lambda: next(checks, True),
            )
            is None
        )

    def test_wait_for_card_interruptible_times_out(
        self, watch_config, clock, monkeypatch
    ):
        """可中断等待在未收到停止请求时按超时返回 None"""
        monkeypatch.setattr(watch, "list_candidate_mounts", lambda *a, **k: [])
        assert (
            watch._wait_for_card(
                watch_config,
                MagicMock(),
                mount_point=None,
                timeout=0.25,
                interval=1,
                settle_sec=0,
                should_stop=lambda: False,
            )
            is None
        )


def make_config(tmp_path) -> Config:
    """构造 watch 配置，避免访问真实资源"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["destination"]["backend"] = "local"
    config._config["destination"]["local"] = {
        "photos_dir": str(tmp_path / "photos"),
        "ledger_dir": str(tmp_path / "ledger"),
    }
    config._config["feedback"]["sound"]["mode"] = "off"
    config._config["feedback"]["notifications"]["mode"] = "off"
    config._config["state"]["dir"] = str(tmp_path / "state")
    config._config["logging"]["file"] = str(tmp_path / "watch.log")
    return config


def test_timeout_emits_hook_with_structured_status(tmp_path, monkeypatch):
    """等待超时触发 failure 事件，status=watch_timeout、exit_code=3"""
    config = make_config(tmp_path)
    emit = MagicMock()
    now = {"value": 0.0}

    def fake_monotonic():
        """模拟单调时钟"""
        return now["value"]

    def fake_sleep(seconds):
        """推进模拟时钟并使首次等待直接超时"""
        now["value"] += 10.0

    monkeypatch.setattr(watch_module, "emit_watch_failure_hooks", emit)
    monkeypatch.setattr(watch_module, "_monotonic", fake_monotonic)
    monkeypatch.setattr(watch_module, "_sleep", fake_sleep)
    monkeypatch.setattr(watch_module, "list_candidate_mounts", lambda **kwargs: [])

    code = watch_module.watch_once(config, timeout=5, interval=1)

    assert code == 3
    emit.assert_called_once()
    kwargs = emit.call_args.kwargs
    assert kwargs["status"] == HOOK_WATCH_STATUS_TIMEOUT
    assert kwargs["exit_code"] == 3
    assert "5 seconds" in kwargs["detail"]


def test_preflight_failure_emits_hook(tmp_path, monkeypatch):
    """预检失败触发 watch_preflight_failed"""
    config = make_config(tmp_path)
    config._config["destination"]["backend"] = "sftp"
    emit = MagicMock()
    monkeypatch.setattr(watch_module, "emit_watch_failure_hooks", emit)
    monkeypatch.setattr(watch_module, "_check_openssh_commands", lambda: ["ssh"])

    assert watch_module.watch_once(config) == 2

    kwargs = emit.call_args.kwargs
    assert kwargs["status"] == HOOK_WATCH_STATUS_PREFLIGHT_FAILED
    assert kwargs["exit_code"] == 2


def test_argument_error_emits_hook(tmp_path, monkeypatch):
    """watch 参数非法触发 watch_config_error"""
    config = make_config(tmp_path)
    emit = MagicMock()
    monkeypatch.setattr(watch_module, "emit_watch_failure_hooks", emit)

    assert watch_module.watch_once(config, interval=0) == 2

    kwargs = emit.call_args.kwargs
    assert kwargs["status"] == HOOK_WATCH_STATUS_CONFIG_ERROR
    assert kwargs["detail"] == "poll interval must be greater than 0: 0"


def test_hook_exception_does_not_change_watch_exit_code(tmp_path, monkeypatch, caplog):
    """外部钩子异常不影响 watch 退出码"""
    config = make_config(tmp_path)

    def broken(*args, **kwargs):
        """模拟钩子调度失败"""
        raise RuntimeError("boom")

    now = {"value": 0.0}

    def fake_monotonic():
        """模拟单调时钟"""
        return now["value"]

    def fake_sleep(seconds):
        """推进模拟时钟并使首次等待直接超时"""
        now["value"] += 10.0

    monkeypatch.setattr(watch_module, "emit_watch_failure_hooks", broken)
    monkeypatch.setattr(watch_module, "_monotonic", fake_monotonic)
    monkeypatch.setattr(watch_module, "_sleep", fake_sleep)
    monkeypatch.setattr(watch_module, "list_candidate_mounts", lambda **kwargs: [])

    with caplog.at_level(logging.WARNING):
        assert watch_module.watch_once(config, timeout=1, interval=1) == 3

    assert "Failed to emit watch hook event: boom" in caplog.text
