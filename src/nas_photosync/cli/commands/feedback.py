"""
``feedback-test`` 命令

完全本地的声音与桌面通知诊断：不访问 NAS、不读写账本、不扫描卡片、不获取
操作锁，也不触发外部钩子。支持只探测（``--check-only``）与输出固定 JSON。
"""

from __future__ import annotations

import argparse
import logging
from typing import Any

from nas_photosync.app.logging import setup_logging
from nas_photosync.app.services import feedback_test
from nas_photosync.cli.context import get_config
from nas_photosync.cli.output import _print_json
from nas_photosync.core.feedback import (
    CHANNEL_NOTIFICATIONS,
    CHANNEL_SOUND,
    FEEDBACK_SCHEMA_VERSION,
    FeedbackChannelResult,
    FeedbackChannelStatus,
    FeedbackTestResult,
)
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.i18n import tr

logger = logging.getLogger(__name__)


def _feedback_test_payload(result: FeedbackTestResult) -> dict[str, Any]:
    """
    构造 ``feedback-test --json`` 的固定 schema

    Args:
        result: 反馈诊断结果

    Returns:
        包含固定字段与两个通道结构的 JSON 对象
    """
    return {
        "schema_version": FEEDBACK_SCHEMA_VERSION,
        "status": result.status,
        "exit_code": result.exit_code,
        "check_only": result.check_only,
        "channels": {
            CHANNEL_SOUND: _channel_payload(result.sound),
            CHANNEL_NOTIFICATIONS: _channel_payload(result.notifications),
        },
    }


def _channel_payload(channel: FeedbackChannelResult) -> dict[str, Any]:
    """
    构造单个通道的 JSON 对象

    Args:
        channel: 通道结果

    Returns:
        固定字段集合
    """
    return {
        "selected": channel.selected,
        "mode": channel.mode,
        "status": channel.status.value,
        "backend": channel.backend,
        "detail": channel.detail,
    }


def _print_feedback_test_human(result: FeedbackTestResult) -> None:
    """
    打印反馈诊断的人类可读输出

    Args:
        result: 反馈诊断结果
    """
    if result.error:
        print(
            tr(
                "Error: %(error)s",
                error=escape_control_characters(result.error),
            )
        )
    mode_label = tr("check only") if result.check_only else tr("live test")
    print(tr("Feedback test (%(mode)s)", mode=mode_label))
    _print_channel_line(tr("Sound"), result.sound)
    _print_channel_line(tr("Notifications"), result.notifications)
    if result.check_only:
        print(
            tr(
                "Check only: no sound was played, no notification was sent, "
                "and no WAV cache was generated."
            )
        )
        print(
            tr(
                "Probe success only means the backend looks available; "
                "it does not prove you can actually hear or see it."
            )
        )
    else:
        print(
            tr(
                "A successful result only means the test was handed to the "
                "selected backend; it does not guarantee you actually heard or saw it."
            )
        )


def _print_channel_line(label: str, channel: FeedbackChannelResult) -> None:
    """
    打印单个通道的人类可读结果行

    Args:
        label: 已本地化的通道名称
        channel: 通道结果
    """
    if not channel.selected:
        print(tr("%(channel)s: not tested (not selected)", channel=label))
        return
    print(
        tr(
            "%(channel)s: mode=%(mode)s, status=%(status)s, "
            "backend=%(backend)s, detail=%(detail)s",
            channel=label,
            mode=escape_control_characters(channel.mode),
            status=escape_control_characters(channel.status.value),
            backend=escape_control_characters(channel.backend or "-"),
            detail=escape_control_characters(channel.detail or "-"),
        )
    )


def _error_result(
    *,
    error: str,
    check_only: bool,
    test_sound: bool,
    test_notifications: bool,
) -> FeedbackTestResult:
    """
    构造配置或命令级错误时的固定结构结果

    Args:
        error: 英文错误描述
        check_only: 是否请求只探测
        test_sound: 是否选择声音通道
        test_notifications: 是否选择通知通道

    Returns:
        顶层状态为 ``error``、退出码为 2 的结果；两个通道均未测试
    """
    return FeedbackTestResult(
        sound=FeedbackChannelResult(
            channel=CHANNEL_SOUND,
            selected=test_sound,
            mode="unknown",
            status=FeedbackChannelStatus.NOT_TESTED,
            detail=error,
        ),
        notifications=FeedbackChannelResult(
            channel=CHANNEL_NOTIFICATIONS,
            selected=test_notifications,
            mode="unknown",
            status=FeedbackChannelStatus.NOT_TESTED,
            detail=error,
        ),
        check_only=check_only,
        error=error,
    )


def emit_feedback_argument_error(argv: list[str]) -> int:
    """
    为参数解析失败输出固定结构 JSON 并返回 2

    argparse 已把用法错误写到 stderr；这里只在请求 ``--json`` 时向 stdout
    输出与正常结果相同结构的错误对象，保证脚本仍可解析且 stdout 纯净。

    Args:
        argv: 原始命令行参数列表

    Returns:
        固定返回 ``2``
    """
    check_only = "--check-only" in argv
    test_sound = "--sound" in argv
    test_notifications = "--notification" in argv
    if not test_sound and not test_notifications:
        test_sound = True
        test_notifications = True
    result = _error_result(
        error="invalid command-line arguments",
        check_only=check_only,
        test_sound=test_sound,
        test_notifications=test_notifications,
    )
    _print_json(_feedback_test_payload(result))
    return 2


def cmd_feedback_test(args: argparse.Namespace) -> int:
    """
    执行反馈诊断命令

    默认同时测试声音与通知；指定 ``--sound`` 或 ``--notification`` 时只测试
    选中通道。命令不获取操作锁，所有异常转换为结构化结果。

    Args:
        args: 命令行参数

    Returns:
        退出码：0 成功/禁用/未测试，1 选中通道失败，2 配置或命令错误
    """
    as_json = bool(getattr(args, "json", False))
    check_only = bool(getattr(args, "check_only", False))
    test_sound = bool(getattr(args, "sound", False))
    test_notifications = bool(getattr(args, "notification", False))
    if not test_sound and not test_notifications:
        test_sound = True
        test_notifications = True

    try:
        config = get_config(args)
        setup_logging(config)
        result = feedback_test(
            config,
            test_sound=test_sound,
            test_notifications=test_notifications,
            check_only=check_only,
        )
    except Exception as exc:  # noqa: BLE001 - 命令层统一转为结构化错误
        logger.error("Feedback test failed: %s", exc)
        result = _error_result(
            error=str(exc) or type(exc).__name__,
            check_only=check_only,
            test_sound=test_sound,
            test_notifications=test_notifications,
        )

    if as_json:
        _print_json(_feedback_test_payload(result))
    else:
        _print_feedback_test_human(result)
    if result.exit_code == 1:
        logger.error("Feedback test failed: one or more selected channels failed")
    return result.exit_code
