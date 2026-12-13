"""
文件持久化辅助

集中封装 ``fsync`` 与原子替换，避免同步层直接判断操作系统差异。

设计目标：

- 文件内容写入后显式 ``fsync``，确保数据离开页缓存；
- 原子替换后同步目录项，确保崩溃恢复时不会看到半成品文件；
- Windows 不支持目录 ``fsync``，由本模块统一跳过，调用方无需分支。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"


def fsync_file(path: Path) -> None:
    """
    把单个文件的内容同步到磁盘

    Args:
        path: 需要同步的文件路径

    Raises:
        OSError: 文件无法打开或同步失败
    """
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def fsync_directory(path: Path) -> None:
    """
    把目录项同步到磁盘

    ``os.replace`` 只保证命名原子性，不保证目录项已经落盘；断电后可能
    恢复出“旧名字仍存在”或“新名字尚未出现”的状态。写入目录 fsync 后，
    已完成的替换在崩溃恢复中才是持久的。

    Windows 不允许以普通方式打开目录做 ``fsync``，这里直接跳过；Windows
    的文件系统日志会自行保证改名可见性。

    Args:
        path: 需要同步的目录路径

    Raises:
        OSError: POSIX 下目录无法打开或同步失败
    """
    if IS_WINDOWS:
        return

    flags = os.O_RDONLY
    # O_DIRECTORY 只在 POSIX 提供；用 getattr 兼容测试环境与特殊平台。
    flags |= getattr(os, "O_DIRECTORY", 0)
    fd = os.open(path, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_replace(source: Path, destination: Path) -> None:
    """
    原子替换目标文件并同步父目录

    Args:
        source: 已写入并同步完成的临时文件
        destination: 最终文件路径

    Raises:
        OSError: 替换或目录同步失败
    """
    os.replace(source, destination)
    fsync_directory(destination.parent)
