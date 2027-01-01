"""
argparse 帮助与错误文案本地化

集中封装 argparse 的用法前缀、帮助标题、默认帮助参数和自动生成的错误
文案翻译，避免这些通用行为与具体子命令注册耦合。
"""

from __future__ import annotations

import argparse
import sys
import textwrap
from collections.abc import Iterable
from typing import Any, NoReturn

from nas_photosync.core.i18n import tr


class LocalizedHelpFormatter(argparse.HelpFormatter):
    """将 argparse 自动生成的用法前缀替换为当前语言的帮助格式器。"""

    def _fill_text(self, text: str, width: int, indent: str) -> str:
        """
        按原始换行逐行排版帮助文本

        默认 ``HelpFormatter`` 会把 epilog 中所有换行折叠成空格，导致帮助页脚
        的在线文档与源码地址挤在同一段；这里保留调用方显式给出的换行，同时
        对每行单独折行，避免丢失结构。

        Args:
            text: 待排版的帮助文本
            width: 最大行宽
            indent: 每行缩进

        Returns:
            保留显式换行并完成折行的文本
        """
        lines: list[str] = []
        for raw_line in text.splitlines():
            collapsed = " ".join(raw_line.split())
            if not collapsed:
                lines.append("")
                continue
            lines.append(
                textwrap.fill(
                    collapsed,
                    width,
                    initial_indent=indent,
                    subsequent_indent=indent,
                )
            )
        return "\n".join(lines)

    def _format_usage(
        self,
        usage: str | None,
        actions: Iterable[Any],
        groups: Iterable[Any],
        prefix: str | None,
    ) -> str:
        """
        格式化用法行并翻译默认前缀

        Args:
            usage: 显式传入的用法文本
            actions: 解析器中的动作列表
            groups: 互斥参数组列表
            prefix: 用法前缀；为 ``None`` 时使用翻译后的默认值

        Returns:
            格式化后的用法文本
        """
        if prefix is None:
            prefix = tr("usage: ")
        return super()._format_usage(usage, actions, groups, prefix)


def localize_argument_error(message: str) -> str:
    """
    翻译 argparse 生成的参数错误文案

    Args:
        message: argparse 已格式化的英文错误信息

    Returns:
        当前语言下的错误信息；未匹配时原样返回
    """
    if message.startswith("unrecognized arguments: "):
        arguments = message.removeprefix("unrecognized arguments: ")
        return tr("unrecognized arguments: %(arguments)s", arguments=arguments)
    if message.startswith("the following arguments are required: "):
        arguments = message.removeprefix("the following arguments are required: ")
        return tr(
            "the following arguments are required: %(arguments)s",
            arguments=arguments,
        )
    one_of_prefix = "one of the arguments "
    one_of_suffix = " is required"
    if message.startswith(one_of_prefix) and message.endswith(one_of_suffix):
        arguments = message[len(one_of_prefix) : -len(one_of_suffix)]
        return tr(
            "one of the arguments %(arguments)s is required",
            arguments=arguments,
        )
    if message.startswith("argument "):
        argument_name, separator, detail = message.removeprefix("argument ").partition(
            ": "
        )
        if separator:
            return tr(
                "argument %(argument_name)s: %(message)s",
                argument_name=argument_name,
                message=localize_argument_error(detail),
            )
    if message == "expected one argument":
        return tr("expected one argument")
    if message == "expected at most one argument":
        return tr("expected at most one argument")
    if message == "expected at least one argument":
        return tr("expected at least one argument")
    expected_prefix = "expected "
    expected_parts = message.removeprefix(expected_prefix).split(" ")
    if (
        message.startswith(expected_prefix)
        and len(expected_parts) == 2
        and expected_parts[0].isdigit()
        and expected_parts[1] in {"argument", "arguments"}
    ):
        count = expected_parts[0]
        if expected_parts[1] == "argument":
            return tr("expected %(count)s argument", count=count)
        return tr("expected %(count)s arguments", count=count)
    if message.startswith("not allowed with argument "):
        argument = message.removeprefix("not allowed with argument ")
        return tr("not allowed with argument %(argument)s", argument=argument)
    ambiguous_prefix = "ambiguous option: "
    if message.startswith(ambiguous_prefix):
        option, separator, matches = message.removeprefix(ambiguous_prefix).partition(
            " could match "
        )
        if separator:
            return tr(
                "ambiguous option: %(option)s could match %(matches)s",
                option=option,
                matches=matches,
            )
    if message.startswith("ignored explicit argument "):
        argument = message.removeprefix("ignored explicit argument ")
        return tr("ignored explicit argument %(argument)s", argument=argument)
    if message.startswith("unexpected option string: "):
        option = message.removeprefix("unexpected option string: ")
        return tr("unexpected option string: %(option)s", option=option)
    unknown_parser_prefix = "unknown parser "
    if message.startswith(unknown_parser_prefix):
        parser_name, separator, choices_part = message.removeprefix(
            unknown_parser_prefix
        ).partition(" (choices: ")
        if separator and choices_part.endswith(")"):
            return tr(
                "unknown parser %(parser_name)s (choices: %(choices)s)",
                parser_name=parser_name,
                choices=choices_part[:-1],
            )
    conflict_prefix = "conflicting option string: "
    if message.startswith(conflict_prefix):
        option = message.removeprefix(conflict_prefix)
        return tr("conflicting option string: %(option)s", option=option)
    conflicts_prefix = "conflicting option strings: "
    if message.startswith(conflicts_prefix):
        option = message.removeprefix(conflicts_prefix)
        return tr("conflicting option strings: %(option)s", option=option)
    if message.startswith("command '") and message.endswith("' is deprecated"):
        parser_name = message[len("command '") : -len("' is deprecated")]
        return tr(
            "command '%(parser_name)s' is deprecated",
            parser_name=parser_name,
        )
    if message.startswith("option '") and message.endswith("' is deprecated"):
        option = message[len("option '") : -len("' is deprecated")]
        return tr("option '%(option)s' is deprecated", option=option)
    if message.startswith("argument '") and message.endswith("' is deprecated"):
        argument_name = message[len("argument '") : -len("' is deprecated")]
        return tr(
            "argument '%(argument_name)s' is deprecated",
            argument_name=argument_name,
        )
    invalid_choice_prefix = "invalid choice: "
    invalid_choice_marker = " (choose from "
    if message.startswith(invalid_choice_prefix) and message.endswith(")"):
        body = message[len(invalid_choice_prefix) : -1]
        value, separator, choices = body.partition(invalid_choice_marker)
        if separator:
            value_core, maybe, closest = value.partition(", maybe you meant ")
            if maybe and closest.endswith("?"):
                return tr(
                    "invalid choice: %(value)s, maybe you meant %(closest)s? "
                    "(choose from %(choices)s)",
                    value=value_core,
                    closest=closest[:-1],
                    choices=choices,
                )
            return tr(
                "invalid choice: %(value)s (choose from %(choices)s)",
                value=value,
                choices=choices,
            )
    invalid_value_prefix = "invalid "
    invalid_value_marker = " value: "
    if message.startswith(invalid_value_prefix) and invalid_value_marker in message:
        type_name, _separator, value = message.removeprefix(
            invalid_value_prefix
        ).partition(invalid_value_marker)
        return tr(
            "invalid %(type)s value: %(value)s",
            type=type_name,
            value=value,
        )
    if message.startswith('argument "-" with mode '):
        mode = message.removeprefix('argument "-" with mode ')
        return tr('argument "-" with mode %(mode)s', mode=mode)
    if message.startswith("can't open '") and "': " in message:
        filename, _separator, error = message.removeprefix("can't open '").partition(
            "': "
        )
        return tr(
            "can't open '%(filename)s': %(error)s",
            filename=filename,
            error=error,
        )
    return message


def subparser_for_namespace(
    parser: argparse.ArgumentParser,
    namespace: argparse.Namespace,
) -> argparse.ArgumentParser:
    """
    定位当前参数实际进入的最深子命令解析器

    Args:
        parser: 根解析器或任意层级的解析器
        namespace: 已解析出的参数命名空间

    Returns:
        最深层已选中的子命令解析器；未选中子命令时返回当前解析器
    """
    current = parser
    while True:
        subparsers: Any = next(
            (
                action
                for action in current._actions
                if isinstance(action, argparse._SubParsersAction)
            ),
            None,
        )
        if subparsers is None:
            return current
        selected = getattr(namespace, subparsers.dest, None)
        if not isinstance(selected, str) or selected not in subparsers.choices:
            return current
        current = subparsers.choices[selected]


class LocalizedArgumentParser(argparse.ArgumentParser):
    """翻译 argparse 自动生成的帮助项与错误文案的解析器。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """
        构造解析器并接管默认帮助参数

        Args:
            *args: 传给 ``argparse.ArgumentParser`` 的位置参数
            **kwargs: 传给 ``argparse.ArgumentParser`` 的关键字参数
        """
        add_help = bool(kwargs.pop("add_help", True))
        kwargs.setdefault("formatter_class", LocalizedHelpFormatter)
        kwargs["add_help"] = False
        super().__init__(*args, **kwargs)
        self.add_help = add_help
        if add_help:
            self.add_argument(
                "-h",
                "--help",
                action="help",
                default=argparse.SUPPRESS,
                help=tr("show this help message and exit"),
            )
        self._positionals.title = tr("positional arguments")
        self._optionals.title = tr("options")

    def parse_args(
        self,
        args: Iterable[str] | None = None,
        namespace: Any = None,
    ) -> Any:
        """
        解析参数并在最近的子命令层级报告未识别参数

        Args:
            args: 命令行参数序列；默认使用 ``sys.argv[1:]``
            namespace: 预填充的命名空间

        Returns:
            解析后的参数命名空间
        """
        parsed, remaining = self.parse_known_args(args, namespace)
        if remaining:
            selected = subparser_for_namespace(self, parsed)
            selected.error(f"unrecognized arguments: {' '.join(remaining)}")
        return parsed

    def error(self, message: str) -> NoReturn:
        """
        以当前语言输出用法和错误信息并退出

        Args:
            message: 原始错误信息
        """
        self.print_usage(sys.stderr)
        self.exit(
            2,
            tr(
                "%(prog)s: error: %(message)s\n",
                prog=self.prog,
                message=localize_argument_error(message),
            ),
        )
