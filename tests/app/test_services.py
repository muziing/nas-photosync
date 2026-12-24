"""CLI 服务门面测试"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from nas_photosync.app.config import Config
from nas_photosync.app.services import (
    backend_supports_remote_shell,
    feedback_test,
    preview_card,
)


def test_backend_supports_remote_shell_variants() -> None:
    """后端缺少能力声明时兼容为支持，显式声明时按标志判断"""
    assert backend_supports_remote_shell(object()) is True

    supported = MagicMock()
    supported.capabilities.remote_shell = True
    assert backend_supports_remote_shell(supported) is True

    unsupported = MagicMock()
    unsupported.capabilities.remote_shell = False
    assert backend_supports_remote_shell(unsupported) is False


def test_preview_card_builds_request_from_arguments(tmp_path) -> None:
    """preview_card 把 CLI 参数转换为 PreviewRequest 并交给构建器"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    deps = MagicMock()
    result = MagicMock()
    with (
        patch("nas_photosync.app.services.build_preview_deps", return_value=deps),
        patch("nas_photosync.app.services.build_preview", return_value=result) as build,
    ):
        actual = preview_card(
            config,
            device_name="sda1",
            mount_point=None,
            policy="balanced",
            full_hash=True,
        )

    assert actual is result
    request = build.call_args.args[1]
    assert request.device_name == "sda1"
    assert request.policy == "balanced"
    assert request.full_hash is True


def test_feedback_test_delegates_selected_channels(tmp_path) -> None:
    """feedback_test 只装配反馈后端并透传通道选择与 check_only"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    sound = MagicMock()
    notifier = MagicMock()
    result = MagicMock()
    with (
        patch(
            "nas_photosync.app.services.build_feedback_backends",
            return_value=(sound, notifier),
        ) as build,
        patch(
            "nas_photosync.app.services.diagnose_feedback_channels",
            return_value=result,
        ) as diagnose,
    ):
        actual = feedback_test(
            config,
            test_sound=True,
            test_notifications=False,
            check_only=True,
        )

    assert actual is result
    build.assert_called_once_with(config)
    diagnose.assert_called_once_with(
        sound=sound,
        notifier=notifier,
        test_sound=True,
        test_notifications=False,
        check_only=True,
    )
