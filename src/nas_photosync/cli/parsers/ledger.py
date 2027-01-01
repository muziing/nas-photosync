"""
账本与维护子命令参数注册

负责 ``status``、``ledger`` 子命令、``rebuild``、``reconcile``、``audit``、
``restore`` 与 ``ignore`` 的参数定义；只构造解析器，不执行命令或 I/O。
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

from nas_photosync.cli.parser_common import add_subcommand_parser
from nas_photosync.core.i18n import tr

CommandFunc = Callable[[argparse.Namespace], int]


def add_ledger_parsers(
    subparsers: Any,
    *,
    cmd_status: CommandFunc,
    cmd_ledger_pull: CommandFunc,
    cmd_ledger_import: CommandFunc,
    cmd_ledger_export: CommandFunc,
    cmd_rebuild: CommandFunc,
    cmd_reconcile: CommandFunc,
    cmd_audit: CommandFunc,
    cmd_restore: CommandFunc,
) -> None:
    """
    注册账本与维护相关子命令

    Args:
        subparsers: 根解析器的子解析器动作
        cmd_status: ``status`` 命令实现
        cmd_ledger_pull: ``ledger pull`` 命令实现
        cmd_ledger_import: ``ledger import`` 命令实现
        cmd_ledger_export: ``ledger export`` 命令实现
        cmd_rebuild: ``rebuild`` 命令实现
        cmd_reconcile: ``reconcile`` 命令实现
        cmd_audit: ``audit`` 命令实现
        cmd_restore: ``restore`` 命令实现
    """
    status_parser = add_subcommand_parser(
        subparsers,
        "status",
        help=tr("Show ledger status"),
        description=tr(
            "Push pending local ledger events, pull the NAS ledger, and show "
            "processed, present, missing, and recent record counts."
        ),
    )
    status_parser.add_argument(
        "--json",
        action="store_true",
        help=tr("Emit JSON"),
    )
    status_parser.set_defaults(func=cmd_status)

    ledger_parser = add_subcommand_parser(
        subparsers,
        "ledger",
        help=tr("Ledger operations"),
        description=tr(
            "Maintain the local ledger mirror and existing NAS photo records, "
            "including pulling, importing, and exporting ledger segments."
        ),
        hint_example="nasphotosync ledger pull --help",
    )
    ledger_sub = ledger_parser.add_subparsers(dest="ledger_command")

    pull_parser = add_subcommand_parser(
        ledger_sub,
        "pull",
        help=tr("Pull the ledger"),
        description=tr(
            "Pull ledger segments from the NAS into the local mirror and push "
            "pending local outbox events. Use --force to re-download every remote "
            "segment."
        ),
    )
    pull_parser.add_argument(
        "--force",
        action="store_true",
        help=tr("Re-download every remote segment to repair the local mirror"),
    )
    pull_parser.set_defaults(func=cmd_ledger_pull)

    import_parser = add_subcommand_parser(
        ledger_sub,
        "import",
        help=tr("Import from the NAS"),
        description=tr(
            "Scan existing photos on the NAS and record them in the ledger as "
            "adopted events. Use --from-nas when taking over an existing photo "
            "directory for the first time."
        ),
    )
    import_parser.add_argument(
        "--from-nas",
        action="store_true",
        required=True,
        help=tr(
            "Scan existing NAS photos and emit adopted events "
            "(currently required; the only supported mode)"
        ),
    )
    import_parser.set_defaults(func=cmd_ledger_import)

    export_parser = add_subcommand_parser(
        ledger_sub,
        "export",
        help=tr("Export the local ledger"),
        description=tr(
            "Merge and export the local ledger mirror to a single file for backup "
            "or analysis. The output file is written with 0600 permissions."
        ),
    )
    export_parser.add_argument("--out", required=True, help=tr("Output file path"))
    export_parser.set_defaults(func=cmd_ledger_export)

    rebuild_parser = add_subcommand_parser(
        subparsers,
        "rebuild",
        help=tr("Rebuild the cache from the local mirror"),
        description=tr(
            "Rebuild the local SQLite cache by replaying the local ledger mirror, "
            "then try to pull and verify remote segments and refresh present status."
        ),
    )
    rebuild_parser.set_defaults(func=cmd_rebuild)

    reconcile_parser = add_subcommand_parser(
        subparsers,
        "reconcile",
        help=tr("Scan the NAS directory and update present"),
        description=tr(
            "Scan the NAS photo directory and update local present/missing status "
            "without reading file contents. Suitable for scheduled daily runs."
        ),
    )
    reconcile_parser.set_defaults(func=cmd_reconcile)

    audit_parser = add_subcommand_parser(
        subparsers,
        "audit",
        help=tr("Audit the ledger"),
        description=tr(
            "Audit ledger and NAS file consistency. Use --hash to verify remote "
            "SHA-256 values and --adopt together with --hash to add filtered "
            "unregistered NAS files to the ledger."
        ),
    )
    audit_parser.add_argument(
        "--hash",
        action="store_true",
        help=tr("Compute SHA-256 on the NAS for a full verification"),
    )
    audit_parser.add_argument(
        "--adopt",
        action="store_true",
        help=tr("Adopt unregistered files on the NAS (requires --hash)"),
    )
    audit_parser.add_argument(
        "--media",
        choices=("all", "photos", "videos"),
        default="all",
        help=tr("Limit the audit to photos, videos, or all media"),
    )
    audit_parser.add_argument(
        "--since",
        help=tr("Only audit files modified on or after this date"),
    )
    audit_parser.add_argument(
        "--max-size",
        help=tr("Skip files larger than this size, for example 4G"),
    )
    audit_parser.set_defaults(func=cmd_audit)

    restore_parser = add_subcommand_parser(
        subparsers,
        "restore",
        help=tr("Restore a forgotten hash"),
        description=tr(
            "Mark a forgotten hash, or all photos with present=0 using --missing, "
            "as restorable so the next sync may upload them again."
        ),
    )
    restore_parser.add_argument(
        "hash",
        nargs="?",
        help=tr(
            "SHA-256 hash to restore; omit and use --missing for all missing photos"
        ),
    )
    restore_parser.add_argument(
        "--missing",
        action="store_true",
        help=tr("Restore every photo with present=0"),
    )
    restore_parser.add_argument(
        "--yes",
        action="store_true",
        help=tr("Confirm a batch restore"),
    )
    restore_parser.set_defaults(func=cmd_restore)


def add_ignore_parser(
    subparsers: Any,
    *,
    cmd_ignore: CommandFunc,
) -> None:
    """
    注册 ``ignore`` 子命令

    单独暴露以保持顶层子命令列表顺序与用户文档一致。

    Args:
        subparsers: 根解析器的子解析器动作
        cmd_ignore: ``ignore`` 命令实现
    """
    ignore_parser = add_subcommand_parser(
        subparsers,
        "ignore",
        help=tr("Ignore a photo"),
        description=tr(
            "Add a photo hash, or a local file passed with --path, to the ignore "
            "list so it will not be uploaded again. Existing photos are not deleted."
        ),
    )
    ignore_parser.add_argument(
        "hash",
        nargs="?",
        help=tr(
            "SHA-256 hash to ignore; or use --path to hash and ignore a local file"
        ),
    )
    ignore_parser.add_argument(
        "--path", help=tr("Hash a local file path and ignore it")
    )
    ignore_parser.set_defaults(func=cmd_ignore)
