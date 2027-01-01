"""账本与维护子命令注册测试"""

from __future__ import annotations

from typing import Any

from nas_photosync.cli.argparse_localization import LocalizedArgumentParser
from nas_photosync.cli.parsers.ledger import add_ignore_parser, add_ledger_parsers


def _command(return_code: int = 0):
    """构造返回固定退出码的命令桩"""

    def command(_args: Any) -> int:
        """返回固定退出码"""
        return return_code

    return command


def _build_parser():
    """构建包含账本与维护域子命令的解析器"""
    parser = LocalizedArgumentParser(prog="nasphotosync")
    subparsers = parser.add_subparsers(dest="command")
    add_ledger_parsers(
        subparsers,
        cmd_status=_command(1),
        cmd_ledger_pull=_command(2),
        cmd_ledger_import=_command(3),
        cmd_ledger_export=_command(4),
        cmd_rebuild=_command(5),
        cmd_reconcile=_command(6),
        cmd_audit=_command(7),
        cmd_restore=_command(8),
    )
    add_ignore_parser(subparsers, cmd_ignore=_command(9))
    return parser


def test_ledger_domain_commands_are_registered() -> None:
    """账本、维护与 ignore 子命令均绑定对应命令函数"""
    parser = _build_parser()
    assert parser.parse_args(["status"]).func(parser.parse_args(["status"])) == 1
    assert (
        parser.parse_args(["ledger", "pull"]).func(
            parser.parse_args(["ledger", "pull"])
        )
        == 2
    )
    assert (
        parser.parse_args(["ledger", "import", "--from-nas"]).func(
            parser.parse_args(["ledger", "import", "--from-nas"])
        )
        == 3
    )
    assert (
        parser.parse_args(["ledger", "export", "--out", "x.jsonl"]).func(
            parser.parse_args(["ledger", "export", "--out", "x.jsonl"])
        )
        == 4
    )
    assert parser.parse_args(["rebuild"]).func(parser.parse_args(["rebuild"])) == 5
    assert parser.parse_args(["reconcile"]).func(parser.parse_args(["reconcile"])) == 6
    assert parser.parse_args(["audit"]).func(parser.parse_args(["audit"])) == 7
    assert parser.parse_args(["restore"]).func(parser.parse_args(["restore"])) == 8
    assert parser.parse_args(["ignore"]).func(parser.parse_args(["ignore"])) == 9


def test_ledger_subcommands_have_help_footer() -> None:
    """嵌套账本子命令帮助同样包含项目链接"""
    parser = _build_parser()
    choices = parser._subparsers._group_actions[0].choices
    help_text = choices["ledger"].format_help()
    assert "nasphotosync ledger pull --help" in help_text
    assert "https://nas-photosync.muzing.top/" in help_text
