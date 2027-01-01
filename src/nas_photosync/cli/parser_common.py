"""
命令行解析器公共辅助

提供共享的参数类型校验、通用选项、帮助页脚（在线文档、开源地址与许可证
标识）和子命令解析器注册辅助；不放具体业务子命令定义，也不执行 I/O。
"""

from __future__ import annotations

import argparse
import math
from typing import Any, cast

from nas_photosync.app.config_parsers import MAX_CONFIG_INT, MAX_DURATION_SECONDS
from nas_photosync.cli.program_info import LICENSE_ID
from nas_photosync.core.i18n import current_language, tr

# 项目公开文档站点与源码仓库；帮助页脚统一展示，避免各子命令重复维护
DOCS_URL = "https://nas-photosync.muzing.top/"
DOCS_URL_EN = "https://nas-photosync.muzing.top/en/"
SOURCE_URL = "https://github.com/muziing/nas-photosync"


def docs_url() -> str:
    """
    返回当前界面语言对应的在线文档地址

    Returns:
        英文界面返回文档站英文镜像地址，其他语言返回中文根地址
    """
    if current_language() == "en":
        return DOCS_URL_EN
    return DOCS_URL


def help_footer() -> str:
    """
    构造统一帮助页脚

    Returns:
        包含在线文档、源码仓库地址与许可证标识的本地化文本
    """
    documentation = tr("Documentation: %(url)s", url=docs_url())
    source = tr("Source code: %(url)s", url=SOURCE_URL)
    license_line = tr("License: %(license)s", license=LICENSE_ID)
    return f"{documentation}\n{source}\n{license_line}"


def subcommand_help_epilog(example: str) -> str:
    """
    构造提示如何查看子命令帮助的 epilog 文本

    Args:
        example: 该层级的子命令帮助示例命令

    Returns:
        当前语言下的帮助提示
    """
    return tr(
        "To see help for a specific subcommand, put --help after the "
        "subcommand, for example: %(example)s",
        example=example,
    )


def add_subcommand_parser(
    subparsers: Any,
    name: str,
    *,
    help: str,
    description: str,
    hint_example: str | None = None,
) -> argparse.ArgumentParser:
    """
    注册带统一样式描述与帮助页脚的子命令解析器

    Args:
        subparsers: 父解析器的子解析器动作
        name: 子命令名称
        help: 子命令列表中的简短说明
        description: ``--help`` 中的详细描述
        hint_example: 中间层级可选的下一层帮助示例命令

    Returns:
        新建的子命令解析器
    """
    sections: list[str] = []
    if hint_example is not None:
        sections.append(subcommand_help_epilog(hint_example))
    sections.append(help_footer())
    parser = subparsers.add_parser(
        name,
        help=help,
        description=description,
        epilog="\n\n".join(sections),
    )
    return cast(argparse.ArgumentParser, parser)


def hide_subcommands(subparsers: Any, hidden_names: set[str]) -> None:
    """
    从子命令的用法与列表中隐藏内部子命令

    Args:
        subparsers: ``argparse`` 子解析器动作
        hidden_names: 需要隐藏的子命令名称集合
    """
    visible_names = [name for name in subparsers.choices if name not in hidden_names]
    subparsers.metavar = "{" + ",".join(visible_names) + "}"
    subparsers._choices_actions = [
        action
        for action in subparsers._choices_actions
        if action.dest not in hidden_names
    ]


def parse_finite_float_argument(
    text: str,
    *,
    name: str,
    minimum: float,
    exclusive: bool,
) -> float:
    """
    解析有限浮点 CLI 参数

    Args:
        text: 原始参数文本
        name: 参数名称，用于错误信息
        minimum: 允许的最小值
        exclusive: 为 ``True`` 时要求严格大于 ``minimum``

    Returns:
        校验通过的有限浮点数

    Raises:
        argparse.ArgumentTypeError: 不是数字、非有限、超出合理范围或小于最小值
    """
    try:
        value = float(text)
    except (TypeError, ValueError, OverflowError) as exc:
        raise argparse.ArgumentTypeError(
            tr("%(name)s must be a number: %(text)s", name=name, text=repr(text))
        ) from exc
    if not math.isfinite(value) or value > MAX_DURATION_SECONDS:
        raise argparse.ArgumentTypeError(
            tr(
                "%(name)s must be a finite number within range: %(text)s",
                name=name,
                text=repr(text),
            )
        )
    if value < minimum or (exclusive and value == minimum):
        comparator = ">" if exclusive else ">="
        raise argparse.ArgumentTypeError(
            tr(
                "%(name)s must be %(comparator)s %(minimum)s: %(text)s",
                name=name,
                comparator=comparator,
                minimum=f"{minimum:g}",
                text=repr(text),
            )
        )
    return value


def parse_timeout_argument(text: str) -> float:
    """解析 ``--timeout``：非负有限秒数"""
    return parse_finite_float_argument(
        text, name="--timeout", minimum=0.0, exclusive=False
    )


def parse_interval_argument(text: str) -> float:
    """解析 ``--interval``：正有限秒数"""
    return parse_finite_float_argument(
        text, name="--interval", minimum=0.0, exclusive=True
    )


def parse_non_negative_int_argument(text: str) -> int:
    """
    解析非负整数 CLI 参数

    Args:
        text: 原始参数文本

    Returns:
        0 到 ``MAX_CONFIG_INT`` 之间的整数

    Raises:
        argparse.ArgumentTypeError: 不是整数、为负数或超大
    """
    try:
        value = int(text)
    except (TypeError, ValueError, OverflowError) as exc:
        raise argparse.ArgumentTypeError(
            tr("expected a non-negative integer: %(text)s", text=repr(text))
        ) from exc
    if value < 0 or value > MAX_CONFIG_INT:
        raise argparse.ArgumentTypeError(
            tr(
                "expected a non-negative integer within range: %(text)s",
                text=repr(text),
            )
        )
    return value


def add_fast_skip_options(parser: argparse.ArgumentParser) -> None:
    """
    为 sync / watch 添加快速跳过相关参数

    Args:
        parser: 目标子命令解析器
    """
    parser.add_argument(
        "--full-hash",
        action="store_true",
        help=tr("Force a full SHA-256 for every photo"),
    )
    parser.add_argument(
        "--no-fast-path",
        action="store_true",
        help=tr("Disable fast skip for this run (same as --full-hash)"),
    )
    parser.add_argument(
        "--verify-sample",
        type=parse_non_negative_int_argument,
        default=None,
        help=tr(
            "Number of photos to spot-check this run; 0 disables (default from config)"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=tr(
            "Online read-only preview: read the latest NAS ledger and check "
            "target writability; no hashing, no upload, no manifest writes, and "
            "no NAS writes. Use preview for a fully offline preview."
        ),
    )
