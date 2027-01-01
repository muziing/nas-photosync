"""argparse 本地化模块单元测试"""

from __future__ import annotations

import argparse

import pytest

from nas_photosync.cli.argparse_localization import (
    LocalizedArgumentParser,
    LocalizedHelpFormatter,
    localize_argument_error,
    subparser_for_namespace,
)


def test_localize_argument_error_passthrough() -> None:
    """未匹配的错误文案原样返回"""
    assert localize_argument_error("unknown failure") == "unknown failure"


def test_localize_argument_error_recurses_into_argument_detail() -> None:
    """argument 前缀会递归翻译内部错误"""
    assert localize_argument_error("argument --timeout: expected one argument") == (
        "参数 --timeout: 需要一个参数值"
    )


def test_subparser_for_namespace_finds_deepest_parser() -> None:
    """嵌套子命令返回最深一层解析器"""
    parser = LocalizedArgumentParser(prog="demo")
    subparsers = parser.add_subparsers(dest="command")
    group = subparsers.add_parser("group")
    group_sub = group.add_subparsers(dest="group_command")
    leaf = group_sub.add_parser("leaf")
    namespace = parser.parse_args(["group", "leaf"])
    assert subparser_for_namespace(parser, namespace) is leaf


def test_subparser_for_namespace_returns_current_without_selection() -> None:
    """未选择子命令时返回当前解析器"""
    parser = LocalizedArgumentParser(prog="demo")
    parser.add_subparsers(dest="command")
    assert subparser_for_namespace(parser, argparse.Namespace(command=None)) is parser


def test_help_formatter_preserves_explicit_line_breaks() -> None:
    """帮助格式器保留显式换行并包装每行"""
    formatter = LocalizedHelpFormatter(prog="demo", width=20)
    text = formatter._fill_text("first line\nsecond line", 20, "  ")
    assert text == "  first line\n  second line"


def test_localized_parser_add_help_flag_toggle() -> None:
    """add_help=False 时不注册默认帮助参数"""
    parser = LocalizedArgumentParser(prog="demo", add_help=False)
    assert parser.add_help is False
    assert not any("-h" in action.option_strings for action in parser._actions)


def test_localized_parser_error_uses_localized_message(capsys) -> None:
    """解析器错误输出翻译后的提示并返回 2"""
    parser = LocalizedArgumentParser(prog="demo")
    parser.add_argument("--value", required=True)
    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args([])
    assert exc_info.value.code == 2
    err = capsys.readouterr().err
    assert "demo: 错误:" in err
    assert "缺少必需的参数: --value" in err
