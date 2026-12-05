"""
候选挂载点发现模块

为 ``watch`` 模式枚举当前系统上可能挂载了 SD 卡的目录：

- Linux：扫描当前用户的 ``/media/<user>``、``/run/media/<user>``、``/mnt``，
  以及配置中的 ``watch.mount_roots`` 和 ``sd_card.mount_point``；
- Windows：通过 ``ctypes`` 调用 ``GetLogicalDrives`` 与 ``GetDriveTypeW``
  枚举盘符，默认只接受可移动磁盘。

平台分支通过模块级 :data:`IS_WINDOWS` 判断，Windows 相关调用只在运行时
通过 ``ctypes`` 获取，避免在 Linux 上导入 Windows 专属模块。
"""

from __future__ import annotations

import ctypes
import getpass
import logging
import os
import sys
from pathlib import Path
from typing import Any

from snapsync.config import Config

logger = logging.getLogger(__name__)

# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"

# Windows GetDriveTypeW 返回的驱动器类型
DRIVE_REMOVABLE = 2
DRIVE_FIXED = 3


def _current_username() -> str:
    """
    获取当前用户名

    优先使用 :func:`getpass.getuser`，失败时回退到环境变量。

    Returns:
        用户名；无法确定时返回空字符串
    """
    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return os.environ.get("USER") or os.environ.get("USERNAME") or ""


def _default_linux_roots() -> list[Path]:
    """
    计算 Linux 默认挂载根目录

    Returns:
        当前用户的 ``/media/<user>``、``/run/media/<user>`` 与 ``/mnt``；
        用户名无法确定时只返回 ``/mnt``
    """
    roots: list[Path] = []
    username = _current_username()
    if username:
        roots.append(Path("/media") / username)
        roots.append(Path("/run/media") / username)
    roots.append(Path("/mnt"))
    return roots


def _is_directory(path: Path) -> bool:
    """
    判断路径是否为目录，权限不足或读取失败时返回 ``False``

    Args:
        path: 待检查路径

    Returns:
        是否为可访问目录
    """
    try:
        return path.is_dir()
    except OSError:
        return False


def _list_child_dirs(root: Path) -> list[Path]:
    """
    列出根目录下的直接子目录

    只扫描一层，不递归；根目录不存在、不是目录或权限不足时返回空列表。

    Args:
        root: 挂载根目录

    Returns:
        直接子目录列表
    """
    children: list[Path] = []
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        children.append(Path(entry.path))
                except OSError:
                    # 单个目录项读取失败时跳过，不影响其他候选卷
                    continue
    except OSError as exc:
        logger.debug("跳过无法扫描的挂载根目录 %s: %s", root, exc)
        return []
    return children


def _windows_kernel32() -> Any | None:
    """
    获取 Windows ``kernel32`` 句柄

    通过 :func:`getattr` 访问 ``ctypes.windll``，避免在非 Windows 平台
    触发属性错误，也便于测试替换 ``ctypes``。

    Returns:
        ``kernel32`` 对象；不可用时返回 ``None``
    """
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        logger.warning("当前 ctypes 不提供 windll，无法枚举 Windows 盘符")
        return None
    return windll.kernel32


def _list_windows_drives(*, include_fixed: bool) -> list[Path]:
    """
    枚举 Windows 盘符

    使用 ``GetLogicalDrives()`` 获取盘符位掩码，再用 ``GetDriveTypeW()``
    过滤类型：默认只接受可移动磁盘，``include_fixed`` 为 ``True`` 时同时
    接受固定磁盘。

    Args:
        include_fixed: 是否接受固定磁盘

    Returns:
        形如 ``Path("E:\\\\")`` 的盘符根路径列表
    """
    kernel32 = _windows_kernel32()
    if kernel32 is None:
        return []

    try:
        bitmask = int(kernel32.GetLogicalDrives())
    except (AttributeError, OSError, TypeError, ValueError) as exc:
        logger.warning("无法枚举 Windows 盘符: %s", exc)
        return []

    accepted = {DRIVE_REMOVABLE}
    if include_fixed:
        accepted.add(DRIVE_FIXED)

    drives: list[Path] = []
    for index in range(26):
        if not bitmask & (1 << index):
            continue
        root = f"{chr(ord('A') + index)}:\\"
        try:
            drive_type = int(kernel32.GetDriveTypeW(root))
        except (AttributeError, OSError, TypeError, ValueError) as exc:
            logger.debug("无法读取盘符 %s 的类型: %s", root, exc)
            continue
        if drive_type in accepted:
            drives.append(Path(root))
    return drives


def _configured_roots(config: Config) -> list[Path]:
    """
    读取配置中的额外挂载根目录

    Args:
        config: 配置对象

    Returns:
        ``watch.mount_roots`` 中已展开 ``~`` 的有效路径列表
    """
    roots: list[Path] = []
    raw_roots = config.watch.get("mount_roots", [])
    if not isinstance(raw_roots, list):
        return roots
    for raw in raw_roots:
        if not isinstance(raw, str):
            continue
        text = raw.strip()
        if text:
            roots.append(Path(text).expanduser())
    return roots


def _configured_mount_point(config: Config) -> Path | None:
    """
    读取 ``sd_card.mount_point`` 配置

    Args:
        config: 配置对象

    Returns:
        已展开 ``~`` 的路径；未配置时返回 ``None``
    """
    raw = config.sd_card.get("mount_point", "")
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    return Path(text).expanduser()


def _dedupe_sorted(paths: list[Path]) -> list[Path]:
    """
    去重并按字符串排序

    Args:
        paths: 候选路径列表

    Returns:
        去重、排序后的新列表
    """
    unique = {str(path): path for path in paths}
    return [unique[key] for key in sorted(unique)]


def list_candidate_mounts(config: Config) -> list[Path]:
    """
    返回当前平台的候选挂载点

    Linux 会扫描默认根目录、``watch.mount_roots`` 的直接子目录，并把存在
    的 ``sd_card.mount_point`` 直接作为候选。Windows 只枚举盘符。

    Args:
        config: 配置对象

    Returns:
        已排序、去重的候选挂载点列表
    """
    if IS_WINDOWS:
        include_fixed = bool(config.watch.get("include_fixed_drives", False))
        return _dedupe_sorted(_list_windows_drives(include_fixed=include_fixed))

    roots = _default_linux_roots()
    roots.extend(_configured_roots(config))

    candidates: list[Path] = []
    for root in roots:
        candidates.extend(_list_child_dirs(root))

    # sd_card.mount_point 可能是用户显式指定的卡挂载点，直接加入候选
    configured_mount = _configured_mount_point(config)
    if configured_mount is not None and _is_directory(configured_mount):
        candidates.append(configured_mount)

    return _dedupe_sorted(candidates)
