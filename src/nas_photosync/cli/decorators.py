"""
命令行装饰器

提供命令执行期间的本地操作锁。
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable
from functools import wraps

from nas_photosync.app.services import (
    LockBusyError,
    LockPathError,
    operation_lock,
)
from nas_photosync.cli.context import get_config
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.i18n import tr

logger = logging.getLogger(__name__)

CommandFunc = Callable[[argparse.Namespace], int]


def _locked(blocking: bool) -> Callable[[CommandFunc], CommandFunc]:
    """
    命令装饰器：在命令执行期间持有本地操作锁

    Args:
        blocking: 为 ``True`` 时等待其他操作结束；为 ``False`` 时
            遇到占用立即返回错误

    Returns:
        装饰器
    """

    def decorator(func: CommandFunc) -> CommandFunc:
        """为命令函数包上一层操作锁"""

        @wraps(func)
        def wrapper(args: argparse.Namespace) -> int:
            """加载配置、获取操作锁并执行原命令"""
            config = get_config(args)
            try:
                with operation_lock(config.lock_path, blocking=blocking):
                    return func(args)
            except (LockBusyError, LockPathError) as exc:
                logger.error("%s", exc)
                # --json 模式下 stdout 必须保持纯净，错误信息改走 stderr
                stream = sys.stderr if getattr(args, "json", False) else sys.stdout
                print(
                    tr("Error: %(error)s", error=escape_control_characters(str(exc))),
                    file=stream,
                )
                return 1

        return wrapper

    return decorator
