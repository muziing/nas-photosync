"""
桌面通知后端测试
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import snapsync.platforms.notify as notify_module
from snapsync.platforms.notify import DesktopNotifier, Notification
from snapsync.platforms.session import DesktopSession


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


def make_notifier(tmp_path: Path, **kwargs) -> DesktopNotifier:
    """构造使用临时会话的通知器"""
    options = {"mode": "auto", "session": make_session(tmp_path)}
    options.update(kwargs)
    return DesktopNotifier(**options)


class TestNotifySelection:
    """通知后端选择测试"""

    def test_off_mode_does_not_run(self, tmp_path):
        """off 模式不执行命令"""
        notifier = make_notifier(tmp_path, mode="off")

        with patch("snapsync.platforms.notify.subprocess.run") as run:
            notifier.notify(Notification("标题", "正文"))

        run.assert_not_called()

    def test_no_session_auto_skips(self, tmp_path):
        """无会话且 auto 时跳过通知"""
        notifier = make_notifier(tmp_path, session=None)

        with patch("snapsync.platforms.notify.subprocess.run") as run:
            notifier.notify(Notification("标题", "正文"))

        run.assert_not_called()

    def test_no_session_always_attempts(self, tmp_path):
        """always 模式无会话也尝试发送"""
        notifier = make_notifier(tmp_path, session=None, mode="always")

        with patch(
            "snapsync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("snapsync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("标题", "正文"))

        run.assert_called_once()

    def test_notify_send_arguments(self, tmp_path):
        """notify-send 参数包含标题、正文与紧急度"""
        notifier = make_notifier(tmp_path)

        with patch(
            "snapsync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("snapsync.platforms.notify.subprocess.run") as run:
                notifier.notify(
                    Notification(
                        "同步失败",
                        "NAS 不可达",
                        urgency="critical",
                        timeout_sec=2,
                    )
                )

        argv = run.call_args.args[0]
        assert argv[0] == "notify-send"
        assert "critical" in argv
        assert "dialog-error" in argv
        assert "2000" in argv
        assert argv[-2:] == ["同步失败", "NAS 不可达"]

    def test_zero_timeout_omits_expire(self, tmp_path):
        """timeout 为 0 时不传 expire-time"""
        notifier = make_notifier(tmp_path, default_timeout_sec=0)

        with patch(
            "snapsync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("snapsync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("标题", "正文"))

        argv = run.call_args.args[0]
        assert "--expire-time" not in argv

    def test_gdbus_fallback(self, tmp_path):
        """notify-send 缺失时回退 gdbus"""
        notifier = make_notifier(tmp_path)

        def which(name):
            return "/usr/bin/gdbus" if name == "gdbus" else None

        with patch("snapsync.platforms.notify.shutil.which", side_effect=which):
            with patch("snapsync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("标题", "正文"))

        argv = run.call_args.args[0]
        assert argv[0] == "gdbus"
        assert "org.freedesktop.Notifications.Notify" in argv

    def test_notify_send_failure_falls_back_to_gdbus(self, tmp_path):
        """notify-send 执行失败后尝试 gdbus"""
        notifier = make_notifier(tmp_path)

        def which(name):
            return f"/usr/bin/{name}"

        def run(argv, **kwargs):
            if argv[0] == "notify-send":
                raise subprocess.CalledProcessError(1, argv)
            return MagicMock(returncode=0)

        with patch("snapsync.platforms.notify.shutil.which", side_effect=which):
            with patch(
                "snapsync.platforms.notify.subprocess.run", side_effect=run
            ) as mock_run:
                notifier.notify(Notification("标题", "正文"))

        commands = [call.args[0][0] for call in mock_run.call_args_list]
        assert commands == ["notify-send", "gdbus"]

    def test_no_command_is_silent(self, tmp_path, caplog):
        """没有通知命令时只记录警告"""
        notifier = make_notifier(tmp_path)

        with patch("snapsync.platforms.notify.shutil.which", return_value=None):
            with caplog.at_level(logging.WARNING):
                notifier.notify(Notification("标题", "正文"))
                notifier.notify(Notification("标题", "正文"))

        warnings = [
            record
            for record in caplog.records
            if "没有可用的桌面通知命令" in record.message
        ]
        assert len(warnings) == 1

    def test_command_timeout_is_handled(self, tmp_path):
        """通知命令超时不抛出异常"""
        notifier = make_notifier(tmp_path)

        with patch(
            "snapsync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch(
                "snapsync.platforms.notify.subprocess.run",
                side_effect=subprocess.TimeoutExpired("notify-send", 3),
            ):
                notifier.notify(Notification("标题", "正文"))


class TestNotificationContent:
    """通知内容处理测试"""

    def test_long_text_is_clipped(self, tmp_path):
        """过长标题与正文被截断"""
        notifier = make_notifier(tmp_path)
        notification = Notification("标" * 500, "文" * 1000)

        with patch(
            "snapsync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("snapsync.platforms.notify.subprocess.run") as run:
                notifier.notify(notification)

        argv = run.call_args.args[0]
        assert len(argv[-2]) <= notify_module.MAX_TITLE_LENGTH
        assert len(argv[-1]) <= notify_module.MAX_BODY_LENGTH

    def test_null_characters_are_removed(self, tmp_path):
        """正文中的空字符被移除"""
        notifier = make_notifier(tmp_path)

        with patch(
            "snapsync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("snapsync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("标\x00题", "正\x00文"))

        argv = run.call_args.args[0]
        assert "\x00" not in argv[-2]
        assert "\x00" not in argv[-1]

    def test_invalid_urgency_falls_back_to_normal(self, tmp_path):
        """非法紧急度回退 normal"""
        notifier = make_notifier(tmp_path)

        with patch(
            "snapsync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("snapsync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("标题", "正文", urgency="loud"))

        argv = run.call_args.args[0]
        assert "normal" in argv
        assert "loud" not in argv

    def test_session_environment_is_passed(self, tmp_path):
        """子进程继承会话环境变量"""
        notifier = make_notifier(tmp_path)

        with patch(
            "snapsync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("snapsync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("标题", "正文"))

        env = run.call_args.kwargs["env"]
        assert env["XDG_RUNTIME_DIR"] == str(tmp_path)
        assert env["DBUS_SESSION_BUS_ADDRESS"] == f"unix:path={tmp_path / 'bus'}"
