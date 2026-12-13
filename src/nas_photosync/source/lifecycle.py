"""
设备生命周期辅助

负责 udev 场景下的挂载点重试查找，以及同步结束后的按策略卸载。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from nas_photosync.source.detector import SDCardDetector

logger = logging.getLogger(__name__)


def _find_mount_point_with_retry(
    detector: SDCardDetector,
    device_name: str,
    *,
    timeout: float,
) -> Path | None:
    """
    查找设备挂载点，必要时重试

    udev 触发服务可能在 udisks2 完成挂载之前启动，因此 udev 模式需要
    等待一小段时间。非 udev 模式只查询一次。

    Args:
        detector: SD 卡检测器
        device_name: 设备名称，如 ``mmcblk0p1``
        timeout: 最长等待秒数；``0`` 表示只查询一次

    Returns:
        挂载点；超时仍未找到时返回 ``None``
    """
    deadline = time.monotonic() + timeout
    while True:
        found = detector.find_mount_point(device_name)
        if found is not None:
            return found
        if timeout <= 0 or time.monotonic() >= deadline:
            return None
        time.sleep(0.5)


def _maybe_eject_card(
    policy: str,
    detector: SDCardDetector,
    mount_point: Path,
) -> bool:
    """
    按策略尝试卸载 SD 卡

    卸载失败只记录日志，不影响同步结果。策略语义：

    - ``never``：不执行任何卸载；
    - ``auto``：只尝试无需 root 的 udisksctl（Windows 不支持）；
    - ``always``：按平台能力尝试，POSIX 允许回退到 ``sudo umount``。

    Args:
        policy: 卸载策略；由调用方从配置或命令行覆盖中解析
        detector: SD 卡检测器
        mount_point: 需要卸载的挂载点

    Returns:
        ``True`` 表示实际执行了卸载；``False`` 表示未卸载或卸载失败
    """
    if policy == "never":
        logger.info("Configuration disables ejecting after sync: %s", mount_point)
        return False

    logger.info("Ejecting SD card with policy %s: %s", policy, mount_point)
    if not detector.unmount_sd_card(mount_point, allow_sudo=policy == "always"):
        logger.warning("Failed to eject SD card (policy: %s): %s", policy, mount_point)
        return False
    return True
