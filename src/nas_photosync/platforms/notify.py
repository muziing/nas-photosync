"""
桌面通知后端

Linux 通过 freedesktop 通知规范发送消息：优先 ``notify-send``，缺失时回退
``gdbus``。Windows 使用 PowerShell 的 WinRT Toast；Toast 不可用时回退到
``NotifyIcon`` 气泡通知。

通知失败只记录日志，不得影响同步主流程。
"""

from __future__ import annotations

import base64
import logging
import shutil
import subprocess
import sys
from dataclasses import dataclass
from xml.sax.saxutils import escape as xml_escape

from nas_photosync.core.feedback import FeedbackBackendResult, FeedbackChannelStatus
from nas_photosync.platforms.command import (
    command_error_detail as _command_error_detail,
)
from nas_photosync.platforms.session import DesktopSession, session_environment

logger = logging.getLogger(__name__)

# 单次通知命令超时
NOTIFY_TIMEOUT_SEC = 3.0

# PowerShell 启动通常较慢，给 Toast 更宽裕的超时
WINDOWS_TOAST_TIMEOUT_SEC = 5.0

# PowerShell 候选命令，Windows PowerShell 5.1 优先
WINDOWS_POWERSHELL_COMMANDS = ("powershell", "pwsh")

# Windows 气泡通知未配置 timeout 时使用的默认毫秒数
WINDOWS_DEFAULT_BALLOON_MS = 6000

# 标题与正文的最大长度，避免桌面通知被截断或溢出
MAX_TITLE_LENGTH = 120
MAX_BODY_LENGTH = 400

# 通知图标（Linux）
ICON_NORMAL = "camera-photo"
ICON_CRITICAL = "dialog-error"


@dataclass(frozen=True)
class Notification:
    """一条待发送的桌面通知"""

    title: str
    body: str
    urgency: str = "normal"
    timeout_sec: float | None = None


def _sanitize_text(value: str) -> str:
    """
    清理通知文本中的孤立代理项与不可显示控制字符

    Toast XML 1.0 不允许除制表、换行、回车外的 C0 控制字符，孤立代理项
    则无法按 UTF-8 编码；这里统一替换或移除，保留换行/制表用于多行显示。

    Args:
        value: 原始通知文本

    Returns:
        清洗后的文本（仍为合法 Unicode 字符串）
    """
    pieces: list[str] = []
    for char in value:
        code = ord(char)
        if 0xD800 <= code <= 0xDFFF:
            pieces.append("\ufffd")
        elif code in (0x09, 0x0A, 0x0D):
            pieces.append(char)
        elif code < 0x20 or 0x7F <= code <= 0x9F:
            continue
        elif char in ("\u2028", "\u2029"):
            pieces.append("\n")
        else:
            pieces.append(char)
    return "".join(pieces)


def _clip(value: str, limit: int) -> str:
    """清洗并截断过长文本，移除控制字符与可能干扰 D-Bus 的字符"""
    text = _sanitize_text(value).strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def _xml_text(value: str) -> str:
    """转义 XML 文本节点，并保留换行、回车与制表符"""
    return (
        xml_escape(value)
        .replace("\r", "&#13;")
        .replace("\n", "&#10;")
        .replace("\t", "&#9;")
    )


class DesktopNotifier:
    """按配置发送桌面通知"""

    def __init__(
        self,
        *,
        mode: str = "auto",
        session: DesktopSession | None = None,
        default_timeout_sec: float = 6.0,
        platform: str | None = None,
    ) -> None:
        """
        初始化桌面通知器

        Args:
            mode: ``auto`` / ``always`` / ``off``
            session: 桌面会话；``None`` 表示无桌面会话
            default_timeout_sec: 通知默认停留时间，通知自身未指定时使用
            platform: 平台标识，默认使用当前进程平台；便于测试
        """
        self.mode = mode
        self.session = session
        self.default_timeout_sec = default_timeout_sec
        self._platform = platform if platform is not None else sys.platform
        self._warned: set[str] = set()

    def notify(self, notification: Notification) -> None:
        """
        发送一条桌面通知

        Args:
            notification: 通知内容与紧急度
        """
        if self.mode == "off":
            return

        title, body, urgency, timeout_ms, timeout_value = self._prepare(notification)

        if self._is_windows():
            self._notify_windows(title, body, urgency, timeout_ms, timeout_value)
            return

        if self.session is None and self.mode != "always":
            logger.debug("No desktop session; skipping notification: %s", title)
            return

        self._notify_linux_result(title, body, urgency, timeout_ms)

    def probe(self) -> FeedbackBackendResult:
        """
        探测当前配置下可用的通知后端，不发送通知

        Returns:
            结构化后端探测结果，不抛出异常
        """
        if self.mode == "off":
            return FeedbackBackendResult(
                FeedbackChannelStatus.DISABLED,
                None,
                "notification mode is off",
            )
        try:
            if self._is_windows():
                if self._find_powershell() is None:
                    return FeedbackBackendResult(
                        FeedbackChannelStatus.UNAVAILABLE,
                        None,
                        "PowerShell not found",
                    )
                return FeedbackBackendResult(
                    FeedbackChannelStatus.OK,
                    "windows-toast",
                    "Toast requires a registered AUMID; may fall back to "
                    "balloon notification",
                )

            if self.session is None and self.mode != "always":
                return FeedbackBackendResult(
                    FeedbackChannelStatus.UNAVAILABLE,
                    None,
                    "no desktop session",
                )

            if shutil.which("notify-send") is not None:
                return FeedbackBackendResult(
                    FeedbackChannelStatus.OK,
                    "notify-send",
                )
            if shutil.which("gdbus") is not None:
                return FeedbackBackendResult(
                    FeedbackChannelStatus.OK,
                    "gdbus",
                )
            return FeedbackBackendResult(
                FeedbackChannelStatus.UNAVAILABLE,
                None,
                "no notification backend available",
            )
        except Exception as exc:  # noqa: BLE001 - 诊断不得抛出异常
            return FeedbackBackendResult(
                FeedbackChannelStatus.FAILED,
                None,
                f"notification probe failed: {_command_error_detail(exc)}",
            )

    def test_notification(self, notification: Notification) -> FeedbackBackendResult:
        """
        实际发送一条通知并返回结果化诊断

        Args:
            notification: 待发送的测试通知

        Returns:
            结构化后端测试结果，不抛出异常
        """
        if self.mode == "off":
            return FeedbackBackendResult(
                FeedbackChannelStatus.DISABLED,
                None,
                "notification mode is off",
            )
        try:
            title, body, urgency, timeout_ms, timeout_value = self._prepare(
                notification
            )

            if self._is_windows():
                return self._notify_windows_result(
                    title,
                    body,
                    urgency,
                    timeout_ms,
                    timeout_value,
                )

            if self.session is None and self.mode != "always":
                return FeedbackBackendResult(
                    FeedbackChannelStatus.UNAVAILABLE,
                    None,
                    "no desktop session",
                )
            return self._notify_linux_result(title, body, urgency, timeout_ms)
        except Exception as exc:  # noqa: BLE001 - 诊断不得抛出异常
            return FeedbackBackendResult(
                FeedbackChannelStatus.FAILED,
                None,
                f"notification test failed: {_command_error_detail(exc)}",
            )

    def _prepare(self, notification: Notification) -> tuple[str, str, str, int, float]:
        """
        规范化通知文本、紧急度与停留时间

        Args:
            notification: 原始通知

        Returns:
            ``(title, body, urgency, timeout_ms, timeout_value)``
        """
        title = _clip(notification.title, MAX_TITLE_LENGTH)
        body = _clip(notification.body, MAX_BODY_LENGTH)
        urgency = (
            notification.urgency
            if notification.urgency
            in {
                "low",
                "normal",
                "critical",
            }
            else "normal"
        )
        timeout_value = (
            self.default_timeout_sec
            if notification.timeout_sec is None
            else notification.timeout_sec
        )
        timeout_ms = max(0, int(timeout_value * 1000))
        return title, body, urgency, timeout_ms, timeout_value

    def _notify_linux_result(
        self,
        title: str,
        body: str,
        urgency: str,
        timeout_ms: int,
    ) -> FeedbackBackendResult:
        """
        使用 Linux 通知命令链发送通知并返回结果

        Args:
            title: 已裁剪的通知标题
            body: 已裁剪的通知正文
            urgency: 规范化紧急度
            timeout_ms: 停留毫秒数

        Returns:
            结构化后端测试结果
        """
        icon = ICON_CRITICAL if urgency == "critical" else ICON_NORMAL
        attempted: str | None = None
        last_detail = ""

        if shutil.which("notify-send") is not None:
            attempted = "notify-send"
            argv = [
                "notify-send",
                "--app-name",
                "NAS PhotoSync",
                "--icon",
                icon,
                "--urgency",
                urgency,
            ]
            if timeout_ms > 0:
                argv.extend(["--expire-time", str(timeout_ms)])
            # -- 结束选项解析，避免以 - 开头的标题/正文被 notify-send 当作选项
            argv.extend(["--", title, body])
            ok, last_detail = self._run_command(argv, "notify-send")
            if ok:
                return FeedbackBackendResult(
                    FeedbackChannelStatus.OK,
                    "notify-send",
                )

        if shutil.which("gdbus") is not None:
            attempted = "gdbus"
            argv = [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.freedesktop.Notifications",
                "--object-path",
                "/org/freedesktop/Notifications",
                "--method",
                "org.freedesktop.Notifications.Notify",
                "--",
                "NAS PhotoSync",
                "0",
                icon,
                title,
                body,
                "[]",
                "{}",
                str(timeout_ms),
            ]
            ok, last_detail = self._run_command(argv, "gdbus")
            if ok:
                return FeedbackBackendResult(
                    FeedbackChannelStatus.OK,
                    "gdbus",
                )

        self._warn_once(
            "notify:missing",
            "No desktop notification command available; skipping notification: %s",
            title,
        )
        if attempted is None:
            return FeedbackBackendResult(
                FeedbackChannelStatus.UNAVAILABLE,
                None,
                "no notification backend available",
            )
        return FeedbackBackendResult(
            FeedbackChannelStatus.FAILED,
            attempted,
            last_detail or f"{attempted} failed",
        )

    def _is_windows(self) -> bool:
        """判断是否按 Windows 通知分支运行"""
        return self._platform == "win32"

    def _notify_windows(
        self,
        title: str,
        body: str,
        urgency: str,
        timeout_ms: int,
        timeout_sec: float,
    ) -> None:
        """
        使用 PowerShell 发送 Windows 通知

        优先 WinRT Toast；失败时回退 ``NotifyIcon`` 气泡通知。

        Args:
            title: 通知标题
            body: 通知正文
            urgency: 紧急度
            timeout_ms: 停留毫秒数
            timeout_sec: 停留秒数，用于选择 Toast 持续时间
        """
        self._notify_windows_result(
            title,
            body,
            urgency,
            timeout_ms,
            timeout_sec,
        )

    def _notify_windows_result(
        self,
        title: str,
        body: str,
        urgency: str,
        timeout_ms: int,
        timeout_sec: float,
    ) -> FeedbackBackendResult:
        """
        使用 PowerShell 发送 Windows 通知并返回结果化状态

        优先 WinRT Toast；失败时回退 ``NotifyIcon`` 气泡通知。

        Args:
            title: 通知标题
            body: 通知正文
            urgency: 紧急度
            timeout_ms: 停留毫秒数
            timeout_sec: 停留秒数，用于选择 Toast 持续时间

        Returns:
            结构化后端测试结果
        """
        powershell = self._find_powershell()
        if powershell is None:
            self._warn_once(
                "notify:windows:missing",
                "PowerShell not found; cannot send Windows notification",
            )
            return FeedbackBackendResult(
                FeedbackChannelStatus.UNAVAILABLE,
                None,
                "PowerShell not found",
            )

        xml_text = self._windows_toast_xml(title, body, urgency, timeout_sec)
        toast_script = self._windows_toast_script(xml_text)
        toast_argv = self._powershell_argv(powershell, toast_script)
        toast_ok, toast_detail = self._run_command(
            toast_argv,
            "windows-toast",
            quiet=True,
            timeout=WINDOWS_TOAST_TIMEOUT_SEC,
        )
        if toast_ok:
            return FeedbackBackendResult(
                FeedbackChannelStatus.OK,
                "windows-toast",
            )

        effective_ms = timeout_ms if timeout_ms > 0 else WINDOWS_DEFAULT_BALLOON_MS
        balloon_script = self._windows_balloon_script(title, body, effective_ms)
        balloon_argv = self._powershell_argv(powershell, balloon_script)
        balloon_ok, balloon_detail = self._start_background(
            balloon_argv,
            "windows-balloon",
        )
        if balloon_ok:
            return FeedbackBackendResult(
                FeedbackChannelStatus.OK,
                "windows-balloon",
            )
        self._warn_once(
            "notify:windows:failed",
            "Windows notification failed: %s",
            title,
        )
        detail = f"{toast_detail}; {balloon_detail}".strip("; ")
        return FeedbackBackendResult(
            FeedbackChannelStatus.FAILED,
            "windows-balloon",
            detail or "windows notification failed",
        )

    def _find_powershell(self) -> str | None:
        """查找可用的 PowerShell 命令"""
        for command in WINDOWS_POWERSHELL_COMMANDS:
            found = shutil.which(command)
            if found is not None:
                return found
        return None

    @staticmethod
    def _powershell_argv(powershell: str, script: str) -> list[str]:
        """把 PowerShell 脚本编码为 ``-EncodedCommand`` 参数"""
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        return [
            powershell,
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-EncodedCommand",
            encoded,
        ]

    @staticmethod
    def _windows_toast_xml(
        title: str,
        body: str,
        urgency: str,
        timeout_sec: float,
    ) -> str:
        """构造 Windows Toast XML"""
        duration = "long" if urgency == "critical" or timeout_sec >= 10 else "short"
        return (
            f'<toast duration="{duration}"><visual>'
            '<binding template="ToastGeneric">'
            f"<text>{_xml_text(title)}</text>"
            f"<text>{_xml_text(body)}</text>"
            "</binding></visual></toast>"
        )

    @staticmethod
    def _windows_toast_script(xml_text: str) -> str:
        """构造 WinRT Toast 的 PowerShell 脚本"""
        xml_b64 = base64.b64encode(xml_text.encode("utf-8", errors="replace")).decode(
            "ascii"
        )
        return "\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                # Windows 11 对未注册 AUMID 的 Toast 会静默丢弃（Show 仍返回成功），
                # 先确认 AUMID 已出现在开始菜单应用列表，否则以非零退出触发气泡回退。
                "$appId = 'NAS PhotoSync'",
                "$registered = Get-StartApps | Where-Object { $_.AppID -eq $appId }",
                "if (-not $registered) { exit 3 }",
                (
                    "[Windows.UI.Notifications.ToastNotificationManager, "
                    "Windows.UI.Notifications, ContentType = WindowsRuntime] "
                    "| Out-Null"
                ),
                (
                    "[Windows.Data.Xml.Dom.XmlDocument, "
                    "Windows.Data.Xml.Dom.XmlDocument, "
                    "ContentType = WindowsRuntime] | Out-Null"
                ),
                (
                    "$xmlText = [System.Text.Encoding]::UTF8.GetString("
                    f"[Convert]::FromBase64String('{xml_b64}'))"
                ),
                "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument",
                "$xml.LoadXml($xmlText)",
                "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)",
                (
                    "[Windows.UI.Notifications.ToastNotificationManager]"
                    "::CreateToastNotifier('NAS PhotoSync').Show($toast)"
                ),
            ]
        )

    @staticmethod
    def _windows_balloon_script(title: str, body: str, timeout_ms: int) -> str:
        """构造 ``NotifyIcon`` 气泡通知的 PowerShell 脚本"""
        title_b64 = base64.b64encode(title.encode("utf-8", errors="replace")).decode(
            "ascii"
        )
        body_b64 = base64.b64encode(body.encode("utf-8", errors="replace")).decode(
            "ascii"
        )
        sleep_ms = max(2000, timeout_ms + 500)
        return "\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                "Add-Type -AssemblyName System.Windows.Forms",
                "Add-Type -AssemblyName System.Drawing",
                (
                    "$title = [System.Text.Encoding]::UTF8.GetString("
                    f"[Convert]::FromBase64String('{title_b64}'))"
                ),
                (
                    "$body = [System.Text.Encoding]::UTF8.GetString("
                    f"[Convert]::FromBase64String('{body_b64}'))"
                ),
                "$notify = New-Object System.Windows.Forms.NotifyIcon",
                "$notify.Icon = [System.Drawing.SystemIcons]::Information",
                "$notify.BalloonTipTitle = $title",
                "$notify.BalloonTipText = $body",
                "$notify.BalloonTipIcon = [System.Windows.Forms.ToolTipIcon]::Info",
                "$notify.Visible = $true",
                f"$notify.ShowBalloonTip({timeout_ms})",
                f"Start-Sleep -Milliseconds {sleep_ms}",
                "$notify.Dispose()",
            ]
        )

    def _start_background(self, argv: list[str], backend: str) -> tuple[bool, str]:
        """
        异步启动通知辅助进程

        Args:
            argv: 完整命令参数
            backend: 后端名称，用于日志

        Returns:
            ``(是否启动成功, 英文失败细节)``
        """
        try:
            subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                close_fds=True,
            )
            return True, ""
        except OSError as exc:
            logger.debug("Failed to start notification process (%s): %s", backend, exc)
            return False, f"{backend} failed: {_command_error_detail(exc)}"

    def _run_command(
        self,
        argv: list[str],
        backend: str,
        *,
        quiet: bool = False,
        timeout: float = NOTIFY_TIMEOUT_SEC,
    ) -> tuple[bool, str]:
        """
        执行通知命令并返回结果与失败细节

        Args:
            argv: 完整命令参数
            backend: 后端名称，用于日志
            quiet: 为 ``True`` 时失败只记录 debug
            timeout: 命令超时秒数

        Returns:
            ``(是否成功, 英文失败细节)``
        """
        try:
            subprocess.run(
                argv,
                check=True,
                timeout=timeout,
                capture_output=True,
                env=session_environment(self.session),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return True, ""
        except (OSError, subprocess.SubprocessError) as exc:
            if quiet:
                logger.debug("Windows notifications unavailable (%s): %s", backend, exc)
            else:
                self._warn_once(
                    f"notify:{backend}",
                    "Desktop notification failed (%s): %s",
                    backend,
                    exc,
                )
            return False, f"{backend} failed: {_command_error_detail(exc)}"

    def _warn_once(self, key: str, message: str, *args: object) -> None:
        """同一后端失败只记录一次警告"""
        if key in self._warned:
            return
        self._warned.add(key)
        logger.warning(message, *args)
