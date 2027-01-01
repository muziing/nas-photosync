"""
配置与诊断子命令参数注册

负责 ``config`` 子命令与 ``doctor`` 的参数定义；只构造解析器，不执行命令或
I/O。
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

from nas_photosync.cli.commands.config import PROFILE_CLIENT_SFTP, PROFILES
from nas_photosync.cli.parser_common import add_subcommand_parser
from nas_photosync.core.i18n import tr

CommandFunc = Callable[[argparse.Namespace], int]


def add_config_parsers(
    subparsers: Any,
    *,
    cmd_config_init: CommandFunc,
    cmd_config_migrate: CommandFunc,
    cmd_doctor: CommandFunc,
) -> None:
    """
    注册配置与诊断相关子命令

    Args:
        subparsers: 根解析器的子解析器动作
        cmd_config_init: ``config init`` 命令实现
        cmd_config_migrate: ``config migrate`` 命令实现
        cmd_doctor: ``doctor`` 命令实现
    """
    config_parser = add_subcommand_parser(
        subparsers,
        "config",
        help=tr("Create or migrate the configuration file"),
        description=tr(
            "Create or migrate the configuration file, either interactively or "
            "from built-in profiles for common deployment scenarios."
        ),
        hint_example="nasphotosync config init --help",
    )
    config_sub = config_parser.add_subparsers(dest="config_command")

    init_parser = add_subcommand_parser(
        config_sub,
        "init",
        help=tr("Create a config template"),
        description=tr(
            "Create a configuration template. Use --interactive for a guided setup "
            "or --profile to generate a template for a specific deployment scenario."
        ),
    )
    init_parser.add_argument(
        "--profile",
        choices=PROFILES,
        default=PROFILE_CLIENT_SFTP,
        help=tr(
            "Configuration profile: client-sftp (SSH/SFTP), client-local "
            "(local directory), client-webdav (WebDAV), nas-docker (container "
            "template; cannot use with --interactive)"
        ),
    )
    init_parser.add_argument(
        "--force",
        action="store_true",
        help=tr("Overwrite an existing configuration file"),
    )
    init_parser.add_argument(
        "--interactive",
        action="store_true",
        help=tr("Interactively fill required settings (or edit an existing config)"),
    )
    init_parser.set_defaults(func=cmd_config_init)

    migrate_parser = add_subcommand_parser(
        config_sub,
        "migrate",
        help=tr("Migrate a legacy configuration to v2"),
        description=tr(
            "Check and migrate a legacy configuration file to the current v2 "
            "format. Use --dry-run to preview without changing the file."
        ),
    )
    migrate_parser.add_argument(
        "--dry-run",
        action="store_true",
        help=tr("Only report whether migration is needed"),
    )
    migrate_parser.add_argument(
        "--write",
        action="store_true",
        help=tr("Write the migrated configuration (default)"),
    )
    migrate_parser.set_defaults(func=cmd_config_migrate)

    doctor_parser = add_subcommand_parser(
        subparsers,
        "doctor",
        help=tr("Run configuration and target preflight checks"),
        description=tr(
            "Run configuration, directory, permission, and target preflight checks "
            "to diagnose deployment problems. Use --offline to skip target access."
        ),
    )
    doctor_parser.add_argument("--json", action="store_true", help=tr("Emit JSON"))
    doctor_parser.add_argument(
        "--offline",
        action="store_true",
        help=tr("Only run local checks; do not contact the target"),
    )
    doctor_parser.set_defaults(func=cmd_doctor)
