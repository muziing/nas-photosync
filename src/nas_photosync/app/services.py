"""
CLI 服务门面

CLI 只从这里获取操作锁、挂载点枚举、相机卡诊断和 NAS 导入能力，避免
命令模块直接依赖 ``device`` / ``ledger`` / ``platforms`` / ``sync`` 的
具体实现。
"""

from __future__ import annotations

from pathlib import Path

from nas_photosync.app.config import Config
from nas_photosync.app.runtime import (
    build_card_verify_session,
    build_feedback_backends,
    build_preview_deps,
)
from nas_photosync.core.feedback import FeedbackTestResult
from nas_photosync.core.preview import PreviewResult
from nas_photosync.core.verify import CardVerifyResult, VerifyMode
from nas_photosync.ledger.client import LedgerPushError
from nas_photosync.platforms.feedback import diagnose_feedback_channels
from nas_photosync.platforms.locking import (
    LockBusyError,
    LockPathError,
    operation_lock,
)
from nas_photosync.source.cardcheck import inspect_card
from nas_photosync.source.cardid import CardIdentity, identify_card
from nas_photosync.source.mounts import (
    VolumeInfo,
    describe_volume,
    list_candidate_mounts,
    list_candidate_volumes,
)
from nas_photosync.sync.import_nas import (
    adopt_unknown_from_nas,
    import_from_nas,
    scan_and_adopt_unknown,
)
from nas_photosync.sync.preview import PreviewRequest, build_preview
from nas_photosync.target import TargetError

__all__ = [
    "CardIdentity",
    "LedgerPushError",
    "LockBusyError",
    "LockPathError",
    "TargetError",
    "VolumeInfo",
    "adopt_unknown_from_nas",
    "backend_supports_remote_shell",
    "describe_volume",
    "feedback_test",
    "identify_card",
    "import_from_nas",
    "inspect_card",
    "list_candidate_mounts",
    "list_candidate_volumes",
    "operation_lock",
    "preview_card",
    "scan_and_adopt_unknown",
    "verify_card",
]


def backend_supports_remote_shell(backend: object) -> bool:
    """
    判断目标后端是否声明支持远端 shell

    兼容没有 ``capabilities`` 属性的旧测试替身：缺失时按支持处理，
    避免破坏既有调用方。

    Args:
        backend: 目标后端对象

    Returns:
        ``True`` 表示后台声明支持远端 shell
    """
    capabilities = getattr(backend, "capabilities", None)
    if capabilities is None:
        return True
    return bool(getattr(capabilities, "remote_shell", True))


def preview_card(
    config: Config,
    *,
    device_name: str | None,
    mount_point: Path | None,
    policy: str | None,
    full_hash: bool,
) -> PreviewResult:
    """
    执行完全离线的本地预览

    Args:
        config: 配置对象
        device_name: 显式设备名
        mount_point: 显式挂载点
        policy: 卡片识别策略
        full_hash: 是否把所有媒体都作为候选预览（不计算哈希）

    Returns:
        :class:`PreviewResult`
    """
    deps = build_preview_deps(config)
    return build_preview(
        deps,
        PreviewRequest(
            device_name=device_name,
            mount_point=mount_point,
            policy=policy,
            full_hash=full_hash,
        ),
    )


def verify_card(
    config: Config,
    *,
    mount_point: Path,
    mode: VerifyMode,
    offline: bool,
    strict_ignored: bool,
) -> CardVerifyResult:
    """
    只读核验一张相机卡

    Args:
        config: 配置对象
        mount_point: 卡片挂载点
        mode: full 或 quick
        offline: 是否只使用本地账本缓存
        strict_ignored: 是否把 ignored 文件视为未备份

    Returns:
        :class:`CardVerifyResult`
    """
    card = identify_card(mount_point)
    with build_card_verify_session(
        config,
        mode=mode,
        offline=offline,
    ) as verifier:
        return verifier.verify(
            mount_point,
            card,
            mode=mode,
            offline=offline,
            strict_ignored=strict_ignored,
        )


def feedback_test(
    config: Config,
    *,
    test_sound: bool,
    test_notifications: bool,
    check_only: bool,
) -> FeedbackTestResult:
    """
    执行完全本地的声音/桌面通知诊断

    只装配反馈后端并探测或实际测试，不访问 NAS、不读写账本、不扫描
    卡片、不获取操作锁，也不触发外部钩子。

    Args:
        config: 配置对象
        test_sound: 是否测试声音通道
        test_notifications: 是否测试桌面通知通道
        check_only: 是否只探测而不实际播放/发送

    Returns:
        :class:`FeedbackTestResult`
    """
    sound, notifier = build_feedback_backends(config)
    return diagnose_feedback_channels(
        sound=sound,
        notifier=notifier,
        test_sound=test_sound,
        test_notifications=test_notifications,
        check_only=check_only,
    )
