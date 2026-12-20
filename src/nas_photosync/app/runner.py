"""
同步入口门面

负责参数校验、配置加载、日志初始化和依赖装配，然后交给
:class:`nas_photosync.sync.pipeline.SyncPipeline` 执行。
"""

from __future__ import annotations

import logging
from pathlib import Path

from nas_photosync.app.config import Config
from nas_photosync.app.hooks import emit_ejected_hooks, emit_sync_result_hooks
from nas_photosync.app.logging import setup_logging
from nas_photosync.app.runtime import build_sync_deps
from nas_photosync.core.results import SyncResult
from nas_photosync.sync.pipeline import SyncPipeline, SyncRequest

logger = logging.getLogger(__name__)


def run(
    device_name: str | None = None,
    config_path: str | None = None,
    *,
    mount_point: Path | None = None,
    config: Config | None = None,
    policy: str | None = None,
    udev_mode: bool = False,
    full_hash: bool = False,
    verify_sample: int | None = None,
    dry_run: bool = False,
) -> SyncResult:
    """
    执行一次同步

    Args:
        device_name: 设备名称（如 ``sda1``），与 ``mount_point`` 互斥
        config_path: 配置文件路径
        mount_point: 显式挂载点；传入时不再枚举候选卷
        config: 已加载的配置对象；传入时不再读取 ``config_path``，便于
            ``watch`` 等调用方保留内存内的临时覆盖（如 ``--no-eject``）
        policy: 显式识别策略（strict/balanced/manual）
        udev_mode: udev 自动触发模式；非相机卡和挂载点消失按良性跳过，
            并抑制“无新照片”的成功提示音
        full_hash: 强制对所有照片计算完整 SHA-256
        verify_sample: 本次滚动校验数量；``None`` 使用配置值
        dry_run: 只扫描和分类，不哈希、不上传、不写清单

    Returns:
        :class:`SyncResult`：结构化同步结果，``exit_code`` 可直接作为进程
        退出码

    Raises:
        ValueError: 同时指定了 ``device_name`` 与 ``mount_point``，或同时
            指定了 ``config`` 与 ``config_path``
    """
    if device_name and mount_point is not None:
        raise ValueError("device_name and mount_point cannot be used together")
    if config is not None and config_path is not None:
        raise ValueError("config and config_path cannot be used together")

    if config is None:
        config = Config(config_path)
    setup_logging(config)

    logger.info("=" * 60)
    logger.info("NAS PhotoSync starting")
    logger.info("=" * 60)

    deps = build_sync_deps(config)
    request = SyncRequest(
        device_name=device_name,
        mount_point=mount_point,
        policy=policy,
        udev_mode=udev_mode,
        full_hash=full_hash,
        verify_sample=verify_sample,
        dry_run=dry_run,
    )
    result = SyncPipeline(deps).run(request)
    deps.feedback.notify_result(result, dry_run=dry_run)
    try:
        emit_sync_result_hooks(
            config,
            result,
            dry_run=dry_run,
            host_id=deps.host_id,
        )
    except Exception as exc:  # noqa: BLE001 - 外部钩子不得影响同步结果
        logger.warning("Failed to execute external hook commands: %s", exc)
    if result.ejected:
        try:
            emit_ejected_hooks(
                config,
                result,
                device=device_name or result.device,
                host_id=deps.host_id,
            )
        except Exception as exc:  # noqa: BLE001 - 外部钩子不得影响同步结果
            logger.warning("Failed to execute external ejected hook commands: %s", exc)
    return result
