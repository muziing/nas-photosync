"""
命令行参数解析入口

组装顶层解析器并注入各业务域的命令实现；本地化规则、共享参数辅助与具体
子命令定义分别位于 ``argparse_localization.py``、``parser_common.py`` 和
``parsers/``，本模块不执行 I/O。
"""

from __future__ import annotations

import argparse

from nas_photosync.app.i18n import available_languages
from nas_photosync.cli.argparse_localization import (
    LocalizedArgumentParser,
    subparser_for_namespace,
)
from nas_photosync.cli.argparse_localization import (
    LocalizedHelpFormatter as _LocalizedHelpFormatter,
)
from nas_photosync.cli.argparse_localization import (
    localize_argument_error as _localize_argument_error,
)
from nas_photosync.cli.commands.config import (
    cmd_config_init,
    cmd_config_migrate,
)
from nas_photosync.cli.commands.doctor import cmd_doctor
from nas_photosync.cli.commands.feedback import cmd_feedback_test
from nas_photosync.cli.commands.ledger import (
    cmd_ledger_export,
    cmd_ledger_import,
    cmd_ledger_pull,
    cmd_rebuild,
    cmd_status,
)
from nas_photosync.cli.commands.maintenance import (
    cmd_audit,
    cmd_ignore,
    cmd_reconcile,
    cmd_restore,
)
from nas_photosync.cli.commands.preview import cmd_preview
from nas_photosync.cli.commands.sync import cmd_inspect, cmd_sync, cmd_watch
from nas_photosync.cli.commands.system import cmd_system
from nas_photosync.cli.commands.verify import cmd_verify_card
from nas_photosync.cli.parser_common import (
    add_fast_skip_options as _add_fast_skip_options,
)
from nas_photosync.cli.parser_common import help_footer, subcommand_help_epilog
from nas_photosync.cli.parser_common import (
    hide_subcommands as _hide_subcommands,
)
from nas_photosync.cli.parser_common import (
    parse_finite_float_argument as _parse_finite_float_argument,
)
from nas_photosync.cli.parser_common import (
    parse_interval_argument as _parse_interval_argument,
)
from nas_photosync.cli.parser_common import (
    parse_non_negative_int_argument as _parse_non_negative_int_argument,
)
from nas_photosync.cli.parser_common import (
    parse_timeout_argument as _parse_timeout_argument,
)
from nas_photosync.cli.parser_common import (
    subcommand_help_epilog as _subcommand_help_epilog,
)
from nas_photosync.cli.parsers.config import add_config_parsers
from nas_photosync.cli.parsers.ledger import add_ignore_parser, add_ledger_parsers
from nas_photosync.cli.parsers.sync import add_sync_parsers
from nas_photosync.cli.parsers.system import add_system_parsers
from nas_photosync.cli.program_info import license_notice, version_notice
from nas_photosync.core.i18n import tr

__all__ = [
    "_LocalizedArgumentParser",
    "_LocalizedHelpFormatter",
    "_add_fast_skip_options",
    "_hide_subcommands",
    "_localize_argument_error",
    "_parse_finite_float_argument",
    "_parse_interval_argument",
    "_parse_non_negative_int_argument",
    "_parse_timeout_argument",
    "_subcommand_help_epilog",
    "build_parser",
    "subparser_for_namespace",
]

# 兼容旧导入路径：历史测试和调用方可能从 cli.parser 导入本地化解析器
_LocalizedArgumentParser = LocalizedArgumentParser


def build_parser() -> argparse.ArgumentParser:
    """构建命令行解析器"""
    parser = _LocalizedArgumentParser(
        prog="nasphotosync",
        description=tr("Automatically sync photos from camera SD cards to a NAS"),
        epilog="\n\n".join(
            [
                " ".join(
                    [
                        tr(
                            "Running without a subcommand is equivalent to "
                            "nasphotosync sync."
                        ),
                        subcommand_help_epilog("nasphotosync sync --help"),
                    ]
                ),
                help_footer(),
            ]
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=version_notice(),
        help=tr("Show the program version and exit"),
    )
    parser.add_argument(
        "--license",
        action="version",
        version=license_notice(),
        help=tr("Show license and copyright information and exit"),
    )
    parser.add_argument(
        "--config",
        default=None,
        help=tr(
            "Configuration file path (default ~/.config/nas-photosync/config.yaml)"
        ),
    )
    parser.add_argument(
        "--lang",
        default="auto",
        choices=["auto", *available_languages()],
        help=tr(
            "Interface language: auto follows the system; "
            "en English; zh-Hans Simplified Chinese"
        ),
    )

    subparsers = parser.add_subparsers(dest="command")

    # 在 build_parser 调用时读取模块全局命令函数，兼容按旧路径 patch 命令实现
    add_sync_parsers(
        subparsers,
        cmd_sync=cmd_sync,
        cmd_watch=cmd_watch,
        cmd_preview=cmd_preview,
        cmd_feedback_test=cmd_feedback_test,
        cmd_inspect=cmd_inspect,
        cmd_verify_card=cmd_verify_card,
    )
    add_ledger_parsers(
        subparsers,
        cmd_status=cmd_status,
        cmd_ledger_pull=cmd_ledger_pull,
        cmd_ledger_import=cmd_ledger_import,
        cmd_ledger_export=cmd_ledger_export,
        cmd_rebuild=cmd_rebuild,
        cmd_reconcile=cmd_reconcile,
        cmd_audit=cmd_audit,
        cmd_restore=cmd_restore,
    )
    add_config_parsers(
        subparsers,
        cmd_config_init=cmd_config_init,
        cmd_config_migrate=cmd_config_migrate,
        cmd_doctor=cmd_doctor,
    )
    add_system_parsers(subparsers, cmd_system=cmd_system)
    add_ignore_parser(subparsers, cmd_ignore=cmd_ignore)

    return parser
