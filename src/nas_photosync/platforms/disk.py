"""
存储介质检测

负责判断路径所在设备是否为 SSD；Windows 无无依赖检测方式时保守返回
``True``，避免误报 HDD 警告。
"""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"


def is_ssd(path: Path) -> bool:
    """
    检测路径所在设备是否为 SSD

    Args:
        path: 需要检测的路径

    Returns:
        True 表示 SSD 或无法检测，False 表示 HDD
    """
    if IS_WINDOWS:
        logger.debug("SSD detection is not supported on Windows; assuming SSD")
        return True

    try:
        result = subprocess.run(
            ["findmnt", "-n", "-o", "SOURCE", str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        if result.returncode != 0:
            logger.debug("Cannot detect the storage device type; assuming SSD")
            return True

        device = result.stdout.strip()
        device_name = Path(device).name.rstrip("0123456789")
        rotational_path = Path(f"/sys/block/{device_name}/queue/rotational")
        if rotational_path.exists():
            rotational = rotational_path.read_text().strip()
            return rotational == "0"
        logger.debug("Cannot read the rotational attribute; assuming SSD")
        return True
    except FileNotFoundError:
        logger.debug("findmnt is unavailable; assuming SSD")
        return True
    except Exception as exc:  # noqa: BLE001 - 检测失败不应影响缓存
        logger.debug("SSD detection failed: %s; assuming SSD", exc)
        return True
