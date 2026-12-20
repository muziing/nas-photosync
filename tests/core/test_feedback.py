"""
反馈诊断结果模型测试
"""

from __future__ import annotations

from nas_photosync.core.feedback import (
    CHANNEL_NOTIFICATIONS,
    CHANNEL_SOUND,
    FeedbackChannelResult,
    FeedbackChannelStatus,
    FeedbackTestResult,
)


def _channel(
    channel: str,
    status: FeedbackChannelStatus,
    *,
    selected: bool = True,
    mode: str = "auto",
) -> FeedbackChannelResult:
    """构造指定状态与选择标记的通道结果"""
    return FeedbackChannelResult(
        channel=channel,
        selected=selected,
        mode=mode,
        status=status,
        backend="notify-send" if status is FeedbackChannelStatus.OK else None,
    )


def test_status_failure_classification() -> None:
    """只有 unavailable/failed 属于失败状态"""
    assert FeedbackChannelStatus.OK.is_failure is False
    assert FeedbackChannelStatus.DISABLED.is_failure is False
    assert FeedbackChannelStatus.NOT_TESTED.is_failure is False
    assert FeedbackChannelStatus.UNAVAILABLE.is_failure is True
    assert FeedbackChannelStatus.FAILED.is_failure is True


def test_result_status_and_exit_code_matrix() -> None:
    """顶层状态与退出码按错误/失败/成功计算"""
    ok = FeedbackTestResult(
        sound=_channel(CHANNEL_SOUND, FeedbackChannelStatus.OK),
        notifications=_channel(CHANNEL_NOTIFICATIONS, FeedbackChannelStatus.DISABLED),
    )
    assert ok.status == "ok"
    assert ok.exit_code == 0

    disabled_unselected = FeedbackTestResult(
        sound=_channel(
            CHANNEL_SOUND,
            FeedbackChannelStatus.UNAVAILABLE,
            selected=False,
        ),
        notifications=_channel(CHANNEL_NOTIFICATIONS, FeedbackChannelStatus.NOT_TESTED),
    )
    assert disabled_unselected.status == "ok"
    assert disabled_unselected.exit_code == 0

    failed = FeedbackTestResult(
        sound=_channel(CHANNEL_SOUND, FeedbackChannelStatus.OK),
        notifications=_channel(CHANNEL_NOTIFICATIONS, FeedbackChannelStatus.FAILED),
    )
    assert failed.status == "failed"
    assert failed.exit_code == 1

    error = FeedbackTestResult(
        sound=_channel(CHANNEL_SOUND, FeedbackChannelStatus.NOT_TESTED),
        notifications=_channel(CHANNEL_NOTIFICATIONS, FeedbackChannelStatus.NOT_TESTED),
        error="bad config",
    )
    assert error.status == "error"
    assert error.exit_code == 2
