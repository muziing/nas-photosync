"""跨平台适配辅助：标准流保护、平台判断与权限语义。"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path


def configure_stdio() -> None:
    """在非 UTF-8 控制台或管道下避免中文输出触发 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass


def is_windows() -> bool:
    """当前是否为 Windows 平台。"""
    return os.name == "nt" or sys.platform == "win32"


def is_linux() -> bool:
    """当前是否为 Linux 平台。"""
    return sys.platform.startswith("linux")


def is_supported_platform() -> bool:
    """当前平台是否在功能冒烟支持范围内。"""
    return is_windows() or is_linux()


def platform_label() -> str:
    """返回用于日志展示的平台名称。"""
    if is_windows():
        return "Windows"
    if is_linux():
        return "Linux"
    return sys.platform


def ensure_private_dir(path: Path, mode: int = 0o700) -> None:
    """创建目录并在 POSIX 上收紧权限。"""
    path.mkdir(parents=True, exist_ok=True)
    if not is_windows():
        os.chmod(path, mode)


def set_private_mode(path: Path, mode: int = 0o600) -> None:
    """在 POSIX 上设置私有权限，Windows 跳过 POSIX 权限位。"""
    if not is_windows():
        os.chmod(path, mode)


def private_mode_matches(path: Path, expected: int) -> bool | None:
    """检查 POSIX 权限位；Windows 返回 None 表示不适用。"""
    if is_windows():
        return None
    return stat.S_IMODE(path.stat().st_mode) == expected


def actual_mode(path: Path) -> int | None:
    """返回 POSIX 权限位；Windows 返回 None。"""
    if is_windows():
        return None
    return stat.S_IMODE(path.stat().st_mode)
