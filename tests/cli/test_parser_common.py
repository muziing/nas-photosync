"""命令行解析器公共辅助测试"""

from __future__ import annotations

import argparse

import pytest

from nas_photosync.app import i18n as app_i18n
from nas_photosync.cli.argparse_localization import LocalizedArgumentParser
from nas_photosync.cli.parser_common import (
    DOCS_URL,
    DOCS_URL_EN,
    SOURCE_URL,
    add_fast_skip_options,
    add_subcommand_parser,
    docs_url,
    help_footer,
    hide_subcommands,
    parse_finite_float_argument,
    parse_interval_argument,
    parse_non_negative_int_argument,
    parse_timeout_argument,
    subcommand_help_epilog,
)


def test_docs_url_depends_on_language() -> None:
    """中文界面指向根路径，英文界面指向 /en/"""
    app_i18n.activate("zh-Hans")
    assert docs_url() == DOCS_URL
    app_i18n.activate("en")
    assert docs_url() == DOCS_URL_EN


def test_help_footer_contains_docs_source_and_license() -> None:
    """帮助页脚包含在线文档、源码仓库地址与许可证标识"""
    app_i18n.activate("en")
    footer = help_footer()
    assert DOCS_URL_EN in footer
    assert SOURCE_URL in footer
    assert "License: GPL-3.0-or-later" in footer


def test_subcommand_help_epilog_formats_example() -> None:
    """子命令帮助提示包含示例命令"""
    app_i18n.activate("en")
    text = subcommand_help_epilog("nasphotosync sync --help")
    assert "nasphotosync sync --help" in text


def test_add_subcommand_parser_adds_hint_and_footer() -> None:
    """子命令解析器自动附带帮助页脚与可选下一层提示"""
    app_i18n.activate("zh-Hans")
    parser = LocalizedArgumentParser(prog="nasphotosync")
    subparsers = parser.add_subparsers(dest="command")
    subparser = add_subcommand_parser(
        subparsers,
        "group",
        help="分组",
        description="分组描述",
        hint_example="nasphotosync group child --help",
    )
    text = subparser.format_help()
    assert "分组描述" in text
    assert "nasphotosync group child --help" in text
    assert DOCS_URL in text
    assert SOURCE_URL in text


def test_hide_subcommands_removes_from_usage_and_choices() -> None:
    """隐藏子命令不出现在用法与命令列表中"""
    parser = LocalizedArgumentParser(prog="demo")
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("visible", help="visible help")
    subparsers.add_parser("secret", help="secret help")
    hide_subcommands(subparsers, {"secret"})
    text = parser.format_help()
    assert "visible" in text
    assert "secret" not in text


def test_parse_float_argument_validation() -> None:
    """浮点参数拒绝非数字、非有限值、越界和过小值"""
    with pytest.raises(argparse.ArgumentTypeError):
        parse_finite_float_argument("abc", name="--x", minimum=0.0, exclusive=False)
    with pytest.raises(argparse.ArgumentTypeError, match="有限数值"):
        parse_timeout_argument("inf")
    with pytest.raises(argparse.ArgumentTypeError, match="> 0"):
        parse_interval_argument("0")
    assert parse_timeout_argument("0") == 0.0
    assert parse_interval_argument("0.5") == 0.5


def test_parse_non_negative_int_argument_validation() -> None:
    """非负整数参数拒绝非整数、负数和过大值"""
    with pytest.raises(argparse.ArgumentTypeError, match="非负整数"):
        parse_non_negative_int_argument("abc")
    with pytest.raises(argparse.ArgumentTypeError, match="范围内"):
        parse_non_negative_int_argument("-1")
    assert parse_non_negative_int_argument("3") == 3


def test_add_fast_skip_options_defaults() -> None:
    """快速跳过选项默认关闭且滚动校验数量为 None"""
    parser = LocalizedArgumentParser(prog="demo")
    add_fast_skip_options(parser)
    args = parser.parse_args([])
    assert args.full_hash is False
    assert args.no_fast_path is False
    assert args.verify_sample is None
    assert args.dry_run is False
