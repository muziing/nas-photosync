"""
系统集成子命令参数注册

负责 ``system`` 及其安装、卸载、状态查询与内部 helper 子命令的参数定义；
只构造解析器，不执行命令或 I/O。
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

from nas_photosync.cli.parser_common import add_subcommand_parser, hide_subcommands
from nas_photosync.core.i18n import tr

CommandFunc = Callable[[argparse.Namespace], int]


def _add_system_install_options(
    parser: argparse.ArgumentParser,
    cmd_system: CommandFunc,
) -> None:
    """
    为 system install 子命令添加公共参数

    Args:
        parser: 目标子命令解析器
        cmd_system: ``system`` 命令实现
    """
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=tr("Only show what would be written"),
    )
    parser.add_argument(
        "--user",
        default=None,
        help=tr("Run the service as this user (default: SUDO_USER)"),
    )
    parser.add_argument(
        "--executable",
        default=None,
        help=tr("Path to the installed nasphotosync executable"),
    )
    parser.set_defaults(func=cmd_system)


def add_system_parsers(
    subparsers: Any,
    *,
    cmd_system: CommandFunc,
) -> None:
    """
    注册系统集成相关子命令

    Args:
        subparsers: 根解析器的子解析器动作
        cmd_system: ``system`` 命令实现
    """
    system_parser = add_subcommand_parser(
        subparsers,
        "system",
        help=tr("Install or remove Linux udev/systemd integration"),
        description=tr(
            "Manage Linux udev rules, trigger services, and maintenance timers for "
            "automatic card detection and scheduled ledger upkeep."
        ),
        hint_example="nasphotosync system status --help",
    )
    system_sub = system_parser.add_subparsers(dest="system_command")

    install_udev_parser = add_subcommand_parser(
        system_sub,
        "install-udev",
        help=tr("Install the udev rule and trigger service"),
        description=tr(
            "Install the udev rule and trigger service, optionally with --automount "
            "for read-only automatic mounting and unmounting after sync."
        ),
    )
    _add_system_install_options(install_udev_parser, cmd_system)
    install_udev_parser.add_argument(
        "--automount",
        action="store_true",
        help=tr("Automatically mount card partitions read-only and unmount after sync"),
    )

    uninstall_udev_parser = add_subcommand_parser(
        system_sub,
        "uninstall-udev",
        help=tr("Remove the udev rule and trigger service"),
        description=tr(
            "Remove the managed udev rule, trigger service, and automount "
            "configuration without deleting photos, ledger, or user configuration."
        ),
    )
    uninstall_udev_parser.add_argument(
        "--dry-run",
        action="store_true",
        help=tr("Only show what would be removed"),
    )
    uninstall_udev_parser.set_defaults(func=cmd_system)

    install_timers_parser = add_subcommand_parser(
        system_sub,
        "install-timers",
        help=tr("Install and enable maintenance timers"),
        description=tr(
            "Install and enable systemd timers for daily reconciliation and weekly "
            "ledger auditing."
        ),
    )
    _add_system_install_options(install_timers_parser, cmd_system)

    uninstall_timers_parser = add_subcommand_parser(
        system_sub,
        "uninstall-timers",
        help=tr("Disable and remove maintenance timers"),
        description=tr(
            "Disable and remove the managed maintenance timers without deleting "
            "photos, ledger, or user configuration."
        ),
    )
    uninstall_timers_parser.add_argument(
        "--dry-run",
        action="store_true",
        help=tr("Only show what would be removed"),
    )
    uninstall_timers_parser.set_defaults(func=cmd_system)

    system_status_parser = add_subcommand_parser(
        system_sub,
        "status",
        help=tr("Show installed system integration files"),
        description=tr(
            "Show whether managed udev, trigger, automount, and timer files are "
            "installed and which nasphotosync executable they reference."
        ),
    )
    system_status_parser.add_argument(
        "--executable",
        default=None,
        help=tr("Path to the installed nasphotosync executable"),
    )
    system_status_parser.set_defaults(func=cmd_system)

    # 内部兼容/诊断入口：drop-in 使用安装到 /usr/libexec 的独立 helper
    udev_mount_parser = add_subcommand_parser(
        system_sub,
        "udev-mount",
        help=argparse.SUPPRESS,
        description=tr(
            "Internal helper used by the automount service to mount a card "
            "partition read-only before sync. Not intended for direct use."
        ),
    )
    udev_mount_parser.add_argument("device", help=tr("Device name, for example sdb1"))
    udev_mount_parser.set_defaults(func=cmd_system)

    udev_unmount_parser = add_subcommand_parser(
        system_sub,
        "udev-unmount",
        help=argparse.SUPPRESS,
        description=tr(
            "Internal helper used by the automount service to clean up mounts "
            "after sync. Not intended for direct use."
        ),
    )
    udev_unmount_parser.add_argument("device", help=tr("Device name, for example sdb1"))
    udev_unmount_parser.set_defaults(func=cmd_system)
    hide_subcommands(system_sub, {"udev-mount", "udev-unmount"})
