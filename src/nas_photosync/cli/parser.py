"""
命令行参数解析

只负责定义子命令和参数，不执行 I/O。
"""

from __future__ import annotations

import argparse
import math
from collections.abc import Iterable
from typing import Any

from nas_photosync.app.config_parsers import MAX_CONFIG_INT, MAX_DURATION_SECONDS
from nas_photosync.app.i18n import available_languages
from nas_photosync.cli.commands.config import (
    PROFILE_CLIENT_SFTP,
    PROFILES,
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
from nas_photosync.core.i18n import tr
from nas_photosync.core.preview import PREVIEW_DEFAULT_LIMIT
from nas_photosync.core.version import __version__


class _LocalizedHelpFormatter(argparse.HelpFormatter):
    """将 argparse 自动生成的用法前缀替换为当前语言的帮助格式器。"""

    def _format_usage(
        self,
        usage: str | None,
        actions: Iterable[Any],
        groups: Iterable[Any],
        prefix: str | None,
    ) -> str:
        """
        格式化用法行并翻译默认前缀

        Args:
            usage: 显式传入的用法文本
            actions: 解析器中的动作列表
            groups: 互斥参数组列表
            prefix: 用法前缀；为 ``None`` 时使用翻译后的默认值

        Returns:
            格式化后的用法文本
        """
        if prefix is None:
            prefix = tr("usage: ")
        return super()._format_usage(usage, actions, groups, prefix)


class _LocalizedArgumentParser(argparse.ArgumentParser):
    """翻译 argparse 自动生成的帮助项与分组标题的解析器。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """
        构造解析器并接管默认帮助参数

        Args:
            *args: 传给 ``argparse.ArgumentParser`` 的位置参数
            **kwargs: 传给 ``argparse.ArgumentParser`` 的关键字参数
        """
        add_help = bool(kwargs.pop("add_help", True))
        kwargs.setdefault("formatter_class", _LocalizedHelpFormatter)
        kwargs["add_help"] = False
        super().__init__(*args, **kwargs)
        self.add_help = add_help
        if add_help:
            self.add_argument(
                "-h",
                "--help",
                action="help",
                default=argparse.SUPPRESS,
                help=tr("show this help message and exit"),
            )
        self._positionals.title = tr("positional arguments")
        self._optionals.title = tr("options")


def _parse_finite_float_argument(
    text: str,
    *,
    name: str,
    minimum: float,
    exclusive: bool,
) -> float:
    """
    解析有限浮点 CLI 参数

    Args:
        text: 原始参数文本
        name: 参数名称，用于错误信息
        minimum: 允许的最小值
        exclusive: 为 ``True`` 时要求严格大于 ``minimum``

    Returns:
        校验通过的有限浮点数

    Raises:
        argparse.ArgumentTypeError: 不是数字、非有限、超出合理范围或小于最小值
    """
    try:
        value = float(text)
    except (TypeError, ValueError, OverflowError) as exc:
        raise argparse.ArgumentTypeError(f"{name} must be a number: {text!r}") from exc
    if not math.isfinite(value) or value > MAX_DURATION_SECONDS:
        raise argparse.ArgumentTypeError(
            f"{name} must be a finite number within range: {text!r}"
        )
    if value < minimum or (exclusive and value == minimum):
        comparator = ">" if exclusive else ">="
        raise argparse.ArgumentTypeError(
            f"{name} must be {comparator} {minimum:g}: {text!r}"
        )
    return value


def _parse_timeout_argument(text: str) -> float:
    """解析 ``--timeout``：非负有限秒数"""
    return _parse_finite_float_argument(
        text, name="--timeout", minimum=0.0, exclusive=False
    )


def _parse_interval_argument(text: str) -> float:
    """解析 ``--interval``：正有限秒数"""
    return _parse_finite_float_argument(
        text, name="--interval", minimum=0.0, exclusive=True
    )


def _parse_non_negative_int_argument(text: str) -> int:
    """
    解析非负整数 CLI 参数

    Args:
        text: 原始参数文本

    Returns:
        0 到 ``MAX_CONFIG_INT`` 之间的整数

    Raises:
        argparse.ArgumentTypeError: 不是整数、为负数或超大
    """
    try:
        value = int(text)
    except (TypeError, ValueError, OverflowError) as exc:
        raise argparse.ArgumentTypeError(
            f"expected a non-negative integer: {text!r}"
        ) from exc
    if value < 0 or value > MAX_CONFIG_INT:
        raise argparse.ArgumentTypeError(
            f"expected a non-negative integer within range: {text!r}"
        )
    return value


def _add_fast_skip_options(parser: argparse.ArgumentParser) -> None:
    """为 sync / watch 添加快速跳过相关参数"""
    parser.add_argument(
        "--full-hash",
        action="store_true",
        help=tr("Force a full SHA-256 for every photo"),
    )
    parser.add_argument(
        "--no-fast-path",
        action="store_true",
        help=tr("Disable fast skip for this run (same as --full-hash)"),
    )
    parser.add_argument(
        "--verify-sample",
        type=_parse_non_negative_int_argument,
        default=None,
        help=tr(
            "Number of photos to spot-check this run; 0 disables (default from config)"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=tr("Scan and classify only: no hashing, no upload, no manifest writes"),
    )


def _add_system_install_options(parser: argparse.ArgumentParser) -> None:
    """
    为 system install 子命令添加公共参数

    Args:
        parser: 目标子命令解析器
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


def build_parser() -> argparse.ArgumentParser:
    """构建命令行解析器"""
    parser = _LocalizedArgumentParser(
        prog="nasphotosync",
        description=tr("Automatically sync photos from camera SD cards to a NAS"),
        epilog=tr(
            "To see help for a specific subcommand, put --help after the "
            "subcommand, for example: nasphotosync sync --help"
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
        help=tr("Show the program version and exit"),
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

    sync_parser = subparsers.add_parser("sync", help=tr("Sync photos from an SD card"))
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
    _add_fast_skip_options(sync_parser)
    sync_parser.add_argument(
        "--json",
        action="store_true",
        help=tr("Emit JSON"),
    )
    sync_parser.set_defaults(func=cmd_sync)

    watch_parser = subparsers.add_parser(
        "watch",
        help=tr("Wait for an SD card and sync once"),
    )
    watch_parser.add_argument(
        "--timeout",
        type=_parse_timeout_argument,
        default=None,
        help=tr(
            "Seconds to wait for a valid card; 0 means no limit (default from config)"
        ),
    )
    watch_parser.add_argument(
        "--interval",
        type=_parse_interval_argument,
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
    _add_fast_skip_options(watch_parser)
    watch_parser.add_argument(
        "--config",
        default=argparse.SUPPRESS,
        help=tr(
            "Configuration file path; may appear before or after the watch subcommand"
        ),
    )
    watch_parser.set_defaults(func=cmd_watch)

    preview_parser = subparsers.add_parser(
        "preview",
        help=tr("Preview target paths locally without contacting the NAS (read-only)"),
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
        type=_parse_non_negative_int_argument,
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

    feedback_parser = subparsers.add_parser(
        "feedback-test",
        help=tr("Diagnose sound and desktop notifications locally"),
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

    inspect_parser = subparsers.add_parser(
        "inspect",
        help=tr("Diagnose camera card detection (read-only, no NAS access)"),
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

    verify_parser = subparsers.add_parser(
        "verify-card",
        help=tr("Verify that a camera card is safely backed up (read-only)"),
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

    status_parser = subparsers.add_parser("status", help=tr("Show ledger status"))
    status_parser.add_argument(
        "--json",
        action="store_true",
        help=tr("Emit JSON"),
    )
    status_parser.set_defaults(func=cmd_status)

    ledger_parser = subparsers.add_parser("ledger", help=tr("Ledger operations"))
    ledger_sub = ledger_parser.add_subparsers(dest="ledger_command")

    pull_parser = ledger_sub.add_parser("pull", help=tr("Pull the ledger"))
    pull_parser.add_argument(
        "--force",
        action="store_true",
        help=tr("Re-download every remote segment to repair the local mirror"),
    )
    pull_parser.set_defaults(func=cmd_ledger_pull)

    import_parser = ledger_sub.add_parser("import", help=tr("Import from the NAS"))
    import_parser.add_argument(
        "--from-nas",
        action="store_true",
        help=tr("Scan existing NAS photos and emit adopted events"),
    )
    import_parser.set_defaults(func=cmd_ledger_import)

    export_parser = ledger_sub.add_parser("export", help=tr("Export the local ledger"))
    export_parser.add_argument("--out", required=True, help=tr("Output file path"))
    export_parser.set_defaults(func=cmd_ledger_export)

    rebuild_parser = subparsers.add_parser(
        "rebuild", help=tr("Rebuild the cache from the local mirror")
    )
    rebuild_parser.set_defaults(func=cmd_rebuild)

    reconcile_parser = subparsers.add_parser(
        "reconcile", help=tr("Scan the NAS directory and update present")
    )
    reconcile_parser.set_defaults(func=cmd_reconcile)

    audit_parser = subparsers.add_parser("audit", help=tr("Audit the ledger"))
    audit_parser.add_argument(
        "--hash",
        action="store_true",
        help=tr("Compute SHA-256 on the NAS for a full verification"),
    )
    audit_parser.add_argument(
        "--adopt",
        action="store_true",
        help=tr("Adopt unregistered files on the NAS"),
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

    restore_parser = subparsers.add_parser(
        "restore", help=tr("Restore a forgotten hash")
    )
    restore_parser.add_argument("hash", nargs="?")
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

    config_parser = subparsers.add_parser(
        "config", help=tr("Create or migrate the configuration file")
    )
    config_sub = config_parser.add_subparsers(dest="config_command")

    init_parser = config_sub.add_parser("init", help=tr("Create a config template"))
    init_parser.add_argument(
        "--profile",
        choices=PROFILES,
        default=PROFILE_CLIENT_SFTP,
        help=tr("Configuration profile"),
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

    migrate_parser = config_sub.add_parser(
        "migrate", help=tr("Migrate a legacy configuration to v2")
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

    doctor_parser = subparsers.add_parser(
        "doctor", help=tr("Run configuration and target preflight checks")
    )
    doctor_parser.add_argument("--json", action="store_true", help=tr("Emit JSON"))
    doctor_parser.add_argument(
        "--offline",
        action="store_true",
        help=tr("Only run local checks; do not contact the target"),
    )
    doctor_parser.set_defaults(func=cmd_doctor)

    system_parser = subparsers.add_parser(
        "system",
        help=tr("Install or remove Linux udev/systemd integration"),
    )
    system_sub = system_parser.add_subparsers(dest="system_command")

    install_udev_parser = system_sub.add_parser(
        "install-udev",
        help=tr("Install the udev rule and trigger service"),
    )
    _add_system_install_options(install_udev_parser)
    install_udev_parser.add_argument(
        "--automount",
        action="store_true",
        help=tr("Automatically mount card partitions read-only and unmount after sync"),
    )

    uninstall_udev_parser = system_sub.add_parser(
        "uninstall-udev",
        help=tr("Remove the udev rule and trigger service"),
    )
    uninstall_udev_parser.add_argument(
        "--dry-run",
        action="store_true",
        help=tr("Only show what would be removed"),
    )
    uninstall_udev_parser.set_defaults(func=cmd_system)

    install_timers_parser = system_sub.add_parser(
        "install-timers",
        help=tr("Install and enable maintenance timers"),
    )
    _add_system_install_options(install_timers_parser)

    uninstall_timers_parser = system_sub.add_parser(
        "uninstall-timers",
        help=tr("Disable and remove maintenance timers"),
    )
    uninstall_timers_parser.add_argument(
        "--dry-run",
        action="store_true",
        help=tr("Only show what would be removed"),
    )
    uninstall_timers_parser.set_defaults(func=cmd_system)

    system_status_parser = system_sub.add_parser(
        "status",
        help=tr("Show installed system integration files"),
    )
    system_status_parser.add_argument(
        "--executable",
        default=None,
        help=tr("Path to the installed nasphotosync executable"),
    )
    system_status_parser.set_defaults(func=cmd_system)

    # 内部兼容/诊断入口：drop-in 使用安装到 /usr/libexec 的独立 helper
    udev_mount_parser = system_sub.add_parser(
        "udev-mount",
        help=argparse.SUPPRESS,
    )
    udev_mount_parser.add_argument("device")
    udev_mount_parser.set_defaults(func=cmd_system)

    udev_unmount_parser = system_sub.add_parser(
        "udev-unmount",
        help=argparse.SUPPRESS,
    )
    udev_unmount_parser.add_argument("device")
    udev_unmount_parser.set_defaults(func=cmd_system)

    ignore_parser = subparsers.add_parser("ignore", help=tr("Ignore a photo"))
    ignore_parser.add_argument("hash", nargs="?")
    ignore_parser.add_argument(
        "--path", help=tr("Hash a local file path and ignore it")
    )
    ignore_parser.set_defaults(func=cmd_ignore)

    return parser
