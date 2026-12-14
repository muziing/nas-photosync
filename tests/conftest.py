"""
pytest 公共配置与共享 fixture

测试目录与源码包结构保持一致；公共测试数据和辅助函数统一放在本文件，
避免在各测试模块中重复定义。
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

import nas_photosync.app.watch as watch_module
from nas_photosync.app import i18n as app_i18n
from nas_photosync.core import i18n


@pytest.fixture(autouse=True)
def silence_watch_notifications(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    禁止测试真的发送桌面通知

    ``watch`` / ``watch --loop`` 在未注入 ``notify_func`` 时会构建真实通知器，
    超时或预检失败的分支因此会调用 ``notify-send``，在开发机上弹出系统通知、
    淹没真正的提示。这里统一替换为无副作用的桩；需要断言通知内容的测试仍然
    通过 ``notify_func`` 或 ``build_notifier`` 自行注入实现。

    Args:
        monkeypatch: pytest 提供的属性替换工具
    """
    stub = MagicMock()
    monkeypatch.setattr(watch_module, "build_notifier", lambda config: stub)


@pytest.fixture(autouse=True)
def reset_i18n(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    每个测试前后重置 i18n 全局状态并固定语言

    语言是进程级全局状态，不隔离会让测试结果依赖执行顺序；固定为
    ``zh-Hans`` 则避免开发机与 CI 的 ``LANG`` 差异导致断言漂移。

    Args:
        monkeypatch: pytest 提供的环境变量与属性替换工具
    """
    i18n.reset()
    monkeypatch.setenv("NASPHOTOSYNC_LANG", "zh-Hans")
    app_i18n.activate("zh-Hans")
    yield
    i18n.reset()
