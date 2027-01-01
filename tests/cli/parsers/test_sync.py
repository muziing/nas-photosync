"""同步与只读诊断子命令注册测试"""

from __future__ import annotations

from typing import Any

from nas_photosync.cli.argparse_localization import LocalizedArgumentParser
from nas_photosync.cli.parsers.sync import add_sync_parsers


def _command(return_code: int = 0):
    """构造返回固定退出码的命令桩"""

    def command(_args: Any) -> int:
        """返回固定退出码"""
        return return_code

    return command


def _build_parser():
    """构建仅包含同步域子命令的解析器"""
    parser = LocalizedArgumentParser(prog="nasphotosync")
    subparsers = parser.add_subparsers(dest="command")
    add_sync_parsers(
        subparsers,
        cmd_sync=_command(1),
        cmd_watch=_command(2),
        cmd_preview=_command(3),
        cmd_feedback_test=_command(4),
        cmd_inspect=_command(5),
        cmd_verify_card=_command(6),
    )
    return parser


def test_sync_domain_parsers_inject_commands() -> None:
    """六个同步与诊断命令均完成注册并绑定对应函数"""
    parser = _build_parser()
    expected = {
        "sync": 1,
        "watch": 2,
        "preview": 3,
        "feedback-test": 4,
        "inspect": 5,
        "verify-card": 6,
    }
    for name, return_code in expected.items():
        args = parser.parse_args([name])
        assert args.func(args) == return_code


def test_watch_options_and_help_footer() -> None:
    """watch 参数可解析且帮助包含项目链接"""
    parser = _build_parser()
    args = parser.parse_args(["watch", "--timeout", "5", "--loop"])
    assert args.timeout == 5.0
    assert args.loop is True
    subparser = parser._subparsers._group_actions[0].choices["watch"]
    assert "https://github.com/muziing/nas-photosync" in subparser.format_help()
