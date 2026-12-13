"""
命令行上下文

提供按参数缓存的配置对象，避免同一命令内重复读取配置文件。
"""

from __future__ import annotations

import argparse
import os
from typing import cast

from nas_photosync.app import i18n
from nas_photosync.app.config import Config


def _apply_language(args: argparse.Namespace, config: Config) -> None:
    """
    在配置加载后重新归并语言

    启动期只考虑命令行、环境变量与系统设置；配置文件里的 ``language``
    要在配置成功加载后才能参与。

    Args:
        args: 命令行参数命名空间
        config: 已加载的配置对象
    """
    tag = i18n.resolve_language(
        cli=getattr(args, "lang", None),
        config=config.language,
        environ=os.environ,
        system=i18n.detect_system_language(),
    )
    i18n.activate(tag)


def get_config(args: argparse.Namespace) -> Config:
    """
    获取当前命令的配置对象

    同一个 ``argparse.Namespace`` 只会加载一次配置；后续调用复用缓存结果。
    配置加载成功后会立即按配置归并语言。

    Args:
        args: 命令行参数命名空间

    Returns:
        配置对象
    """
    cached = getattr(args, "_config", None)
    if cached is not None:
        return cast(Config, cached)
    config = Config(getattr(args, "config", None))
    vars(args)["_config"] = config
    _apply_language(args, config)
    return config
