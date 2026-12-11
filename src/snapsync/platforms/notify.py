"""
桌面通知后端

通过 freedesktop 通知规范发送成功/失败信息。优先使用 ``notify-send``，
缺失时回退到 ``gdbus`` 调用 ``org.freedesktop.Notifications.Notify``。

通知失败只记录日志，不得影响同步主流程。
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass

from snapsync.platforms.session import DesktopSession, session_environment

logger = logging.getLogger(__name__)

# 单次通知命令超时
NOTIFY_TIMEOUT_SEC = 3.0

# 标题与正文的最大长度，避免桌面通知被截断或溢出
MAX_TITLE_LENGTH = 120
MAX_BODY_LENGTH = 400

# 通知图标
ICON_NORMAL = "camera-photo"
ICON_CRITICAL = "dialog-error"


@dataclass(frozen=True)
class Notification:
    """一条待发送的桌面通知"""

    title: str
    body: str
    urgency: str = "normal"
    timeout_sec: float | None = None


def _clip(value: str, limit: int) -> str:
    """截断过长文本，并去除可能干扰 D-Bus 的空字符"""
    text = value.replace("\x00", "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


class DesktopNotifier:
    """按配置发送桌面通知"""

    def __init__(
        self,
        *,
        mode: str = "auto",
        session: DesktopSession | None = None,
        default_timeout_sec: float = 6.0,
    ) -> None:
        """
        初始化桌面通知器

        Args:
            mode: ``auto`` / ``always`` / ``off``
            session: 桌面会话；``None`` 表示无桌面会话
            default_timeout_sec: 通知默认停留时间，通知自身未指定时使用
        """
        self.mode = mode
        self.session = session
        self.default_timeout_sec = default_timeout_sec
        self._warned: set[str] = set()

    def notify(self, notification: Notification) -> None:
        """
        发送一条桌面通知

        Args:
            notification: 通知内容与紧急度
        """
        if self.mode == "off":
            return
        if self.session is None and self.mode != "always":
            logger.debug("无桌面会话，跳过通知: %s", notification.title)
            return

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
        icon = ICON_CRITICAL if urgency == "critical" else ICON_NORMAL
        timeout_value = (
            self.default_timeout_sec
            if notification.timeout_sec is None
            else notification.timeout_sec
        )
        timeout_ms = max(0, int(timeout_value * 1000))

        if shutil.which("notify-send") is not None:
            argv = [
                "notify-send",
                "--app-name",
                "SnapSync",
                "--icon",
                icon,
                "--urgency",
                urgency,
            ]
            if timeout_ms > 0:
                argv.extend(["--expire-time", str(timeout_ms)])
            argv.extend([title, body])
            if self._run(argv, "notify-send"):
                return

        if shutil.which("gdbus") is not None:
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
                "SnapSync",
                "0",
                icon,
                title,
                body,
                "[]",
                "{}",
                str(timeout_ms),
            ]
            if self._run(argv, "gdbus"):
                return

        self._warn_once(
            "notify:missing",
            "没有可用的桌面通知命令，已跳过通知: %s",
            title,
        )

    def _run(self, argv: list[str], backend: str) -> bool:
        """
        执行通知命令

        Args:
            argv: 完整命令参数
            backend: 后端名称，用于日志

        Returns:
            ``True`` 表示命令成功
        """
        try:
            subprocess.run(
                argv,
                check=True,
                timeout=NOTIFY_TIMEOUT_SEC,
                capture_output=True,
                env=session_environment(self.session),
            )
            return True
        except (OSError, subprocess.SubprocessError) as exc:
            self._warn_once(
                f"notify:{backend}",
                "桌面通知发送失败（%s）: %s",
                backend,
                exc,
            )
            return False

    def _warn_once(self, key: str, message: str, *args: object) -> None:
        """同一后端失败只记录一次警告"""
        if key in self._warned:
            return
        self._warned.add(key)
        logger.warning(message, *args)
