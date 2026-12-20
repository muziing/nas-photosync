"""
反馈诊断结果模型

定义 ``feedback-test`` 命令使用的纯数据模型、通道状态与退出码计算。
本模块只依赖标准库，不执行 I/O，也不导入其他项目内部模块。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

# JSON schema 版本
FEEDBACK_SCHEMA_VERSION = 1

# 稳定的通道名称（JSON key，不翻译）
CHANNEL_SOUND = "sound"
CHANNEL_NOTIFICATIONS = "notifications"

# 顶层状态稳定值（不翻译）
FEEDBACK_STATUS_OK = "ok"
FEEDBACK_STATUS_FAILED = "failed"
FEEDBACK_STATUS_ERROR = "error"


class FeedbackChannelStatus(Enum):
    """单个反馈通道的诊断状态"""

    OK = "ok"
    DISABLED = "disabled"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"
    NOT_TESTED = "not_tested"

    @property
    def is_failure(self) -> bool:
        """
        判断状态是否属于失败类

        Returns:
            ``unavailable`` 与 ``failed`` 返回 ``True``，其余状态返回 ``False``
        """
        return self in {FeedbackChannelStatus.UNAVAILABLE, FeedbackChannelStatus.FAILED}


@dataclass(frozen=True)
class FeedbackBackendResult:
    """单个平台后端探测或测试的结果

    Attributes:
        status: 后端可用性/执行结果状态
        backend: 实际后端标识，例如 ``desktop:pw-play``、``notify-send``；
            没有可用后端或未选择后端时为 ``None``
        detail: 英文技术细节；成功时为空字符串
    """

    status: FeedbackChannelStatus
    backend: str | None = None
    detail: str = ""


@dataclass(frozen=True)
class FeedbackChannelResult:
    """一个反馈通道（声音或通知）的诊断结果

    Attributes:
        channel: 稳定通道名 ``sound`` 或 ``notifications``
        selected: 本次命令是否选择测试该通道
        mode: 配置中的通道模式（``auto`` / ``desktop`` / ``always`` / ``off`` 等）
        status: 通道诊断状态
        backend: 实际使用的后端标识；未测试或不可用时为 ``None``
        detail: 英文技术细节；成功时为空字符串
    """

    channel: str
    selected: bool
    mode: str
    status: FeedbackChannelStatus
    backend: str | None = None
    detail: str = ""


@dataclass(frozen=True)
class FeedbackTestResult:
    """一次反馈诊断的完整结果

    Attributes:
        sound: 声音通道结果
        notifications: 桌面通知通道结果
        check_only: 是否为仅探测模式（不播放/不发送/不生成 WAV）
        error: 配置或命令级错误的英文描述；非空时顶层状态为 ``error``
    """

    sound: FeedbackChannelResult
    notifications: FeedbackChannelResult
    check_only: bool = False
    error: str = ""

    @property
    def status(self) -> str:
        """
        计算顶层状态

        Returns:
            ``error``（配置/命令错误）、``failed``（任一选中通道失败）或 ``ok``
        """
        if self.error:
            return FEEDBACK_STATUS_ERROR
        if self._has_failed_channel():
            return FEEDBACK_STATUS_FAILED
        return FEEDBACK_STATUS_OK

    @property
    def exit_code(self) -> int:
        """
        计算进程退出码

        Returns:
            ``2`` 表示错误，``1`` 表示选中通道失败，``0`` 表示成功或未测试/禁用
        """
        if self.error:
            return 2
        return 1 if self._has_failed_channel() else 0

    def _has_failed_channel(self) -> bool:
        """
        判断是否存在失败的已选通道

        Returns:
            任一选中通道处于 ``unavailable`` 或 ``failed`` 时返回 ``True``
        """
        return any(
            channel.selected and channel.status.is_failure
            for channel in (self.sound, self.notifications)
        )
