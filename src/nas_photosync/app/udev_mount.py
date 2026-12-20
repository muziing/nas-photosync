"""
udev 自动挂载/卸载命令入口

把底层 :mod:`nas_photosync.platforms.mounting` 的结果转换为 CLI 退出码和
英文日志输出；保留为内部兼容/手工诊断入口。automount drop-in 的 root 前缀
已改为调用安装到 ``/usr/libexec/nas-photosync/`` 的独立受保护 helper，不再
经由用户可写环境的 CLI；本入口不读取用户配置，也不初始化用户日志文件。
"""

from __future__ import annotations

import sys
from pathlib import Path

from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.platforms import mounting


def _report_error(prefix: str, error: Exception) -> int:
    """
    将 helper 错误输出到 stderr 并返回失败退出码

    Args:
        prefix: 命令前缀，例如 ``udev-mount``
        error: 异常对象

    Returns:
        固定退出码 1
    """
    print(
        f"{escape_control_characters(prefix)}: {escape_control_characters(str(error))}",
        file=sys.stderr,
    )
    return 1


def mount_udev_device(
    device: str,
    *,
    mount_root: Path = mounting.MOUNT_ROOT,
    device_root: Path = mounting.DEVICE_ROOT,
    sys_block_root: Path = mounting.SYS_BLOCK_ROOT,
) -> int:
    """
    执行 udev 自动挂载并返回进程退出码

    Args:
        device: 内核块设备名，例如 ``sdb1``
        mount_root: helper 挂载根目录
        device_root: 设备节点根目录
        sys_block_root: sysfs 块设备根目录

    Returns:
        成功返回 0，校验或挂载失败返回 1
    """
    try:
        message = mounting.mount_udev_device(
            device,
            mount_root=mount_root,
            device_root=device_root,
            sys_block_root=sys_block_root,
        )
    except mounting.MountHelperError as exc:
        return _report_error("udev-mount", exc)
    print(escape_control_characters(message))
    return 0


def unmount_udev_device(
    device: str,
    *,
    mount_root: Path = mounting.MOUNT_ROOT,
    device_root: Path = mounting.DEVICE_ROOT,
) -> int:
    """
    执行 udev 自动卸载并返回进程退出码

    Args:
        device: 内核块设备名
        mount_root: helper 挂载根目录
        device_root: 设备节点根目录

    Returns:
        成功或良性跳过返回 0，实际卸载失败返回 1
    """
    try:
        message = mounting.unmount_udev_device(
            device,
            mount_root=mount_root,
            device_root=device_root,
        )
    except mounting.MountHelperError as exc:
        return _report_error("udev-unmount", exc)
    print(escape_control_characters(message))
    return 0
