"""
同步与只读诊断子命令参数注册

负责 ``sync``、``watch``、``preview``、``feedback-test``、``inspect`` 与
``verify-card`` 的参数定义；只构造解析器，不执行命令或 I/O。
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

from nas_photosync.cli.parser_common import (
    add_fast_skip_options,
    add_subcommand_parser,
    parse_interval_argument,
    parse_non_negative_int_argument,
    parse_timeout_argument,
)
from nas_photosync.core.i18n import tr
from nas_photosync.core.preview import PREVIEW_DEFAULT_LIMIT

CommandFunc = Callable[[argparse.Namespace], int]


def add_sync_parsers(
    subparsers: Any,
    *,
    cmd_sync: CommandFunc,
    cmd_watch: CommandFunc,
    cmd_preview: CommandFunc,
    cmd_feedback_test: CommandFunc,
    cmd_inspect: CommandFunc,
    cmd_verify_card: CommandFunc,
) -> None:
    """
    注册同步与只读诊断相关子命令

    Args:
        subparsers: 根解析器的子解析器动作
        cmd_sync: ``sync`` 命令实现
        cmd_watch: ``watch`` 命令实现
        cmd_preview: ``preview`` 命令实现
        cmd_feedback_test: ``feedback-test`` 命令实现
        cmd_inspect: ``inspect`` 命令实现
        cmd_verify_card: ``verify-card`` 命令实现
    """
    sync_parser = add_subcommand_parser(
        subparsers,
        "sync",
        help=tr("Sync photos from an SD card"),
        description=tr(
            "Scan a camera SD card and upload new photos and videos to the "
            "configured NAS target. Run once for a single card; without a device "
            "it enumerates candidate volumes automatically."
        ),
    )
    sync_parser.add_argument(
        "device", nargs="?", help=tr("Device name, for example sda1")
    )
    sync_parser.add_argument(
        "--mount-point",
        default=None,
        help=tr("Use this mount point and skip volume enumeration"),
    )
    sync_parser.add_argument(
        "--udev",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    add_fast_skip_options(sync_parser)
    sync_parser.add_argument(
        "--json",
        action="store_true",
        help=tr("Emit JSON"),
    )
    sync_parser.set_defaults(func=cmd_sync)

    watch_parser = add_subcommand_parser(
        subparsers,
        "watch",
        help=tr("Wait for an SD card and sync once"),
        description=tr(
            "Wait for a camera SD card, then sync it once. Use --loop to keep "
            "watching for the next card after each sync (NAS/container mode)."
        ),
    )
    watch_parser.add_argument(
        "--timeout",
        type=parse_timeout_argument,
        default=None,
        help=tr(
            "Seconds to wait for a valid card; 0 means no limit (default from config)"
        ),
    )
    watch_parser.add_argument(
        "--interval",
        type=parse_interval_argument,
        default=None,
        help=tr("Polling interval in seconds (default from config)"),
    )
    watch_parser.add_argument(
        "--mount-point",
        default=None,
        help=tr("Only check this mount point, for example /media/user/SD_CARD or E:\\"),
    )
    watch_parser.add_argument(
        "--no-eject",
        action="store_true",
        help=tr("Do not eject the SD card this run (overrides config)"),
    )
    watch_parser.add_argument(
        "--loop",
        action="store_true",
        help=tr("Keep waiting for cards after each sync (container/NAS mode)"),
    )
    add_fast_skip_options(watch_parser)
    watch_parser.add_argument(
        "--config",
        default=argparse.SUPPRESS,
        help=tr(
            "Configuration file path; may appear before or after the watch subcommand"
        ),
    )
    watch_parser.set_defaults(func=cmd_watch)

    preview_parser = add_subcommand_parser(
        subparsers,
        "preview",
        help=tr("Preview target paths locally without contacting the NAS (read-only)"),
        description=tr(
            "Preview candidate photos, target paths, and skip reasons completely "
            "offline. Read-only: no NAS access, no hashing, and no state writes."
        ),
    )
    preview_parser.add_argument(
        "device", nargs="?", help=tr("Device name, for example sda1")
    )
    preview_parser.add_argument(
        "--mount-point",
        default=None,
        help=tr("Use this mount point and skip volume enumeration"),
    )
    preview_parser.add_argument(
        "--full-hash",
        action="store_true",
        help=tr("Treat every photo as a candidate for preview (no hashing)"),
    )
    preview_parser.add_argument(
        "--no-fast-path",
        action="store_true",
        help=tr("Same as --full-hash for preview (no hashing)"),
    )
    preview_parser.add_argument(
        "--limit",
        type=parse_non_negative_int_argument,
        default=PREVIEW_DEFAULT_LIMIT,
        help=tr(
            "Maximum number of candidate entries to show in human-readable "
            "output; 0 shows only the summary (default: 100)"
        ),
    )
    preview_parser.add_argument(
        "--verbose",
        action="store_true",
        help=tr("Show classification reason statistics in human-readable output"),
    )
    preview_parser.add_argument("--json", action="store_true", help=tr("Emit JSON"))
    preview_parser.set_defaults(func=cmd_preview)

    feedback_parser = add_subcommand_parser(
        subparsers,
        "feedback-test",
        help=tr("Diagnose sound and desktop notifications locally"),
        description=tr(
            "Diagnose sound and desktop notification backends locally without "
            "accessing the NAS, scanning cards, or running a sync."
        ),
    )
    feedback_parser.add_argument(
        "--sound",
        action="store_true",
        help=tr("Test only the sound channel"),
    )
    feedback_parser.add_argument(
        "--notification",
        action="store_true",
        help=tr("Test only the desktop notification channel"),
    )
    feedback_parser.add_argument(
        "--check-only",
        action="store_true",
        help=tr(
            "Check configuration and backend availability without playing, "
            "sending, or generating WAV cache"
        ),
    )
    feedback_parser.add_argument(
        "--json",
        action="store_true",
        help=tr("Emit JSON"),
    )
    feedback_parser.set_defaults(func=cmd_feedback_test)

    inspect_parser = add_subcommand_parser(
        subparsers,
        "inspect",
        help=tr("Diagnose camera card detection (read-only, no NAS access)"),
        description=tr(
            "Show camera card detection results, candidate volumes, and rejection "
            "reasons for troubleshooting. Read-only and no NAS access."
        ),
    )
    inspect_parser.add_argument(
        "path", nargs="?", help=tr("Mount point or drive letter")
    )
    inspect_parser.add_argument(
        "--json",
        action="store_true",
        help=tr("Emit JSON"),
    )
    inspect_parser.add_argument(
        "--verbose",
        action="store_true",
        help=tr("Emit more diagnostic details"),
    )
    inspect_parser.set_defaults(func=cmd_inspect)

    verify_parser = add_subcommand_parser(
        subparsers,
        "verify-card",
        help=tr("Verify that a camera card is safely backed up (read-only)"),
        description=tr(
            "Verify that supported media on a camera card is safely backed up on "
            "the NAS before formatting. Read-only: never writes, deletes, or ejects."
        ),
    )
    verify_parser.add_argument(
        "path",
        nargs="?",
        help=tr("Mount point or drive letter; omit to detect one camera card"),
    )
    verify_parser.add_argument(
        "--quick",
        action="store_true",
        help=tr("Use the local manifest only; never returns safe"),
    )
    verify_parser.add_argument(
        "--offline",
        action="store_true",
        help=tr("Use the local ledger cache; do not contact the NAS"),
    )
    verify_parser.add_argument(
        "--strict-ignored",
        action="store_true",
        help=tr("Treat explicitly ignored files as not backed up"),
    )
    verify_parser.add_argument("--json", action="store_true", help=tr("Emit JSON"))
    verify_parser.add_argument(
        "--verbose",
        action="store_true",
        help=tr("List every issue in human-readable output"),
    )
    verify_parser.set_defaults(func=cmd_verify_card)
