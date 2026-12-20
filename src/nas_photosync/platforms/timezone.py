"""
本机时区检测

为交互式配置向导提供 IANA 时区名候选，优先读取环境变量与系统时区配置；
无法可靠推断时返回 ``None``，由调用方使用默认值并提示用户。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# 常见 Windows 时区 ID 到 IANA 时区名的映射；仅覆盖常见时区
_WINDOWS_TO_IANA: dict[str, str] = {
    "China Standard Time": "Asia/Shanghai",
    "Taipei Standard Time": "Asia/Taipei",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Korea Standard Time": "Asia/Seoul",
    "Singapore Standard Time": "Asia/Singapore",
    "India Standard Time": "Asia/Kolkata",
    "UTC": "UTC",
    "GMT Standard Time": "Europe/London",
    "W. Europe Standard Time": "Europe/Berlin",
    "Russian Standard Time": "Europe/Moscow",
    "Eastern Standard Time": "America/New_York",
    "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver",
    "Pacific Standard Time": "America/Los_Angeles",
    "AUS Eastern Standard Time": "Australia/Sydney",
}


def _valid_zone(name: str) -> str | None:
    """
    校验时区名是否可被 zoneinfo 加载

    Args:
        name: 候选 IANA 时区名

    Returns:
        合法时区名；不合法时返回 ``None``
    """
    text = name.strip()
    if not text:
        return None
    try:
        ZoneInfo(text)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    return text


def _timezone_from_env() -> str | None:
    """
    从 TZ 环境变量推断时区

    Returns:
        合法 IANA 时区名或 ``None``
    """
    raw = os.environ.get("TZ", "").strip()
    if not raw:
        return None
    if raw.startswith(":"):
        raw = raw[1:].strip()
    return _valid_zone(raw)


def _timezone_from_localtime() -> str | None:
    """
    从 POSIX /etc/localtime 或 /etc/timezone 推断时区

    Returns:
        合法 IANA 时区名或 ``None``
    """
    localtime = Path("/etc/localtime")
    try:
        target = localtime.resolve()
    except OSError:
        target = None
    if target is not None:
        parts = target.as_posix().split("/")
        if "zoneinfo" in parts:
            index = parts.index("zoneinfo")
            candidate = "/".join(parts[index + 1 :])
            valid = _valid_zone(candidate)
            if valid is not None:
                return valid
    timezone_file = Path("/etc/timezone")
    try:
        text = timezone_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    if not text:
        return None
    return _valid_zone(text[0])


def _timezone_from_windows() -> str | None:
    """
    在 Windows 上通过 tzutil 读取系统时区并映射到 IANA

    Returns:
        合法 IANA 时区名或 ``None``
    """
    import subprocess

    try:
        result = subprocess.run(
            ["tzutil", "/g"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    mapped = _WINDOWS_TO_IANA.get(result.stdout.strip())
    return _valid_zone(mapped) if mapped is not None else None


def detect_local_timezone() -> str | None:
    """
    检测当前终端所在系统的 IANA 时区

    Returns:
        合法 IANA 时区名；无法检测时返回 ``None``
    """
    from_env = _timezone_from_env()
    if from_env is not None:
        return from_env
    if sys.platform == "win32":
        return _timezone_from_windows()
    return _timezone_from_localtime()
