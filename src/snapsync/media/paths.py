"""
媒体路径辅助

提供大小写不敏感的目录查找，兼容 FAT/exFAT 相机卡。
"""

from __future__ import annotations

import os
from pathlib import Path


def find_casefold_child(parent: Path, name: str) -> Path | None:
    """
    在目录中按大小写不敏感方式查找直接子项

    Args:
        parent: 父目录
        name: 目标名称

    Returns:
        匹配路径；不存在或读取失败时返回 ``None``
    """
    target = name.casefold()
    try:
        with os.scandir(parent) as entries:
            for entry in entries:
                if entry.name.casefold() == target:
                    return Path(entry.path)
    except OSError:
        return None
    return None
