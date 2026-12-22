"""
桌面通知后端测试
"""

from __future__ import annotations

import base64
import logging
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import MagicMock, patch

import nas_photosync.platforms.notify as notify_module
from nas_photosync.core.feedback import FeedbackChannelStatus
from nas_photosync.platforms.notify import DesktopNotifier, Notification
from nas_photosync.platforms.session import DesktopSession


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
    options = {"mode": "auto", "session": make_session(tmp_path), "platform": "linux"}
    options.update(kwargs)
    return DesktopNotifier(**options)


def decode_powershell(argv: list[str]) -> str:
    """解码 -EncodedCommand 的 PowerShell 脚本"""
    index = argv.index("-EncodedCommand")
    encoded = argv[index + 1]
    return base64.b64decode(encoded).decode("utf-16-le")


def embedded_base64(script: str) -> list[str]:
    """提取脚本中 FromBase64String 的明文内容"""
    return [
        base64.b64decode(value).decode("utf-8")
        for value in re.findall(r"FromBase64String\('([^']+)'\)", script)
    ]


class TestNotifySelection:
    """通知后端选择测试"""

    def test_off_mode_does_not_run(self, tmp_path):
        """off 模式不执行命令"""
        notifier = make_notifier(tmp_path, mode="off")

        with patch("nas_photosync.platforms.notify.subprocess.run") as run:
            notifier.notify(Notification("标题", "正文"))

        run.assert_not_called()

    def test_no_session_auto_skips(self, tmp_path):
        """无会话且 auto 时跳过通知"""
        notifier = make_notifier(tmp_path, session=None)

        with patch("nas_photosync.platforms.notify.subprocess.run") as run:
            notifier.notify(Notification("标题", "正文"))

        run.assert_not_called()

    def test_no_session_always_attempts(self, tmp_path):
        """always 模式无会话也尝试发送"""
        notifier = make_notifier(tmp_path, session=None, mode="always")

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("nas_photosync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("标题", "正文"))

        run.assert_called_once()

    def test_notify_send_arguments(self, tmp_path):
        """notify-send 参数包含标题、正文与紧急度"""
        notifier = make_notifier(tmp_path)

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("nas_photosync.platforms.notify.subprocess.run") as run:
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
        assert argv[-3:] == ["--", "同步失败", "NAS 不可达"]

    def test_dash_prefixed_title_and_body_are_not_options(self, tmp_path):
        """标题/正文以 - 开头时位于 -- 之后，不会被当作 notify-send 选项"""
        notifier = make_notifier(tmp_path)
        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("nas_photosync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("-u critical", "--help"))

        argv = run.call_args.args[0]
        assert argv[-3:] == ["--", "-u critical", "--help"]

    def test_zero_timeout_omits_expire(self, tmp_path):
        """timeout 为 0 时不传 expire-time"""
        notifier = make_notifier(tmp_path, default_timeout_sec=0)

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("nas_photosync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("标题", "正文"))

        argv = run.call_args.args[0]
        assert "--expire-time" not in argv

    def test_gdbus_fallback(self, tmp_path):
        """notify-send 缺失时回退 gdbus"""
        notifier = make_notifier(tmp_path)

        def which(name):
            return "/usr/bin/gdbus" if name == "gdbus" else None

        with patch("nas_photosync.platforms.notify.shutil.which", side_effect=which):
            with patch("nas_photosync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("标题", "正文"))

        argv = run.call_args.args[0]
        assert argv[0] == "gdbus"
        assert "org.freedesktop.Notifications.Notify" in argv
        assert argv[argv.index("--") + 1] == "NAS PhotoSync"

    def test_notify_send_failure_falls_back_to_gdbus(self, tmp_path):
        """notify-send 执行失败后尝试 gdbus"""
        notifier = make_notifier(tmp_path)

        def which(name):
            return f"/usr/bin/{name}"

        def run(argv, **kwargs):
            if argv[0] == "notify-send":
                raise subprocess.CalledProcessError(1, argv)
            return MagicMock(returncode=0)

        with patch("nas_photosync.platforms.notify.shutil.which", side_effect=which):
            with patch(
                "nas_photosync.platforms.notify.subprocess.run", side_effect=run
            ) as mock_run:
                notifier.notify(Notification("标题", "正文"))

        commands = [call.args[0][0] for call in mock_run.call_args_list]
        assert commands == ["notify-send", "gdbus"]

    def test_no_command_is_silent(self, tmp_path, caplog):
        """没有通知命令时只记录警告"""
        notifier = make_notifier(tmp_path)

        with patch("nas_photosync.platforms.notify.shutil.which", return_value=None):
            with caplog.at_level(logging.WARNING):
                notifier.notify(Notification("标题", "正文"))
                notifier.notify(Notification("标题", "正文"))

        warnings = [
            record
            for record in caplog.records
            if "No desktop notification command available" in record.message
        ]
        assert len(warnings) == 1

    def test_command_timeout_is_handled(self, tmp_path):
        """通知命令超时不抛出异常"""
        notifier = make_notifier(tmp_path)

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch(
                "nas_photosync.platforms.notify.subprocess.run",
                side_effect=subprocess.TimeoutExpired("notify-send", 3),
            ):
                notifier.notify(Notification("标题", "正文"))


class TestWindowsNotify:
    """Windows 通知后端测试"""

    def test_auto_without_session_sends_toast(self, tmp_path):
        """Windows 的 auto 模式不依赖 Linux 会话总线"""
        notifier = make_notifier(tmp_path, session=None, platform="win32")

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value=r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
        ):
            with patch("nas_photosync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("同步完成", "已上传 2 张照片"))

        run.assert_called_once()
        argv = run.call_args.args[0]
        assert "powershell.exe" in argv[0]
        script = decode_powershell(argv)
        assert "CreateToastNotifier('NAS PhotoSync')" in script
        # 未注册 AUMID 的 Toast 会被 Windows 静默丢弃，发送前必须先检查
        assert "Get-StartApps" in script
        assert "$appId" in script
        assert "exit 3" in script

        xml = embedded_base64(script)[0]
        assert "同步完成" in xml
        assert "已上传 2 张照片" in xml

    def test_off_mode_does_not_run_powershell(self, tmp_path):
        """Windows 下 off 模式不执行命令"""
        notifier = make_notifier(tmp_path, session=None, platform="win32", mode="off")

        with patch("nas_photosync.platforms.notify.subprocess.run") as run:
            notifier.notify(Notification("标题", "正文"))

        run.assert_not_called()

    def test_critical_uses_long_duration(self, tmp_path):
        """critical 通知使用长持续时间"""
        notifier = make_notifier(tmp_path, session=None, platform="win32")

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="powershell",
        ):
            with patch("nas_photosync.platforms.notify.subprocess.run") as run:
                notifier.notify(
                    Notification("同步失败", "NAS 不可达", urgency="critical")
                )

        script = decode_powershell(run.call_args.args[0])
        xml = embedded_base64(script)[0]
        assert 'duration="long"' in xml

    def test_xml_text_is_escaped(self, tmp_path):
        """标题与正文中的 XML 特殊字符被转义"""
        notifier = make_notifier(tmp_path, session=None, platform="win32")

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="powershell",
        ):
            with patch("nas_photosync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("A&B<C", "第一行\n第二行"))

        script = decode_powershell(run.call_args.args[0])
        xml = embedded_base64(script)[0]
        assert "A&amp;B&lt;C" in xml
        assert "第一行&#10;第二行" in xml

    def test_xml_illegal_characters_and_surrogates_are_sanitized(self, tmp_path):
        """Toast 与气泡通知清洗控制字符和孤立代理项后可安全编码和解析"""
        title = "标题\x01\x1b\x0b\x7f\ud800"
        body = "第一行\r第二行\t\u2028结尾\x0b"
        notifier = make_notifier(tmp_path, session=None, platform="win32")

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="powershell",
        ):
            with patch("nas_photosync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification(title, body))

        script = decode_powershell(run.call_args.args[0])
        xml = embedded_base64(script)[0]
        for forbidden in ("\x01", "\x1b", "\x0b", "\x7f"):
            assert forbidden not in xml
        root = ET.fromstring(xml)
        texts = [node.text for node in root.iter("text")]
        assert texts == ["标题\ufffd", "第一行\r第二行\t\n结尾"]

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="powershell",
        ):
            with patch(
                "nas_photosync.platforms.notify.subprocess.run",
                side_effect=subprocess.CalledProcessError(1, "powershell"),
            ):
                with patch("nas_photosync.platforms.notify.subprocess.Popen") as popen:
                    notifier.notify(Notification(title, body))

        balloon_script = decode_powershell(popen.call_args.args[0])
        assert embedded_base64(balloon_script)[:2] == [
            "标题\ufffd",
            "第一行\r第二行\t\n结尾",
        ]

    def test_toast_failure_falls_back_to_balloon(self, tmp_path):
        """Toast 失败时异步回退气泡通知"""
        notifier = make_notifier(tmp_path, session=None, platform="win32")

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="powershell",
        ):
            with patch(
                "nas_photosync.platforms.notify.subprocess.run",
                side_effect=subprocess.CalledProcessError(1, "powershell"),
            ):
                with patch("nas_photosync.platforms.notify.subprocess.Popen") as popen:
                    notifier.notify(Notification("标题", "正文"))

        popen.assert_called_once()
        script = decode_powershell(popen.call_args.args[0])
        assert "System.Windows.Forms.NotifyIcon" in script
        payloads = embedded_base64(script)
        assert payloads[:2] == ["标题", "正文"]

    def test_missing_powershell_warns_once(self, tmp_path, caplog):
        """找不到 PowerShell 时只警告一次"""
        notifier = make_notifier(tmp_path, session=None, platform="win32")

        with patch("nas_photosync.platforms.notify.shutil.which", return_value=None):
            with caplog.at_level(logging.WARNING):
                notifier.notify(Notification("标题", "正文"))
                notifier.notify(Notification("标题", "正文"))

        warnings = [
            record
            for record in caplog.records
            if "PowerShell not found" in record.message
        ]
        assert len(warnings) == 1

    def test_toast_and_balloon_failure_warns(self, tmp_path, caplog):
        """Toast 与气泡都失败时记录一次警告"""
        notifier = make_notifier(tmp_path, session=None, platform="win32")

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="powershell",
        ):
            with patch(
                "nas_photosync.platforms.notify.subprocess.run",
                side_effect=subprocess.CalledProcessError(1, "powershell"),
            ):
                with patch(
                    "nas_photosync.platforms.notify.subprocess.Popen",
                    side_effect=OSError("cannot start"),
                ):
                    with caplog.at_level(logging.WARNING):
                        notifier.notify(Notification("标题", "正文"))

        assert any(
            "Windows notification failed" in record.message for record in caplog.records
        )


class TestNotificationContent:
    """通知内容处理测试"""

    def test_long_text_is_clipped(self, tmp_path):
        """过长标题与正文被截断"""
        notifier = make_notifier(tmp_path)
        notification = Notification("标" * 500, "文" * 1000)

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("nas_photosync.platforms.notify.subprocess.run") as run:
                notifier.notify(notification)

        argv = run.call_args.args[0]
        assert len(argv[-2]) <= notify_module.MAX_TITLE_LENGTH
        assert len(argv[-1]) <= notify_module.MAX_BODY_LENGTH

    def test_null_characters_are_removed(self, tmp_path):
        """正文中的空字符被移除"""
        notifier = make_notifier(tmp_path)

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("nas_photosync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("标\x00题", "正\x00文"))

        argv = run.call_args.args[0]
        assert "\x00" not in argv[-2]
        assert "\x00" not in argv[-1]

    def test_invalid_urgency_falls_back_to_normal(self, tmp_path):
        """非法紧急度回退 normal"""
        notifier = make_notifier(tmp_path)

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("nas_photosync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("标题", "正文", urgency="loud"))

        argv = run.call_args.args[0]
        assert "normal" in argv
        assert "loud" not in argv

    def test_session_environment_is_passed(self, tmp_path):
        """子进程继承会话环境变量"""
        notifier = make_notifier(tmp_path)

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            return_value="/usr/bin/notify-send",
        ):
            with patch("nas_photosync.platforms.notify.subprocess.run") as run:
                notifier.notify(Notification("标题", "正文"))

        env = run.call_args.kwargs["env"]
        assert env["XDG_RUNTIME_DIR"] == str(tmp_path)
        assert env["DBUS_SESSION_BUS_ADDRESS"] == f"unix:path={tmp_path / 'bus'}"


class TestNotifyDiagnostics:
    """结果化的通知探测与测试测试"""

    def test_command_error_detail_variants(self):
        """子进程异常转换为简短英文细节"""
        assert (
            notify_module._command_error_detail(
                subprocess.CalledProcessError(3, ["cmd"])
            )
            == "exit code 3"
        )
        assert (
            notify_module._command_error_detail(subprocess.TimeoutExpired(["cmd"], 1))
            == "timed out"
        )
        assert notify_module._command_error_detail(OSError("denied")) == "denied"
        assert notify_module._command_error_detail(RuntimeError()) == "RuntimeError"

    def test_off_probe_and_test_are_disabled(self, tmp_path):
        """off 模式探测与测试均为 disabled"""
        notifier = make_notifier(tmp_path, mode="off")
        for result in (
            notifier.probe(),
            notifier.test_notification(Notification("标题", "正文")),
        ):
            assert result.status is FeedbackChannelStatus.DISABLED
            assert result.backend is None
            assert "off" in result.detail

    def test_linux_probe_branches(self, tmp_path):
        """Linux 通知探测覆盖无会话、优先级与后端缺失"""
        no_session = make_notifier(tmp_path, session=None)
        result = no_session.probe()
        assert result.status is FeedbackChannelStatus.UNAVAILABLE
        assert result.detail == "no desktop session"

        always = make_notifier(tmp_path, session=None, mode="always")
        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            side_effect=lambda name: (
                "/usr/bin/notify-send" if name == "notify-send" else None
            ),
        ):
            ok = always.probe()
        assert ok.status is FeedbackChannelStatus.OK
        assert ok.backend == "notify-send"

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            side_effect=lambda name: "/usr/bin/gdbus" if name == "gdbus" else None,
        ):
            gdbus = make_notifier(tmp_path).probe()
        assert gdbus.status is FeedbackChannelStatus.OK
        assert gdbus.backend == "gdbus"

        with patch("nas_photosync.platforms.notify.shutil.which", return_value=None):
            none = make_notifier(tmp_path).probe()
        assert none.status is FeedbackChannelStatus.UNAVAILABLE
        assert none.detail == "no notification backend available"

        with patch(
            "nas_photosync.platforms.notify.shutil.which",
            side_effect=RuntimeError("boom"),
        ):
            failed = make_notifier(tmp_path).probe()
        assert failed.status is FeedbackChannelStatus.FAILED
        assert failed.detail == "notification probe failed: boom"

    def test_linux_test_notification_results(self, tmp_path):
        """Linux 实际测试覆盖成功、回退、全失败与无会话"""
        notification = Notification("标题", "正文")

        no_session = make_notifier(tmp_path, session=None)
        with patch("nas_photosync.platforms.notify.subprocess.run") as run:
            result = no_session.test_notification(notification)
        assert result.status is FeedbackChannelStatus.UNAVAILABLE
        assert result.detail == "no desktop session"
        run.assert_not_called()

        with (
            patch(
                "nas_photosync.platforms.notify.shutil.which",
                return_value="/usr/bin/notify-send",
            ),
            patch("nas_photosync.platforms.notify.subprocess.run") as run,
        ):
            ok = make_notifier(tmp_path).test_notification(notification)
        assert ok.status is FeedbackChannelStatus.OK
        assert ok.backend == "notify-send"
        run.assert_called_once()

        def which_both(name):
            return f"/usr/bin/{name}"

        def run_fallback(argv, **kwargs):
            if argv[0] == "notify-send":
                raise subprocess.CalledProcessError(1, argv)
            return MagicMock(returncode=0)

        with (
            patch(
                "nas_photosync.platforms.notify.shutil.which",
                side_effect=which_both,
            ),
            patch(
                "nas_photosync.platforms.notify.subprocess.run",
                side_effect=run_fallback,
            ),
        ):
            fallback = make_notifier(tmp_path).test_notification(notification)
        assert fallback.status is FeedbackChannelStatus.OK
        assert fallback.backend == "gdbus"

        with (
            patch(
                "nas_photosync.platforms.notify.shutil.which",
                side_effect=which_both,
            ),
            patch(
                "nas_photosync.platforms.notify.subprocess.run",
                side_effect=subprocess.CalledProcessError(2, "gdbus"),
            ),
        ):
            failed = make_notifier(tmp_path).test_notification(notification)
        assert failed.status is FeedbackChannelStatus.FAILED
        assert failed.backend == "gdbus"
        assert "exit code 2" in failed.detail

        with patch("nas_photosync.platforms.notify.shutil.which", return_value=None):
            missing = make_notifier(tmp_path).test_notification(notification)
        assert missing.status is FeedbackChannelStatus.UNAVAILABLE
        assert missing.backend is None
        assert missing.detail == "no notification backend available"

        broken = make_notifier(tmp_path)
        with patch.object(broken, "_prepare", side_effect=RuntimeError()):
            unexpected = broken.test_notification(notification)
        assert unexpected.status is FeedbackChannelStatus.FAILED
        assert unexpected.detail == "notification test failed: RuntimeError"

    def test_windows_probe_and_test_results(self, tmp_path):
        """Windows 探测与测试覆盖 Toast、气泡回退与失败"""
        windows = make_notifier(tmp_path, session=None, platform="win32")
        notification = Notification("标题", "正文")

        with patch("nas_photosync.platforms.notify.shutil.which", return_value=None):
            missing = windows.probe()
        assert missing.status is FeedbackChannelStatus.UNAVAILABLE
        assert missing.detail == "PowerShell not found"

        with (
            patch(
                "nas_photosync.platforms.notify.shutil.which",
                return_value="powershell",
            ),
            patch("nas_photosync.platforms.notify.subprocess.run") as run,
        ):
            probe = windows.probe()
        assert probe.status is FeedbackChannelStatus.OK
        assert probe.backend == "windows-toast"
        assert "registered AUMID" in probe.detail
        assert "balloon" in probe.detail
        run.assert_not_called()

        with (
            patch(
                "nas_photosync.platforms.notify.shutil.which",
                return_value="powershell",
            ),
            patch("nas_photosync.platforms.notify.subprocess.run") as run,
        ):
            toast = windows.test_notification(notification)
        assert toast.status is FeedbackChannelStatus.OK
        assert toast.backend == "windows-toast"
        run.assert_called_once()

        with (
            patch(
                "nas_photosync.platforms.notify.shutil.which",
                return_value="powershell",
            ),
            patch(
                "nas_photosync.platforms.notify.subprocess.run",
                side_effect=subprocess.CalledProcessError(1, "powershell"),
            ),
            patch("nas_photosync.platforms.notify.subprocess.Popen") as popen,
        ):
            balloon = windows.test_notification(notification)
        assert balloon.status is FeedbackChannelStatus.OK
        assert balloon.backend == "windows-balloon"
        popen.assert_called_once()

        with (
            patch(
                "nas_photosync.platforms.notify.shutil.which",
                return_value="powershell",
            ),
            patch(
                "nas_photosync.platforms.notify.subprocess.run",
                side_effect=subprocess.CalledProcessError(1, "powershell"),
            ),
            patch(
                "nas_photosync.platforms.notify.subprocess.Popen",
                side_effect=OSError("cannot start"),
            ),
        ):
            failed = windows.test_notification(notification)
        assert failed.status is FeedbackChannelStatus.FAILED
        assert failed.backend == "windows-balloon"
        assert "windows-toast failed: exit code 1" in failed.detail
        assert "windows-balloon failed: cannot start" in failed.detail

        with patch("nas_photosync.platforms.notify.shutil.which", return_value=None):
            no_ps = windows.test_notification(notification)
        assert no_ps.status is FeedbackChannelStatus.UNAVAILABLE
        assert no_ps.backend is None
