"""配置与诊断子命令注册测试"""

from __future__ import annotations

from typing import Any

from nas_photosync.cli.argparse_localization import LocalizedArgumentParser
from nas_photosync.cli.parsers.config import add_config_parsers


def _command(return_code: int = 0):
    """构造返回固定退出码的命令桩"""

    def command(_args: Any) -> int:
        """返回固定退出码"""
        return return_code

    return command


def test_config_domain_commands_are_registered() -> None:
    """config init/migrate 与 doctor 均绑定对应函数"""
    parser = LocalizedArgumentParser(prog="nasphotosync")
    subparsers = parser.add_subparsers(dest="command")
    add_config_parsers(
        subparsers,
        cmd_config_init=_command(1),
        cmd_config_migrate=_command(2),
        cmd_doctor=_command(3),
    )
    args = parser.parse_args(["config", "init", "--profile", "client-local"])
    assert args.func(args) == 1
    assert (
        parser.parse_args(["config", "migrate"]).func(
            parser.parse_args(["config", "migrate"])
        )
        == 2
    )
    assert (
        parser.parse_args(["doctor", "--offline"]).func(
            parser.parse_args(["doctor", "--offline"])
        )
        == 3
    )


def test_config_group_help_has_hint_and_footer() -> None:
    """config 分组帮助包含下一层提示与文档链接"""
    parser = LocalizedArgumentParser(prog="nasphotosync")
    subparsers = parser.add_subparsers(dest="command")
    add_config_parsers(
        subparsers,
        cmd_config_init=_command(),
        cmd_config_migrate=_command(),
        cmd_doctor=_command(),
    )
    choices = parser._subparsers._group_actions[0].choices
    text = choices["config"].format_help()
    assert "nasphotosync config init --help" in text
    assert "https://github.com/muziing/nas-photosync" in text
