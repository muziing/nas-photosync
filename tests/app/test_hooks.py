"""
外部命令钩子调度与配置解析测试
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import nas_photosync.app.hooks as hooks_module
from nas_photosync.app.config import Config
from nas_photosync.app.config_models import HookCommandSettings
from nas_photosync.app.hooks import (
    HOOK_EVENT_DRY_RUN,
    HOOK_EVENT_EJECTED,
    HOOK_EVENT_FAILURE,
    HOOK_EVENT_NO_PHOTOS,
    HOOK_EVENT_PARTIAL,
    HOOK_EVENT_STARTED,
    HOOK_EVENT_SUCCESS,
    HOOK_WATCH_STATUS_TIMEOUT,
    MAX_HOOK_LOG_CHARS,
    HookDispatcher,
    _build_environment,
    _stringify,
    _truncate_output,
    build_hook_dispatcher,
    classify_sync_event,
    emit_ejected_hooks,
    emit_sync_result_hooks,
    emit_watch_failure_hooks,
)
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.platforms.command import CommandOutcome


def hook_settings(
    events: tuple[str, ...] = ("success",),
    *,
    command: tuple[str, ...] = ("/usr/bin/hook",),
    timeout_sec: float = 10.0,
) -> HookCommandSettings:
    """构造一条已校验的钩子配置"""
    return HookCommandSettings(
        command=command,
        events=events,
        timeout_sec=timeout_sec,
    )


class TestClassifySyncEvent:
    """同步结果到事件名的映射"""

    def test_benign_skip_returns_none(self):
        """良性跳过不触发任何事件"""
        result = SyncResult(status=SyncStatus.NOT_CAMERA_CARD, benign=True)
        assert classify_sync_event(result, dry_run=True) is None

    def test_dry_run_has_dedicated_event(self):
        """dry-run 只产生 dry_run 事件"""
        result = SyncResult(status=SyncStatus.SUCCESS, uploaded=3)
        assert classify_sync_event(result, dry_run=True) == HOOK_EVENT_DRY_RUN

    @pytest.mark.parametrize(
        ("status", "uploaded"),
        [
            (SyncStatus.SUCCESS, 1),
            (SyncStatus.SUCCESS, 0),
            (SyncStatus.NO_PHOTOS, 0),
            (SyncStatus.UPLOAD_FAILED, 2),
            (SyncStatus.UPLOAD_FAILED, 0),
            (SyncStatus.ERROR, 0),
        ],
    )
    def test_result_categories(self, status, uploaded):
        """成功、无照片、部分成功与失败四类互斥"""
        result = SyncResult(status=status, uploaded=uploaded, failed=1)
        event = classify_sync_event(result)
        expected = {
            (SyncStatus.SUCCESS, 1): HOOK_EVENT_SUCCESS,
            (SyncStatus.SUCCESS, 0): HOOK_EVENT_NO_PHOTOS,
            (SyncStatus.NO_PHOTOS, 0): HOOK_EVENT_NO_PHOTOS,
            (SyncStatus.UPLOAD_FAILED, 2): HOOK_EVENT_PARTIAL,
            (SyncStatus.UPLOAD_FAILED, 0): HOOK_EVENT_FAILURE,
            (SyncStatus.ERROR, 0): HOOK_EVENT_FAILURE,
        }[(status, uploaded)]
        assert event == expected


class TestPayloadHelpers:
    """载荷辅助函数测试"""

    def test_stringify(self):
        """None、布尔与其他值转换为环境变量字符串"""
        assert _stringify(None) == ""
        assert _stringify(True) == "true"
        assert _stringify(False) == "false"
        assert _stringify(42) == "42"

    def test_truncate_output(self):
        """超长文本截断到日志上限"""
        assert _truncate_output("  short  ") == "short"
        long_text = "x" * (MAX_HOOK_LOG_CHARS + 5)
        assert _truncate_output(long_text) == "x" * MAX_HOOK_LOG_CHARS + "..."

    def test_build_environment(self, monkeypatch):
        """环境变量包含预定义字段并继承当前环境"""
        monkeypatch.setenv("EXISTING_ENV", "kept")
        payload = {
            "event": "partial",
            "status": "upload_failed",
            "exit_code": 1,
            "dry_run": False,
            "benign": False,
            "uploaded": 2,
            "failed": 1,
            "mount_point": None,
            "host_id": "host-1",
            "version": "0.7.0",
        }

        env = _build_environment(payload)

        assert env["EXISTING_ENV"] == "kept"
        assert env["NASPHOTOSYNC_EVENT"] == "partial"
        assert env["NASPHOTOSYNC_STATUS"] == "upload_failed"
        assert env["NASPHOTOSYNC_EXIT_CODE"] == "1"
        assert env["NASPHOTOSYNC_DRY_RUN"] == "false"
        assert env["NASPHOTOSYNC_BENIGN"] == "false"
        assert env["NASPHOTOSYNC_UPLOADED"] == "2"
        assert env["NASPHOTOSYNC_FAILED"] == "1"
        assert env["NASPHOTOSYNC_MOUNT_POINT"] == ""
        assert env["NASPHOTOSYNC_HOST_ID"] == "host-1"
        assert env["NASPHOTOSYNC_VERSION"] == "0.7.0"


class TestHookDispatcher:
    """HookDispatcher 调度与失败处理测试"""

    def test_emits_structured_stdin_and_environment(self, tmp_path, monkeypatch):
        """匹配事件时传入 JSON stdin 与环境变量，并保留命令参数"""
        captured: list[dict[str, object]] = []

        def fake_run(command, **kwargs):
            captured.append({"command": list(command), **kwargs})
            return CommandOutcome(returncode=0)

        monkeypatch.setattr(hooks_module, "run_hook_command", fake_run)
        dispatcher = HookDispatcher(
            [hook_settings(("success",), command=("hook", "--flag"))],
            host_id="host-abc",
            version="9.9.9",
        )
        result = SyncResult(
            status=SyncStatus.SUCCESS,
            uploaded=2,
            verified=1,
            size_only=1,
            verification_mode="size",
            mount_point=tmp_path,
            device="sda1",
            detail="fine",
        )

        dispatcher.emit_sync_result(result)

        assert len(captured) == 1
        call = captured[0]
        assert call["command"] == ["hook", "--flag"]
        assert call["timeout_sec"] == 10.0
        payload = json.loads(call["stdin_text"])
        assert payload["event"] == "success"
        assert payload["status"] == "success"
        assert payload["exit_code"] == 0
        assert payload["dry_run"] is False
        assert payload["benign"] is False
        assert payload["uploaded"] == 2
        assert payload["failed"] == 0
        assert payload["verified"] == 1
        assert payload["size_only"] == 1
        assert payload["verification_mode"] == "size"
        assert payload["mount_point"] == str(tmp_path)
        assert payload["device"] == "sda1"
        assert payload["detail"] == "fine"
        assert payload["host_id"] == "host-abc"
        assert payload["version"] == "9.9.9"
        assert payload["time"].endswith("Z")
        env = call["env"]
        assert env["NASPHOTOSYNC_EVENT"] == "success"
        assert env["NASPHOTOSYNC_MOUNT_POINT"] == str(tmp_path)

    def test_stdin_json_is_ascii_safe_for_non_ascii_payload(self, monkeypatch):
        """含中文挂载点与细节的 stdin JSON 保持 ASCII 安全"""
        captured: list[str] = []

        def fake_run(command, **kwargs):
            captured.append(kwargs["stdin_text"])
            return CommandOutcome(returncode=0)

        monkeypatch.setattr(hooks_module, "run_hook_command", fake_run)
        dispatcher = HookDispatcher(
            [hook_settings(("failure",))],
            host_id="host-cn",
            version="1.0.0",
        )
        mount_point = Path("C:/Users/张三/SD 卡")
        dispatcher.emit_sync_result(
            SyncResult(
                status=SyncStatus.UPLOAD_FAILED,
                failed=1,
                mount_point=mount_point,
                detail="复制失败",
            )
        )

        stdin_text = captured[0]
        assert stdin_text.isascii()
        assert stdin_text.encode("ascii")
        assert "\\u5f20" in stdin_text
        payload = json.loads(stdin_text)
        assert payload["mount_point"] == str(mount_point)
        assert payload["detail"] == "复制失败"

    def test_null_mount_point_in_payload(self, monkeypatch):
        """无挂载点时 JSON 与 env 都使用空值"""
        payloads: list[dict[str, object]] = []

        def fake_run(command, **kwargs):
            payloads.append(json.loads(kwargs["stdin_text"]))
            return CommandOutcome(returncode=0)

        monkeypatch.setattr(hooks_module, "run_hook_command", fake_run)
        dispatcher = HookDispatcher(
            [hook_settings(("no_photos",))],
            host_id="host-1",
        )
        dispatcher.emit_sync_result(SyncResult(status=SyncStatus.NO_PHOTOS, uploaded=0))

        assert payloads[0]["mount_point"] is None
        assert payloads[0]["event"] == "no_photos"

    def test_benign_result_skips_dispatch(self, monkeypatch):
        """良性跳过不调用命令"""
        run_mock = MagicMock()
        monkeypatch.setattr(hooks_module, "run_hook_command", run_mock)
        dispatcher = HookDispatcher([hook_settings(("failure",))], host_id="h")
        dispatcher.emit_sync_result(
            SyncResult(status=SyncStatus.NOT_CAMERA_CARD, benign=True)
        )
        run_mock.assert_not_called()

    def test_unmatched_event_skips_dispatch(self, monkeypatch):
        """没有订阅该事件的命令时不执行"""
        run_mock = MagicMock()
        monkeypatch.setattr(hooks_module, "run_hook_command", run_mock)
        dispatcher = HookDispatcher([hook_settings(("failure",))], host_id="h")
        dispatcher.emit_sync_result(SyncResult(status=SyncStatus.SUCCESS, uploaded=1))
        run_mock.assert_not_called()

    def test_commands_run_in_config_order(self, monkeypatch):
        """多条匹配命令按配置顺序串行执行"""
        calls: list[str] = []

        def fake_run(command, **kwargs):
            calls.append(command[0])
            return CommandOutcome(returncode=0)

        monkeypatch.setattr(hooks_module, "run_hook_command", fake_run)
        dispatcher = HookDispatcher(
            [
                hook_settings(("failure",), command=("skip",)),
                hook_settings(("success",), command=("first",)),
                hook_settings(("success",), command=("second",)),
            ],
            host_id="h",
        )
        dispatcher.emit_sync_result(SyncResult(status=SyncStatus.SUCCESS, uploaded=1))
        assert calls == ["first", "second"]

    def test_emit_watch_failure_payload(self, monkeypatch):
        """watch 控制流失败使用 failure 事件与合成 status"""
        captured: list[dict[str, object]] = []

        def fake_run(command, **kwargs):
            captured.append({"command": list(command), **kwargs})
            return CommandOutcome(returncode=0)

        monkeypatch.setattr(hooks_module, "run_hook_command", fake_run)
        dispatcher = HookDispatcher(
            [hook_settings(("failure",))],
            host_id="host-watch",
            version="1.2.3",
        )

        dispatcher.emit_watch_failure(
            status=HOOK_WATCH_STATUS_TIMEOUT,
            exit_code=3,
            detail="timed out",
        )

        payload = json.loads(captured[0]["stdin_text"])
        assert payload["event"] == "failure"
        assert payload["status"] == "watch_timeout"
        assert payload["exit_code"] == 3
        assert payload["detail"] == "timed out"
        assert payload["mount_point"] is None
        assert payload["host_id"] == "host-watch"
        assert payload["version"] == "1.2.3"
        assert payload["uploaded"] == 0
        assert payload["failed"] == 0
        assert payload["dry_run"] is False
        assert payload["benign"] is False

    @pytest.mark.parametrize(
        ("method_name", "event"),
        [
            ("emit_started", HOOK_EVENT_STARTED),
            ("emit_ejected", HOOK_EVENT_EJECTED),
        ],
    )
    def test_lifecycle_events_use_unified_payload(
        self, tmp_path, monkeypatch, method_name, event
    ):
        """started/ejected 沿用同步结果字段集合，并传递 stdin 与环境变量"""
        captured: list[dict[str, object]] = []

        def fake_run(command, **kwargs):
            captured.append({"command": list(command), **kwargs})
            return CommandOutcome(returncode=0)

        monkeypatch.setattr(hooks_module, "run_hook_command", fake_run)
        dispatcher = HookDispatcher(
            [hook_settings((event,), command=("hook",))],
            host_id="host-life",
            version="2.3.4",
        )

        emit = getattr(dispatcher, method_name)
        emit(mount_point=tmp_path, device="sda1")

        assert len(captured) == 1
        call = captured[0]
        stdin_text = call["stdin_text"]
        assert isinstance(stdin_text, str)
        assert stdin_text.endswith("\n")
        payload = json.loads(stdin_text)
        assert set(payload) == {
            "event",
            "status",
            "exit_code",
            "dry_run",
            "benign",
            "uploaded",
            "failed",
            "verified",
            "size_only",
            "verification_mode",
            "mount_point",
            "device",
            "detail",
            "host_id",
            "version",
            "time",
        }
        assert payload["event"] == event
        assert payload["status"] == event
        assert payload["exit_code"] == 0
        assert payload["dry_run"] is False
        assert payload["benign"] is False
        assert payload["uploaded"] == 0
        assert payload["failed"] == 0
        assert payload["verified"] == 0
        assert payload["size_only"] == 0
        assert payload["verification_mode"] == "off"
        assert payload["mount_point"] == str(tmp_path)
        assert payload["device"] == "sda1"
        assert payload["detail"] == ""
        assert payload["host_id"] == "host-life"
        assert payload["version"] == "2.3.4"
        assert payload["time"].endswith("Z")
        env = call["env"]
        assert env["NASPHOTOSYNC_EVENT"] == event
        assert env["NASPHOTOSYNC_STATUS"] == event
        assert env["NASPHOTOSYNC_EXIT_CODE"] == "0"
        assert env["NASPHOTOSYNC_DRY_RUN"] == "false"
        assert env["NASPHOTOSYNC_BENIGN"] == "false"
        assert env["NASPHOTOSYNC_UPLOADED"] == "0"
        assert env["NASPHOTOSYNC_FAILED"] == "0"
        assert env["NASPHOTOSYNC_MOUNT_POINT"] == str(tmp_path)
        assert env["NASPHOTOSYNC_HOST_ID"] == "host-life"
        assert env["NASPHOTOSYNC_VERSION"] == "2.3.4"

    def test_lifecycle_device_may_be_null(self, tmp_path, monkeypatch):
        """请求未提供设备名时生命周期载荷 device 为 null"""
        payloads: list[dict[str, object]] = []

        def fake_run(command, **kwargs):
            payloads.append(json.loads(kwargs["stdin_text"]))
            return CommandOutcome(returncode=0)

        monkeypatch.setattr(hooks_module, "run_hook_command", fake_run)
        dispatcher = HookDispatcher(
            [hook_settings((HOOK_EVENT_STARTED,))],
            host_id="h",
        )
        dispatcher.emit_started(mount_point=tmp_path, device=None)

        assert payloads[0]["device"] is None
        assert payloads[0]["mount_point"] == str(tmp_path)

    def test_lifecycle_only_dispatches_matching_subscribers(
        self, tmp_path, monkeypatch
    ):
        """生命周期事件不会误触发结果事件订阅者"""
        run_mock = MagicMock()
        monkeypatch.setattr(hooks_module, "run_hook_command", run_mock)
        dispatcher = HookDispatcher(
            [hook_settings((HOOK_EVENT_SUCCESS,))],
            host_id="h",
        )
        dispatcher.emit_started(mount_point=tmp_path, device="sda1")
        dispatcher.emit_ejected(mount_point=tmp_path, device="sda1")
        run_mock.assert_not_called()

    def test_success_logs_debug(self, monkeypatch, caplog):
        """成功执行记录 debug 日志"""
        monkeypatch.setattr(
            hooks_module,
            "run_hook_command",
            lambda *a, **k: CommandOutcome(returncode=0),
        )
        dispatcher = HookDispatcher([hook_settings()], host_id="h")
        with caplog.at_level(logging.DEBUG):
            dispatcher.emit_sync_result(
                SyncResult(status=SyncStatus.SUCCESS, uploaded=1)
            )
        assert "succeeded for event success" in caplog.text

    def test_nonzero_and_stderr_logged(self, monkeypatch, caplog):
        """非零退出记录 warning，stderr 在 debug 截断记录"""
        monkeypatch.setattr(
            hooks_module,
            "run_hook_command",
            lambda *a, **k: CommandOutcome(
                returncode=5,
                stderr="  " + "e" * (MAX_HOOK_LOG_CHARS + 1) + "  ",
            ),
        )
        dispatcher = HookDispatcher(
            [hook_settings(command=("/usr/bin/demo-hook",))], host_id="h"
        )
        with caplog.at_level(logging.DEBUG):
            dispatcher.emit_sync_result(
                SyncResult(status=SyncStatus.SUCCESS, uploaded=1)
            )

        assert "exited with code 5 for event success" in caplog.text
        assert "Hook #1 stderr: eeeee" in caplog.text
        assert "..." in caplog.text
        assert "/usr/bin/demo-hook" not in caplog.text

    def test_timeout_logged(self, monkeypatch, caplog):
        """超时记录 warning 且不抛出"""
        monkeypatch.setattr(
            hooks_module,
            "run_hook_command",
            lambda *a, **k: CommandOutcome(returncode=None, timed_out=True),
        )
        dispatcher = HookDispatcher([hook_settings()], host_id="h")
        dispatcher.emit_sync_result(SyncResult(status=SyncStatus.SUCCESS, uploaded=1))
        assert "timed out after 10.0 seconds" in caplog.text

    def test_start_error_logged(self, monkeypatch, caplog):
        """启动失败记录 warning 并截断错误"""
        long_error = "E" * (MAX_HOOK_LOG_CHARS + 10)
        monkeypatch.setattr(
            hooks_module,
            "run_hook_command",
            lambda *a, **k: CommandOutcome(returncode=None, error=long_error),
        )
        dispatcher = HookDispatcher([hook_settings()], host_id="h")
        dispatcher.emit_sync_result(SyncResult(status=SyncStatus.SUCCESS, uploaded=1))
        assert "failed to start for event success" in caplog.text
        assert "..." in caplog.text

    def test_unexpected_exception_logged(self, monkeypatch, caplog):
        """执行器意外异常只记录 warning 并继续后续钩子"""

        def broken(*args, **kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr(hooks_module, "run_hook_command", broken)
        dispatcher = HookDispatcher([hook_settings()], host_id="h")
        dispatcher.emit_sync_result(SyncResult(status=SyncStatus.SUCCESS, uploaded=1))
        assert "raised an unexpected error for event success" in caplog.text


class TestBuildAndHelpers:
    """构建器与模块级辅助函数测试"""

    def test_build_empty_dispatcher_does_not_load_host_id(self, tmp_path, monkeypatch):
        """未配置钩子时不解析状态目录或 host_id"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        loader = MagicMock()
        monkeypatch.setattr(hooks_module, "load_or_create_host_id", loader)

        dispatcher = build_hook_dispatcher(config)

        assert dispatcher.hooks == ()
        assert dispatcher.host_id == ""
        loader.assert_not_called()

    def test_build_with_explicit_host_id(self, tmp_path, monkeypatch):
        """传入 host_id 时直接使用，不读取状态文件"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["hooks"]["commands"] = [
            {"command": ["hook"], "events": ["failure"]}
        ]
        loader = MagicMock()
        monkeypatch.setattr(hooks_module, "load_or_create_host_id", loader)

        dispatcher = build_hook_dispatcher(config, host_id="explicit-host")

        assert dispatcher.host_id == "explicit-host"
        assert len(dispatcher.hooks) == 1
        loader.assert_not_called()

    def test_build_loads_configured_host_id(self, tmp_path, monkeypatch):
        """未传入 host_id 时从配置读取并解析"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["hooks"]["commands"] = [
            {"command": ["hook"], "events": ["failure"]}
        ]
        config._config["ledger"]["host_id"] = "configured-host"
        config._config["state"]["ledger_dir"] = str(tmp_path / "ledger")
        loader = MagicMock(return_value="resolved-host")
        monkeypatch.setattr(hooks_module, "load_or_create_host_id", loader)

        dispatcher = build_hook_dispatcher(config)

        assert dispatcher.host_id == "resolved-host"
        loader.assert_called_once_with(tmp_path / "ledger", "configured-host")

    def test_emit_helpers_use_dispatcher(self, tmp_path, monkeypatch):
        """模块级 emit 辅助函数按配置构建并触发调度器"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["hooks"]["commands"] = [
            {"command": ["hook"], "events": ["success", "failure"]}
        ]
        captured: list[dict[str, object]] = []

        def fake_run(command, **kwargs):
            captured.append(json.loads(kwargs["stdin_text"]))
            return CommandOutcome(returncode=0)

        monkeypatch.setattr(hooks_module, "run_hook_command", fake_run)

        emit_sync_result_hooks(
            config,
            SyncResult(status=SyncStatus.SUCCESS, uploaded=1),
            dry_run=False,
            host_id="h",
        )
        emit_watch_failure_hooks(
            config,
            status=HOOK_WATCH_STATUS_TIMEOUT,
            exit_code=3,
            detail="timeout",
        )

        assert [item["event"] for item in captured] == ["success", "failure"]
        assert [item["status"] for item in captured] == ["success", "watch_timeout"]

    def test_emit_ejected_hooks_requires_actual_eject_and_mount(
        self, tmp_path, monkeypatch
    ):
        """未实际卸载或无挂载点时 ejected 辅助函数不触发命令"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["hooks"]["commands"] = [
            {"command": ["hook"], "events": ["ejected"]}
        ]
        run_mock = MagicMock()
        monkeypatch.setattr(hooks_module, "run_hook_command", run_mock)

        emit_ejected_hooks(
            config,
            SyncResult(status=SyncStatus.SUCCESS, mount_point=tmp_path),
            host_id="h",
        )
        emit_ejected_hooks(
            config,
            SyncResult(status=SyncStatus.SUCCESS, ejected=True),
            host_id="h",
        )
        run_mock.assert_not_called()

        emit_ejected_hooks(
            config,
            SyncResult(
                status=SyncStatus.SUCCESS,
                mount_point=tmp_path,
                ejected=True,
            ),
            host_id="h",
        )
        run_mock.assert_called_once()
        payload = json.loads(run_mock.call_args.kwargs["stdin_text"])
        assert payload["event"] == "ejected"
        assert payload["device"] is None

    def test_emit_ejected_hooks_prefers_explicit_device(self, tmp_path, monkeypatch):
        """显式设备名优先于结果中的 device"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["hooks"]["commands"] = [
            {"command": ["hook"], "events": ["ejected"]}
        ]
        captured: list[dict[str, object]] = []

        def fake_run(command, **kwargs):
            captured.append(json.loads(kwargs["stdin_text"]))
            return CommandOutcome(returncode=0)

        monkeypatch.setattr(hooks_module, "run_hook_command", fake_run)
        result = SyncResult(
            status=SyncStatus.NO_PHOTOS,
            mount_point=tmp_path,
            device="from-result",
            ejected=True,
        )

        emit_ejected_hooks(config, result, host_id="h", device="from-request")

        assert captured[0]["device"] == "from-request"
