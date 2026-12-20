"""
配置值解析辅助

负责把 YAML 中的原始值转换成受控类型；非法值回退默认值并记录警告。
"""

from __future__ import annotations

import copy
import logging
import math
from typing import Any

from nas_photosync.app.i18n import AUTO, negotiate

logger = logging.getLogger(__name__)

# 单次数值配置允许的最大秒数（10 年），用于拒绝明显异常的超大值
MAX_DURATION_SECONDS = 10 * 365 * 24 * 60 * 60

# 整数配置允许的最大值（带符号 32 位整数上限），避免异常大整数影响循环或资源分配
MAX_CONFIG_INT = 2**31 - 1


def _to_finite_float(value: Any) -> float | None:
    """
    把原始配置值转换为有限浮点数

    Args:
        value: 原始配置值

    Returns:
        有限浮点数；布尔值、类型错误、转换溢出或 ``NaN``/``Infinity`` 时返回 ``None``
    """
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number):
        return None
    return number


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
        ValueError: 不是有限数字、超出合理范围或不满足最小值要求
    """
    number = _to_finite_float(value)
    if number is None:
        raise ValueError(f"{name} must be a finite number, current value: {value!r}")
    if number > MAX_DURATION_SECONDS:
        raise ValueError(
            f"{name} must be <= {MAX_DURATION_SECONDS}, current value: {number}"
        )

    valid = number > minimum if exclusive else number >= minimum
    if not valid:
        comparator = ">" if exclusive else ">="
        raise ValueError(
            f"{name} must be {comparator} {minimum}, current value: {number}"
        )
    return number


def _parse_watch_override(value: Any) -> float | None:
    """
    安全转换 CLI 或调用方传入的 watch 秒数

    Args:
        value: 原始覆盖值

    Returns:
        有限浮点数；类型错误、非有限或绝对值超过 ``MAX_DURATION_SECONDS`` 时
        返回 ``None``
    """
    number = _to_finite_float(value)
    if number is None or abs(number) > MAX_DURATION_SECONDS:
        return None
    return number


def _parse_non_negative_int(
    value: Any,
    name: str,
    *,
    default: int,
    maximum: int | None = MAX_CONFIG_INT,
) -> int:
    """
    解析非负整数配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        default: 非法值回退值
        maximum: 允许的最大值；``None`` 表示不设上限（由调用方另行裁剪）

    Returns:
        非负整数；非法值、负数或超大值回退到 ``default`` 并记录警告
    """
    if isinstance(value, bool):
        logger.warning(
            "%s is not an integer: %r; falling back to %s", name, value, default
        )
        return default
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
    if maximum is not None and number > maximum:
        logger.warning(
            "%s is too large: %s (maximum %s); falling back to %s",
            name,
            number,
            maximum,
            default,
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
        正浮点数；非法值、非正数或超出合理范围回退到 ``default`` 并记录警告
    """
    number = _to_finite_float(value)
    if number is None:
        logger.warning(
            "%s is not a finite number: %r; falling back to %s", name, value, default
        )
        return default
    if number <= 0 or number > MAX_DURATION_SECONDS:
        logger.warning(
            "%s must be greater than 0 and <= %s: %s; falling back to %s",
            name,
            MAX_DURATION_SECONDS,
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
        合法音量；越界、非有限或非数字时回退到 ``default`` 并记录警告
    """
    volume = _to_finite_float(value)
    if volume is None:
        logger.warning(
            "%s is not a finite number: %r; falling back to %s", name, value, default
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
        非负秒数；非法值、负数或超出合理范围回退到 ``default`` 并记录警告
    """
    seconds = _to_finite_float(value)
    if seconds is None:
        logger.warning(
            "%s is not a finite number: %r; falling back to %s", name, value, default
        )
        return default
    if seconds < 0 or seconds > MAX_DURATION_SECONDS:
        logger.warning(
            "%s must be between 0 and %s: %s; falling back to %s",
            name,
            MAX_DURATION_SECONDS,
            seconds,
            default,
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
