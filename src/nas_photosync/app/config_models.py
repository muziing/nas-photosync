"""
配置模型

存放已校验的 ``watch`` / 声音 / 通知配置，避免配置解析逻辑集中在
``config.py`` 一个模块中。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WatchSettings:
    """``watch`` 模式的已校验配置"""

    poll_interval_sec: float
    settle_sec: float
    timeout_sec: float
    loop_interval_sec: float
    removed_settle_sec: float


@dataclass(frozen=True)
class SoundSettings:
    """声音提示的已校验配置"""

    mode: str
    volume: float
    success_pattern: str
    failure_pattern: str


@dataclass(frozen=True)
class NotificationSettings:
    """桌面通知的已校验配置"""

    mode: str
    timeout_sec: float
    notify_no_photos: bool
    notify_started: bool
    notify_ejected: bool
    show_mount_point: bool


@dataclass(frozen=True)
class HookCommandSettings:
    """一条外部命令钩子的已校验配置"""

    command: tuple[str, ...]
    events: tuple[str, ...]
    timeout_sec: float
