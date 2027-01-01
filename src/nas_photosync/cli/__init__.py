"""
命令行入口

提供同步、账本、重建、对账、审计、恢复和忽略等子命令。
"""

from __future__ import annotations

import logging
import sys

from nas_photosync.app import i18n
from nas_photosync.app.config import ConfigLoadError
from nas_photosync.app.logging import SafeFormatter
from nas_photosync.app.runtime import (
    TargetConfigError,
    TargetUnsupportedError,
    WebDAVExtraMissingError,
)
from nas_photosync.app.services import TargetError
from nas_photosync.cli.commands.feedback import emit_feedback_argument_error
from nas_photosync.cli.parser import build_parser, subparser_for_namespace
from nas_photosync.core.filenames import InvalidHostIdError, escape_control_characters
from nas_photosync.core.i18n import tr


def _is_feedback_test_json(args_list: list[str]) -> bool:
    """
    判断解析失败的参数是否针对 ``feedback-test --json``

    跳过全局 ``--config``/``--lang`` 及其值后找到子命令；只有子命令是
    ``feedback-test`` 且后续参数包含 ``--json`` 时返回 ``True``。

    Args:
        args_list: 命令行参数列表

    Returns:
        需要输出结构化参数错误 JSON 时返回 ``True``
    """
    index = 0
    command: str | None = None
    while index < len(args_list):
        token = args_list[index]
        if token in {"--config", "--lang"}:
            index += 2
            continue
        if token.startswith(("--config=", "--lang=")):
            index += 1
            continue
        if token.startswith("-"):
            index += 1
            continue
        command = token
        break
    if command != "feedback-test":
        return False
    return "--json" in args_list[index + 1 :]


def main(argv: list[str] | None = None) -> int:
    """CLI 入口"""
    # Windows 旧版控制台可能使用 cp1252；中文帮助输出不应因此抛异常。
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass

    # 在配置加载与 setup_logging 之前可能已有错误日志（如命令锁失败）；给
    # logging.lastResort 也装上安全格式化器，避免未配置 handler 时把原始
    # 控制字符写到终端。
    last_resort = logging.lastResort
    if isinstance(last_resort, logging.StreamHandler):
        last_resort.setFormatter(SafeFormatter("%(message)s"))

    args_list = list(sys.argv[1:] if argv is None else argv)

    # 必须在构造解析器之前完成语言设置：--help 会在解析过程中直接退出
    i18n.setup_startup(args_list)

    parser = build_parser()
    try:
        args = parser.parse_args(args_list)
    except SystemExit as exc:
        if exc.code == 2 and _is_feedback_test_json(args_list):
            return emit_feedback_argument_error(args_list)
        raise

    if not hasattr(args, "func"):
        if args.command is None:
            # 没有子命令时默认 sync；把全局选项保留在 sync 之前
            args = parser.parse_args([*args_list, "sync"])
        else:
            subparser_for_namespace(parser, args).print_help(file=sys.stderr)
            return 2

    # 配置加载后会在 get_config 中按配置重新归并语言
    try:
        return int(args.func(args) or 0)
    except ConfigLoadError as exc:
        print(
            tr("Error: %(error)s", error=escape_control_characters(str(exc))),
            file=sys.stderr,
        )
        return 2
    except WebDAVExtraMissingError as exc:
        print(
            tr("Error: %(error)s", error=escape_control_characters(str(exc))),
            file=sys.stderr,
        )
        return 2
    except TargetConfigError as exc:
        print(
            tr("Error: %(error)s", error=escape_control_characters(str(exc))),
            file=sys.stderr,
        )
        return 2
    except TargetUnsupportedError as exc:
        print(
            tr("Error: %(error)s", error=escape_control_characters(str(exc))),
            file=sys.stderr,
        )
        return 2
    except TargetError as exc:
        print(
            tr("Error: %(error)s", error=escape_control_characters(str(exc))),
            file=sys.stderr,
        )
        return 1
    except InvalidHostIdError as exc:
        print(
            tr("Error: %(error)s", error=escape_control_characters(str(exc))),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
