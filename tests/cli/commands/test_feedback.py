"""
``feedback-test`` 命令与输出测试

覆盖参数解析、通道选择、退出码、固定 JSON schema、check-only 无副作用、
配置/服务错误处理、人类输出双语与控制字符转义，以及不获取锁、不触发钩子、
不访问 NAS/账本/卡片。
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from nas_photosync.app.config import Config
from nas_photosync.cli import main
from nas_photosync.cli.parser import build_parser
from nas_photosync.core.feedback import (
    CHANNEL_NOTIFICATIONS,
    CHANNEL_SOUND,
    FeedbackBackendResult,
    FeedbackChannelResult,
    FeedbackChannelStatus,
    FeedbackTestResult,
)
from nas_photosync.core.filenames import is_control_character
from nas_photosync.platforms.notify import DesktopNotifier
from nas_photosync.platforms.session import DesktopSession
from nas_photosync.platforms.sound import SoundPlayer

PAYLOAD_KEYS = {"schema_version", "status", "exit_code", "check_only", "channels"}
CHANNEL_KEYS = {"selected", "mode", "status", "backend", "detail"}


def make_config(
    tmp_path: Path,
    *,
    sound_mode: str = "auto",
    notification_mode: str = "auto",
    sound_pattern: str = "rising",
    logging_file: str = "",
) -> Config:
    """构造隔离配置，避免触碰真实状态与缓存目录"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["state"]["dir"] = str(tmp_path / "state")
    config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
    config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
    config._config["cache"]["dir"] = str(tmp_path / "cache")
    config._config["logging"]["file"] = logging_file
    config._config["feedback"]["sound"]["mode"] = sound_mode
    config._config["feedback"]["sound"]["success_pattern"] = sound_pattern
    config._config["feedback"]["notifications"]["mode"] = notification_mode
    config.save()
    return config


def make_session(tmp_path: Path) -> DesktopSession:
    """构造用于测试的桌面会话"""
    return DesktopSession(
        runtime_dir=tmp_path,
        bus_address=f"unix:path={tmp_path / 'bus'}",
        env={
            "XDG_RUNTIME_DIR": str(tmp_path),
            "DBUS_SESSION_BUS_ADDRESS": f"unix:path={tmp_path / 'bus'}",
        },
    )


def read_json(capsys: pytest.CaptureFixture[str]) -> dict:
    """读取并解析 stdout JSON"""
    return json.loads(capsys.readouterr().out)


@contextmanager
def force_linux_feedback_platform() -> Iterator[None]:
    """
    在跨平台 CLI 测试中固定反馈后端按 Linux 分支运行

    本组测试断言的是 Linux 后端选择结果（桌面音频/蜂鸣器、notify-send、
    无桌面会话时的通知 unavailable）；Windows 平台分支已由 platforms 层
    的 platform="win32" 测试覆盖。

    Yields:
        ``None``
    """

    def make_sound(**kwargs: Any) -> SoundPlayer:
        """构造固定按 Linux 分支运行的声音播放器"""
        return SoundPlayer(**kwargs, platform="linux")

    def make_notifier(**kwargs: Any) -> DesktopNotifier:
        """构造固定按 Linux 分支运行的通知器"""
        return DesktopNotifier(**kwargs, platform="linux")

    with (
        patch("nas_photosync.app.runtime.SoundPlayer", side_effect=make_sound),
        patch("nas_photosync.app.runtime.DesktopNotifier", side_effect=make_notifier),
    ):
        yield


def assert_no_raw_controls(text: str) -> None:
    """断言文本除结构换行外不含原始控制字符"""
    for char in text:
        if char == "\n":
            continue
        assert not is_control_character(char), (
            f"raw control U+{ord(char):04X} in output: {text!r}"
        )


def test_parser_accepts_feedback_test_options() -> None:
    """feedback-test 注册通道选择、check-only 与 JSON 参数"""
    parser = build_parser()
    default = parser.parse_args(["feedback-test"])
    assert default.command == "feedback-test"
    assert default.sound is False
    assert default.notification is False
    assert default.check_only is False
    assert default.json is False

    full = parser.parse_args(
        [
            "feedback-test",
            "--sound",
            "--notification",
            "--check-only",
            "--json",
        ]
    )
    assert full.sound is True
    assert full.notification is True
    assert full.check_only is True
    assert full.json is True


def test_unknown_argument_exits_with_two() -> None:
    """未知参数由 argparse 以退出码 2 拒绝"""
    with pytest.raises(SystemExit) as exc_info:
        main(["feedback-test", "--bogus"])
    assert exc_info.value.code == 2


def test_unknown_argument_json_outputs_structured_error(capsys) -> None:
    """请求 --json 的参数错误仍向 stdout 输出固定结构错误对象"""
    code = main(
        [
            "--config",
            "missing.yaml",
            "feedback-test",
            "--sound",
            "--check-only",
            "--json",
            "--bogus",
        ]
    )
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert code == 2
    assert set(payload) == PAYLOAD_KEYS
    assert payload["status"] == "error"
    assert payload["exit_code"] == 2
    assert payload["check_only"] is True
    assert payload["channels"][CHANNEL_SOUND]["selected"] is True
    assert payload["channels"][CHANNEL_SOUND]["status"] == "not_tested"
    assert payload["channels"][CHANNEL_NOTIFICATIONS]["selected"] is False
    assert (
        "invalid command-line arguments" in payload["channels"][CHANNEL_SOUND]["detail"]
    )
    assert "Traceback" not in captured.out + captured.err

    code = main(
        [
            "--lang",
            "en",
            "--config=missing.yaml",
            "feedback-test",
            "--json",
            "--bogus",
        ]
    )
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert code == 2
    assert payload["status"] == "error"
    assert payload["channels"][CHANNEL_SOUND]["selected"] is True
    assert payload["channels"][CHANNEL_NOTIFICATIONS]["selected"] is True


def test_check_only_json_no_side_effects(tmp_path, capsys, monkeypatch) -> None:
    """--check-only --json 输出固定 schema，不播放、不发送、不生成 WAV"""
    config = make_config(tmp_path)
    cache_home = tmp_path / "xdg-cache"
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_home))

    def which(name: str) -> str | None:
        """同时为声音与通知探测提供模拟命令路径"""
        if name == "pw-play":
            return "/bin/pw-play"
        if name == "notify-send":
            return "/usr/bin/notify-send"
        return None

    with (
        force_linux_feedback_platform(),
        patch(
            "nas_photosync.app.runtime.detect_desktop_session",
            return_value=make_session(tmp_path),
        ),
        patch(
            "nas_photosync.platforms.sound.shutil.which",
            side_effect=which,
        ),
        patch("nas_photosync.platforms.sound.subprocess.run") as run_mock,
        patch("nas_photosync.platforms.notify.subprocess.Popen") as popen,
    ):
        code = main(
            [
                "--config",
                str(config.config_path),
                "feedback-test",
                "--check-only",
                "--json",
            ]
        )

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert code == 0
    assert set(payload) == PAYLOAD_KEYS
    assert payload["schema_version"] == 1
    assert payload["status"] == "ok"
    assert payload["exit_code"] == 0
    assert payload["check_only"] is True
    assert set(payload["channels"]) == {CHANNEL_SOUND, CHANNEL_NOTIFICATIONS}
    for channel in payload["channels"].values():
        assert set(channel) == CHANNEL_KEYS
    sound = payload["channels"][CHANNEL_SOUND]
    notifications = payload["channels"][CHANNEL_NOTIFICATIONS]
    assert sound == {
        "selected": True,
        "mode": "auto",
        "status": "ok",
        "backend": "desktop:pw-play",
        "detail": "",
    }
    assert notifications == {
        "selected": True,
        "mode": "auto",
        "status": "ok",
        "backend": "notify-send",
        "detail": "",
    }
    run_mock.assert_not_called()
    popen.assert_not_called()
    assert not (cache_home / "nas-photosync" / "sounds").exists()
    assert not (tmp_path / "state").exists()


def test_sound_only_selects_sound_channel(tmp_path, capsys, monkeypatch) -> None:
    """--sound 只测试声音，通知通道不调用后端并标记 not_tested"""
    config = make_config(tmp_path, sound_mode="buzzer")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))
    with (
        force_linux_feedback_platform(),
        patch(
            "nas_photosync.app.runtime.detect_desktop_session",
            return_value=None,
        ),
        patch(
            "nas_photosync.platforms.sound.shutil.which",
            side_effect=lambda name: "/bin/beep" if name == "beep" else None,
        ),
        patch("nas_photosync.platforms.sound.time.sleep"),
        patch("nas_photosync.platforms.sound.subprocess.run") as run_mock,
        patch("nas_photosync.platforms.notify.subprocess.Popen") as popen,
    ):
        code = main(
            [
                "--config",
                str(config.config_path),
                "feedback-test",
                "--sound",
                "--json",
            ]
        )

    payload = read_json(capsys)
    assert code == 0
    assert payload["check_only"] is False
    assert payload["channels"][CHANNEL_SOUND]["selected"] is True
    assert payload["channels"][CHANNEL_SOUND]["status"] == "ok"
    assert payload["channels"][CHANNEL_SOUND]["backend"] == "buzzer:beep"
    assert payload["channels"][CHANNEL_NOTIFICATIONS] == {
        "selected": False,
        "mode": "auto",
        "status": "not_tested",
        "backend": None,
        "detail": "",
    }
    assert run_mock.call_args.args[0][0] == "beep"
    popen.assert_not_called()


def test_notification_only_failure_returns_one(tmp_path, capsys) -> None:
    """--notification 只测试通知；无会话时 unavailable 且退出码 1"""
    config = make_config(tmp_path)
    with (
        force_linux_feedback_platform(),
        patch(
            "nas_photosync.app.runtime.detect_desktop_session",
            return_value=None,
        ),
        patch("nas_photosync.platforms.sound.subprocess.run") as run_mock,
    ):
        code = main(
            [
                "--config",
                str(config.config_path),
                "feedback-test",
                "--notification",
                "--json",
            ]
        )

    payload = read_json(capsys)
    assert code == 1
    assert payload["status"] == "failed"
    assert payload["exit_code"] == 1
    assert payload["channels"][CHANNEL_SOUND]["selected"] is False
    assert payload["channels"][CHANNEL_SOUND]["status"] == "not_tested"
    assert payload["channels"][CHANNEL_NOTIFICATIONS]["selected"] is True
    assert payload["channels"][CHANNEL_NOTIFICATIONS]["status"] == "unavailable"
    assert payload["channels"][CHANNEL_NOTIFICATIONS]["backend"] is None
    assert payload["channels"][CHANNEL_NOTIFICATIONS]["detail"] == "no desktop session"
    run_mock.assert_not_called()


def test_both_channels_selected_by_default_and_disabled_is_ok(tmp_path, capsys) -> None:
    """默认测试两个通道；都禁用时状态 ok 且退出码 0"""
    config = make_config(
        tmp_path,
        sound_mode="off",
        notification_mode="off",
    )
    code = main(
        [
            "--config",
            str(config.config_path),
            "feedback-test",
            "--json",
        ]
    )
    payload = read_json(capsys)
    assert code == 0
    assert payload["status"] == "ok"
    assert payload["channels"][CHANNEL_SOUND]["selected"] is True
    assert payload["channels"][CHANNEL_SOUND]["status"] == "disabled"
    assert payload["channels"][CHANNEL_NOTIFICATIONS]["selected"] is True
    assert payload["channels"][CHANNEL_NOTIFICATIONS]["status"] == "disabled"


def test_config_error_outputs_structured_json(tmp_path, capsys) -> None:
    """配置加载失败时 stdout 输出固定结构 JSON 并返回 2"""
    bad_config = tmp_path / "bad.yaml"
    bad_config.write_text("feedback: [\n", encoding="utf-8")
    code = main(
        [
            "--config",
            str(bad_config),
            "feedback-test",
            "--sound",
            "--check-only",
            "--json",
        ]
    )
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert code == 2
    assert set(payload) == PAYLOAD_KEYS
    assert payload["schema_version"] == 1
    assert payload["status"] == "error"
    assert payload["exit_code"] == 2
    assert payload["check_only"] is True
    assert set(payload["channels"]) == {CHANNEL_SOUND, CHANNEL_NOTIFICATIONS}
    for channel in payload["channels"].values():
        assert set(channel) == CHANNEL_KEYS
        assert channel["mode"] == "unknown"
        assert channel["status"] == "not_tested"
        assert channel["backend"] is None
        assert channel["detail"]
    assert payload["channels"][CHANNEL_SOUND]["selected"] is True
    assert payload["channels"][CHANNEL_NOTIFICATIONS]["selected"] is False
    assert "Traceback" not in captured.out + captured.err


def test_config_error_human_output(tmp_path, capsys) -> None:
    """配置加载失败时人类输出包含错误行且不输出 traceback"""
    bad_config = tmp_path / "bad.yaml"
    bad_config.write_text("feedback: [\n", encoding="utf-8")
    code = main(
        [
            "--lang",
            "zh-Hans",
            "--config",
            str(bad_config),
            "feedback-test",
            "--notification",
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "错误:" in captured.out
    assert "未知" in captured.out or "unknown" in captured.out
    assert "not_tested" in captured.out
    assert "Traceback" not in captured.out + captured.err


def test_service_exception_becomes_structured_error(tmp_path, capsys) -> None:
    """服务层未预期异常转为 error JSON，不输出 traceback"""
    config = make_config(tmp_path)
    with patch(
        "nas_photosync.cli.commands.feedback.feedback_test",
        side_effect=RuntimeError("boom"),
    ):
        code = main(
            [
                "--config",
                str(config.config_path),
                "feedback-test",
                "--json",
            ]
        )
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert code == 2
    assert payload["status"] == "error"
    assert payload["exit_code"] == 2
    assert "boom" in payload["channels"][CHANNEL_SOUND]["detail"]
    assert "Traceback" not in captured.out + captured.err


def test_human_output_bilingual_check_only_and_escaping(tmp_path, capsys) -> None:
    """人类输出支持中英文、check-only 提示与控制字符转义"""
    config = make_config(tmp_path)
    check_result = FeedbackTestResult(
        sound=FeedbackChannelResult(
            channel=CHANNEL_SOUND,
            selected=True,
            mode="auto",
            status=FeedbackChannelStatus.OK,
            backend="desktop:pw-play",
            detail="bad\x1b\r\n",
        ),
        notifications=FeedbackChannelResult(
            channel=CHANNEL_NOTIFICATIONS,
            selected=False,
            mode="off",
            status=FeedbackChannelStatus.NOT_TESTED,
        ),
        check_only=True,
    )
    with patch(
        "nas_photosync.cli.commands.feedback.feedback_test",
        return_value=check_result,
    ):
        code = main(
            [
                "--lang",
                "zh-Hans",
                "--config",
                str(config.config_path),
                "feedback-test",
                "--check-only",
            ]
        )
    chinese = capsys.readouterr().out
    assert code == 0
    assert_no_raw_controls(chinese)
    assert "反馈诊断（仅检查）" in chinese
    assert "声音" in chinese
    assert "通知: 未测试（未选择）" in chinese
    assert "desktop:pw-play" in chinese
    assert "bad\\x1b\\r\\n" in chinese
    assert "未播放声音" in chinese
    assert "不代表" in chinese

    live_result = FeedbackTestResult(
        sound=FeedbackChannelResult(
            channel=CHANNEL_SOUND,
            selected=True,
            mode="buzzer",
            status=FeedbackChannelStatus.FAILED,
            backend="buzzer:beep",
            detail="boom\x1b",
        ),
        notifications=FeedbackChannelResult(
            channel=CHANNEL_NOTIFICATIONS,
            selected=True,
            mode="auto",
            status=FeedbackChannelStatus.OK,
            backend="notify-send",
        ),
        check_only=False,
    )
    with patch(
        "nas_photosync.cli.commands.feedback.feedback_test",
        return_value=live_result,
    ):
        code = main(
            [
                "--lang",
                "en",
                "--config",
                str(config.config_path),
                "feedback-test",
            ]
        )
    english = capsys.readouterr().out
    assert code == 1
    assert_no_raw_controls(english)
    assert "Feedback test (live test)" in english
    assert "Sound: mode=buzzer, status=failed" in english
    assert "boom\\x1b" in english
    assert "does not guarantee you actually heard or saw it." in english


def test_does_not_take_lock_trigger_hooks_or_touch_state(tmp_path, capsys) -> None:
    """命令不获取操作锁、不触发 hooks、不创建状态/账本文件"""
    config = make_config(tmp_path)
    sound = MagicMock()
    sound.mode = "auto"
    sound.probe.return_value = FeedbackBackendResult(
        FeedbackChannelStatus.OK,
        "buzzer:beep",
    )
    notifier = MagicMock()
    notifier.mode = "auto"
    notifier.probe.return_value = FeedbackBackendResult(
        FeedbackChannelStatus.OK,
        "gdbus",
    )
    with (
        patch(
            "nas_photosync.app.services.build_feedback_backends",
            return_value=(sound, notifier),
        ) as build_mock,
        patch("nas_photosync.cli.decorators.operation_lock") as lock_mock,
        patch("nas_photosync.app.hooks.emit_sync_result_hooks") as hooks_mock,
        patch("nas_photosync.app.runner.run") as run_mock,
    ):
        code = main(
            [
                "--config",
                str(config.config_path),
                "feedback-test",
                "--check-only",
                "--json",
            ]
        )
    payload = read_json(capsys)
    assert code == 0
    assert payload["status"] == "ok"
    build_mock.assert_called_once()
    sound.probe.assert_called_once()
    notifier.probe.assert_called_once()
    sound.test_pattern.assert_not_called()
    notifier.test_notification.assert_not_called()
    lock_mock.assert_not_called()
    hooks_mock.assert_not_called()
    run_mock.assert_not_called()
    assert not (tmp_path / "state").exists()
