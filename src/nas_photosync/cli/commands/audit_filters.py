"""
``audit`` 参数解析与账本位置过滤

集中维护 ``--since``、``--max-size``、``audit.nice``/``ionice_class`` 等
纯输入校验，以及按扩展名、时间和大小过滤本地账本位置的逻辑；不做 I/O 或
网络访问。
"""

from __future__ import annotations

import logging
import math
import posixpath
import re
from datetime import UTC, datetime

from nas_photosync.core.media import extension_of

logger = logging.getLogger(__name__)

# 审计 --max-size 支持 4G / 512M / 1024K 等写法
_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmgt]?)i?b?\s*$", re.IGNORECASE)
_SIZE_UNITS = {
    "": 1,
    "k": 1024,
    "m": 1024**2,
    "g": 1024**3,
    "t": 1024**4,
}

# 文件大小参数上限（字节），避免浮点溢出或超出文件系统可表示范围
_MAX_SIZE_BYTES = 2**63 - 1


def _parse_size(text: str) -> int:
    """
    解析人类可读的文件大小

    Args:
        text: 例如 ``4096``、``512M``、``4G``

    Returns:
        字节数

    Raises:
        ValueError: 格式不支持、结果不是正数或超出合理范围
    """
    match = _SIZE_RE.match(text)
    if match is None:
        raise ValueError(f"invalid size: {text!r}")
    number = float(match.group(1))
    multiplier = _SIZE_UNITS[match.group(2).lower()]
    if not math.isfinite(number):
        raise ValueError(f"size is too large: {text!r}")
    scaled = number * multiplier
    if not math.isfinite(scaled) or scaled > _MAX_SIZE_BYTES:
        raise ValueError(f"size is too large: {text!r}")
    value = int(scaled)
    if value <= 0:
        raise ValueError(f"size must be positive: {text!r}")
    return value


def _parse_optional_int(
    value: object,
    *,
    name: str,
    minimum: int,
    maximum: int,
) -> int | None:
    """
    解析可选整数配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于日志
        minimum: 允许的最小值
        maximum: 允许的最大值

    Returns:
        合法整数；未配置返回 ``None``，非法类型或越界时告警并返回 ``None``
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        logger.warning(
            "%s must be an integer between %s and %s: %r; ignoring",
            name,
            minimum,
            maximum,
            value,
        )
        return None
    if not minimum <= value <= maximum:
        logger.warning(
            "%s must be between %s and %s: %s; ignoring",
            name,
            minimum,
            maximum,
            value,
        )
        return None
    return value


def _parse_since(text: str) -> float:
    """
    解析审计起始时间

    Args:
        text: ``YYYY-MM-DD`` 或 ISO8601 时间；无时区时按 UTC 解释

    Returns:
        Unix 时间戳

    Raises:
        ValueError: 无法解析
    """
    try:
        parsed = datetime.fromisoformat(text.strip())
    except ValueError as exc:
        raise ValueError(f"invalid date: {text!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _known_location_timestamp(item: dict[str, object]) -> float | None:
    """
    读取账本位置的拍摄/事件时间戳

    优先使用 ``captured_at_utc``；缺失时尝试从重命名文件名前部解析
    ``YYYYMMDD_HHMMSS``；最后回退 ``event_ts``。

    Args:
        item: ``audit_locations`` 返回的记录

    Returns:
        Unix 时间戳；无法判断时返回 ``None``
    """
    captured_at = item.get("captured_at_utc")
    if isinstance(captured_at, str) and captured_at:
        try:
            parsed = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.timestamp()
        except ValueError:
            pass

    name = item.get("name")
    if isinstance(name, str):
        match = re.match(r"^(\d{8})_(\d{6})", posixpath.basename(name))
        if match is not None:
            try:
                return (
                    datetime.strptime(
                        f"{match.group(1)}_{match.group(2)}",
                        "%Y%m%d_%H%M%S",
                    )
                    .replace(tzinfo=UTC)
                    .timestamp()
                )
            except ValueError:
                pass

    event_ts = item.get("event_ts")
    if isinstance(event_ts, str) and event_ts:
        try:
            parsed = datetime.fromisoformat(event_ts.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.timestamp()
        except ValueError:
            return None
    return None


def _filter_known_locations(
    locations: list[dict[str, object]],
    *,
    extensions: frozenset[str] | None,
    since: float | None,
    max_size: int | None,
) -> tuple[dict[str, str], int]:
    """
    按审计条件过滤账本已知位置

    Args:
        locations: ``audit_locations`` 结果
        extensions: 允许的扩展名集合；``None`` 表示不过滤
        since: 起始时间戳
        max_size: 最大文件字节数

    Returns:
        ``(name -> hash, 被过滤数量)``
    """
    known: dict[str, str] = {}
    filtered = 0
    for item in locations:
        name = str(item.get("name") or "")
        content_hash = str(item.get("hash") or "")
        if not name or not content_hash:
            filtered += 1
            continue
        if extensions is not None and extension_of(name) not in extensions:
            filtered += 1
            continue
        if since is not None:
            timestamp = _known_location_timestamp(item)
            if timestamp is None or timestamp < since:
                filtered += 1
                continue
        size = item.get("size")
        if max_size is not None and isinstance(size, int) and size > max_size:
            filtered += 1
            continue
        known[name] = content_hash
    return known, filtered
