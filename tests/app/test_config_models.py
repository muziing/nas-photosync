"""已校验配置模型测试"""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from nas_photosync.app.config_models import (
    HookCommandSettings,
    NotificationSettings,
    SoundSettings,
    WatchSettings,
)


def test_watch_settings_exposes_expected_values() -> None:
    """watch 配置模型保存全部时间参数"""
    settings = WatchSettings(
        poll_interval_sec=1.0,
        settle_sec=2.0,
        timeout_sec=0.0,
        loop_interval_sec=10.0,
        removed_settle_sec=5.0,
    )
    assert settings.poll_interval_sec == 1.0
    assert settings.removed_settle_sec == 5.0


def test_feedback_and_hook_models_are_immutable() -> None:
    """设置模型均为冻结数据类，避免运行时被意外改写"""
    sound = SoundSettings(
        mode="auto",
        volume=0.8,
        success_pattern="rising",
        failure_pattern="falling",
    )
    notifications = NotificationSettings(
        mode="auto",
        timeout_sec=6,
        notify_no_photos=True,
        notify_started=True,
        notify_ejected=True,
        show_mount_point=True,
    )
    hook = HookCommandSettings(
        command=("hook", "--flag"),
        events=("started", "success"),
        timeout_sec=5.0,
    )
    with pytest.raises(FrozenInstanceError):
        sound.mode = "off"  # type: ignore[misc]
    assert notifications.notify_started is True
    assert hook.command == ("hook", "--flag")
