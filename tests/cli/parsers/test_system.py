"""系统集成子命令注册测试"""

from __future__ import annotations

from typing import Any

from nas_photosync.cli.argparse_localization import LocalizedArgumentParser
from nas_photosync.cli.parsers.system import add_system_parsers


def _command(_args: Any) -> int:
    """返回固定退出码的命令桩"""
    return 7


def test_system_subcommands_are_registered_and_helpers_hidden() -> None:
    """system 子命令绑定命令且内部 helper 被隐藏"""
    parser = LocalizedArgumentParser(prog="nasphotosync")
    subparsers = parser.add_subparsers(dest="command")
    add_system_parsers(subparsers, cmd_system=_command)
    args = parser.parse_args(["system", "install-udev", "--automount"])
    assert args.func(args) == 7
    assert args.automount is True
    assert parser.parse_args(["system", "status"]).func is _command
    system_help = subparsers.choices["system"].format_help()
    assert "udev-mount" not in system_help
    assert "https://nas-photosync.muzing.top/" in system_help


def test_system_install_timers_shares_install_options() -> None:
    """install-timers 同样接受公共安装选项并绑定命令"""
    parser = LocalizedArgumentParser(prog="nasphotosync")
    subparsers = parser.add_subparsers(dest="command")
    add_system_parsers(subparsers, cmd_system=_command)
    args = parser.parse_args(
        [
            "system",
            "install-timers",
            "--user",
            "alice",
            "--executable",
            "/usr/bin/nasphotosync",
            "--dry-run",
        ]
    )
    assert args.user == "alice"
    assert args.executable == "/usr/bin/nasphotosync"
    assert args.dry_run is True
    assert args.func(args) == 7
