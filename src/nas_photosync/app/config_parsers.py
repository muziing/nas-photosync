"""
配置值解析辅助

负责把 YAML 中的原始值转换成受控类型；非法值回退默认值并记录警告。
"""

from __future__ import annotations

import copy
import logging
from typing import Any

from nas_photosync.app.i18n import AUTO, negotiate

logger = logging.getLogger(__name__)


def parse_language(value: Any) -> str:
    """
    解析 ``language`` 配置字段

    Args:
        value: 原始配置值

    Returns:
        ``auto`` 或受支持的语言标签；非法值回退 ``auto`` 并记录警告
    """
    if value is None:
        return AUTO
    if isinstance(value, str):
        text = value.strip()
        if text.lower() == AUTO:
            return AUTO
        tag = negotiate(text)
        if tag is not None:
            return tag
    logger.warning("Invalid language value: %r; falling back to auto", value)
    return AUTO


def _parse_watch_number(
    value: Any,
    name: str,
    *,
    minimum: float,
    exclusive: bool,
) -> float:
    """
    解析并校验 watch 数值配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        minimum: 允许的最小值
        exclusive: 为 ``True`` 时要求严格大于 ``minimum``

    Returns:
        校验通过的浮点数

    Raises:
        ValueError: 不是数字或超出允许范围
    """
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number, current value: {value!r}") from exc

    valid = number > minimum if exclusive else number >= minimum
    if not valid:
        comparator = ">" if exclusive else ">="
        raise ValueError(
            f"{name} must be {comparator} {minimum}, current value: {number}"
        )
    return number


def _parse_non_negative_int(
    value: Any,
    name: str,
    *,
    default: int,
) -> int:
    """
    解析非负整数配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        default: 非法值回退值

    Returns:
        非负整数；非法值回退到 ``default`` 并记录警告
    """
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        logger.warning(
            "%s is not an integer: %r; falling back to %s", name, value, default
        )
        return default
    if number < 0:
        logger.warning(
            "%s must not be negative: %s; falling back to %s", name, number, default
        )
        return default
    return number


def _parse_positive_int(
    value: Any,
    name: str,
    *,
    default: int,
) -> int:
    """
    解析正整数配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        default: 非法值回退值

    Returns:
        正整数；非法值或非正数回退到 ``default`` 并记录警告
    """
    number = _parse_non_negative_int(value, name, default=default)
    if number <= 0:
        logger.warning(
            "%s must be greater than 0: %s; falling back to %s",
            name,
            number,
            default,
        )
        return default
    return number


def _parse_positive_float(
    value: Any,
    name: str,
    *,
    default: float,
) -> float:
    """
    解析正浮点配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        default: 非法值回退值

    Returns:
        正浮点数；非法值或非正数回退到 ``default`` 并记录警告
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        logger.warning(
            "%s is not a number: %r; falling back to %s", name, value, default
        )
        return default
    if number <= 0:
        logger.warning(
            "%s must be greater than 0: %s; falling back to %s",
            name,
            number,
            default,
        )
        return default
    return number


def _parse_percent(
    value: Any,
    name: str,
    *,
    default: int,
) -> int:
    """
    解析 0–100 的百分比配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        default: 非法值回退值

    Returns:
        0–100 的整数；越界或非整数时回退到 ``default`` 并记录警告
    """
    number = _parse_non_negative_int(value, name, default=default)
    if number > 100:
        logger.warning(
            "%s must be between 0 and 100: %s; falling back to %s",
            name,
            number,
            default,
        )
        return default
    return number


def _parse_choice(
    value: Any,
    name: str,
    choices: frozenset[str],
    default: str,
) -> str:
    """
    解析枚举字符串配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        choices: 合法取值集合
        default: 非法值回退值

    Returns:
        规范化后的枚举值；非法值回退到 ``default`` 并记录警告
    """
    if isinstance(value, bool):
        # PyYAML 会把未加引号的 off 解析为布尔 False，这里按字面量处理
        normalized = "off" if value is False else "on"
    else:
        normalized = str(value if value is not None else default).strip().lower()
    if normalized not in choices:
        logger.warning(
            "Invalid value for %s: %r; falling back to %s", name, value, default
        )
        return default
    return normalized


def _parse_bool(value: Any, name: str, default: bool) -> bool:
    """
    解析布尔配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        default: 非布尔值回退值

    Returns:
        布尔值；类型不正确时回退到 ``default`` 并记录警告
    """
    if isinstance(value, bool):
        return value
    logger.warning("%s must be a boolean: %r; falling back to %s", name, value, default)
    return default


def _parse_volume(value: Any, name: str, default: float) -> float:
    """
    解析 0.0–1.0 的音量配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        default: 非法值回退值

    Returns:
        合法音量；越界或非数字时回退到 ``default`` 并记录警告
    """
    try:
        volume = float(value)
    except (TypeError, ValueError):
        logger.warning(
            "%s is not a number: %r; falling back to %s", name, value, default
        )
        return default
    if not 0.0 <= volume <= 1.0:
        logger.warning(
            "%s must be between 0.0 and 1.0: %s; falling back to %s",
            name,
            volume,
            default,
        )
        return default
    return volume


def _parse_non_negative_seconds(value: Any, name: str, default: float) -> float:
    """
    解析非负秒数配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        default: 非法值回退值

    Returns:
        非负秒数；非法值回退到 ``default`` 并记录警告
    """
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        logger.warning(
            "%s is not a number: %r; falling back to %s", name, value, default
        )
        return default
    if seconds < 0:
        logger.warning(
            "%s must not be negative: %s; falling back to %s", name, seconds, default
        )
        return default
    return seconds


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """递归合并配置，override 优先"""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result
