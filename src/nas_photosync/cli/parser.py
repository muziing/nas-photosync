"""
命令行参数解析

只负责定义子命令和参数，不执行 I/O。
"""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Iterable
from typing import Any, NoReturn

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


def _localize_argument_error(message: str) -> str:
    """
    翻译 argparse 生成的参数错误文案

    Args:
        message: argparse 已格式化的英文错误信息

    Returns:
        当前语言下的错误信息；未匹配时原样返回
    """
    if message.startswith("unrecognized arguments: "):
        arguments = message.removeprefix("unrecognized arguments: ")
        return tr("unrecognized arguments: %(arguments)s", arguments=arguments)
    if message.startswith("the following arguments are required: "):
        arguments = message.removeprefix("the following arguments are required: ")
        return tr(
            "the following arguments are required: %(arguments)s",
            arguments=arguments,
        )
    one_of_prefix = "one of the arguments "
    one_of_suffix = " is required"
    if message.startswith(one_of_prefix) and message.endswith(one_of_suffix):
        arguments = message[len(one_of_prefix) : -len(one_of_suffix)]
        return tr(
            "one of the arguments %(arguments)s is required",
            arguments=arguments,
        )
    if message.startswith("argument "):
        argument_name, separator, detail = message.removeprefix("argument ").partition(
            ": "
        )
        if separator:
            return tr(
                "argument %(argument_name)s: %(message)s",
                argument_name=argument_name,
                message=_localize_argument_error(detail),
            )
    if message == "expected one argument":
        return tr("expected one argument")
    if message == "expected at most one argument":
        return tr("expected at most one argument")
    if message == "expected at least one argument":
        return tr("expected at least one argument")
    expected_prefix = "expected "
    expected_parts = message.removeprefix(expected_prefix).split(" ")
    if (
        message.startswith(expected_prefix)
        and len(expected_parts) == 2
        and expected_parts[0].isdigit()
        and expected_parts[1] in {"argument", "arguments"}
    ):
        count = expected_parts[0]
        if expected_parts[1] == "argument":
            return tr("expected %(count)s argument", count=count)
        return tr("expected %(count)s arguments", count=count)
    if message.startswith("not allowed with argument "):
        argument = message.removeprefix("not allowed with argument ")
        return tr("not allowed with argument %(argument)s", argument=argument)
    ambiguous_prefix = "ambiguous option: "
    if message.startswith(ambiguous_prefix):
        option, separator, matches = message.removeprefix(ambiguous_prefix).partition(
            " could match "
        )
        if separator:
            return tr(
                "ambiguous option: %(option)s could match %(matches)s",
                option=option,
                matches=matches,
            )
    if message.startswith("ignored explicit argument "):
        argument = message.removeprefix("ignored explicit argument ")
        return tr("ignored explicit argument %(argument)s", argument=argument)
    if message.startswith("unexpected option string: "):
        option = message.removeprefix("unexpected option string: ")
        return tr("unexpected option string: %(option)s", option=option)
    unknown_parser_prefix = "unknown parser "
    if message.startswith(unknown_parser_prefix):
        parser_name, separator, choices_part = message.removeprefix(
            unknown_parser_prefix
        ).partition(" (choices: ")
        if separator and choices_part.endswith(")"):
            return tr(
                "unknown parser %(parser_name)s (choices: %(choices)s)",
                parser_name=parser_name,
                choices=choices_part[:-1],
            )
    conflict_prefix = "conflicting option string: "
    if message.startswith(conflict_prefix):
        option = message.removeprefix(conflict_prefix)
        return tr("conflicting option string: %(option)s", option=option)
    conflicts_prefix = "conflicting option strings: "
    if message.startswith(conflicts_prefix):
        option = message.removeprefix(conflicts_prefix)
        return tr("conflicting option strings: %(option)s", option=option)
    if message.startswith("command '") and message.endswith("' is deprecated"):
        parser_name = message[len("command '") : -len("' is deprecated")]
        return tr(
            "command '%(parser_name)s' is deprecated",
            parser_name=parser_name,
        )
    if message.startswith("option '") and message.endswith("' is deprecated"):
        option = message[len("option '") : -len("' is deprecated")]
        return tr("option '%(option)s' is deprecated", option=option)
    if message.startswith("argument '") and message.endswith("' is deprecated"):
        argument_name = message[len("argument '") : -len("' is deprecated")]
        return tr(
            "argument '%(argument_name)s' is deprecated",
            argument_name=argument_name,
        )
    invalid_choice_prefix = "invalid choice: "
    invalid_choice_marker = " (choose from "
    if message.startswith(invalid_choice_prefix) and message.endswith(")"):
        body = message[len(invalid_choice_prefix) : -1]
        value, separator, choices = body.partition(invalid_choice_marker)
        if separator:
            value_core, maybe, closest = value.partition(", maybe you meant ")
            if maybe and closest.endswith("?"):
                return tr(
                    "invalid choice: %(value)s, maybe you meant %(closest)s? "
                    "(choose from %(choices)s)",
                    value=value_core,
                    closest=closest[:-1],
                    choices=choices,
                )
            return tr(
                "invalid choice: %(value)s (choose from %(choices)s)",
                value=value,
                choices=choices,
            )
    invalid_value_prefix = "invalid "
    invalid_value_marker = " value: "
    if message.startswith(invalid_value_prefix) and invalid_value_marker in message:
        type_name, separator, value = message.removeprefix(
            invalid_value_prefix
        ).partition(invalid_value_marker)
        if separator:
            return tr(
                "invalid %(type)s value: %(value)s",
                type=type_name,
                value=value,
            )
    if message.startswith('argument "-" with mode '):
        mode = message.removeprefix('argument "-" with mode ')
        return tr('argument "-" with mode %(mode)s', mode=mode)
    if message.startswith("can't open '") and "': " in message:
        filename, separator, error = message.removeprefix("can't open '").partition(
            "': "
        )
        if separator:
            return tr(
                "can't open '%(filename)s': %(error)s",
                filename=filename,
                error=error,
            )
    return message


def subparser_for_namespace(
    parser: argparse.ArgumentParser,
    namespace: argparse.Namespace,
) -> argparse.ArgumentParser:
    """
    定位当前参数实际进入的最深子命令解析器

    Args:
        parser: 根解析器或任意层级的解析器
        namespace: 已解析出的参数命名空间

    Returns:
        最深层已选中的子命令解析器；未选中子命令时返回当前解析器
    """
    current = parser
    while True:
        subparsers: Any = next(
            (
                action
                for action in current._actions
                if isinstance(action, argparse._SubParsersAction)
            ),
            None,
        )
        if subparsers is None:
            return current
        selected = getattr(namespace, subparsers.dest, None)
        if not isinstance(selected, str) or selected not in subparsers.choices:
            return current
        current = subparsers.choices[selected]


class _LocalizedArgumentParser(argparse.ArgumentParser):
    """翻译 argparse 自动生成的帮助项与错误文案的解析器。"""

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

    def parse_args(
        self,
        args: Iterable[str] | None = None,
        namespace: Any = None,
    ) -> Any:
        """
        解析参数并在最近的子命令层级报告未识别参数

        Args:
            args: 命令行参数序列；默认使用 ``sys.argv[1:]``
            namespace: 预填充的命名空间

        Returns:
            解析后的参数命名空间
        """
        parsed, remaining = self.parse_known_args(args, namespace)
        if remaining:
            selected = subparser_for_namespace(self, parsed)
            selected.error(f"unrecognized arguments: {' '.join(remaining)}")
        return parsed

    def error(self, message: str) -> NoReturn:
        """
        以当前语言输出用法和错误信息并退出

        Args:
            message: 原始错误信息
        """
        self.print_usage(sys.stderr)
        self.exit(
            2,
            tr(
                "%(prog)s: error: %(message)s\n",
                prog=self.prog,
                message=_localize_argument_error(message),
            ),
        )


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
        raise argparse.ArgumentTypeError(
            tr("%(name)s must be a number: %(text)s", name=name, text=repr(text))
        ) from exc
    if not math.isfinite(value) or value > MAX_DURATION_SECONDS:
        raise argparse.ArgumentTypeError(
            tr(
                "%(name)s must be a finite number within range: %(text)s",
                name=name,
                text=repr(text),
            )
        )
    if value < minimum or (exclusive and value == minimum):
        comparator = ">" if exclusive else ">="
        raise argparse.ArgumentTypeError(
            tr(
                "%(name)s must be %(comparator)s %(minimum)s: %(text)s",
                name=name,
                comparator=comparator,
                minimum=f"{minimum:g}",
                text=repr(text),
            )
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
            tr("expected a non-negative integer: %(text)s", text=repr(text))
        ) from exc
    if value < 0 or value > MAX_CONFIG_INT:
        raise argparse.ArgumentTypeError(
            tr(
                "expected a non-negative integer within range: %(text)s",
                text=repr(text),
            )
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
        help=tr(
            "Online read-only preview: read the latest NAS ledger and check "
            "target writability; no hashing, no upload, no manifest writes, and "
            "no NAS writes. Use preview for a fully offline preview."
        ),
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


def _subcommand_help_epilog(example: str) -> str:
    """
    构造提示如何查看子命令帮助的 epilog 文本

    Args:
        example: 该层级的子命令帮助示例命令

    Returns:
        当前语言下的帮助提示
    """
    return tr(
        "To see help for a specific subcommand, put --help after the "
        "subcommand, for example: %(example)s",
        example=example,
    )


def _hide_subcommands(subparsers: Any, hidden_names: set[str]) -> None:
    """
    从子命令的用法与列表中隐藏内部子命令

    Args:
        subparsers: ``argparse`` 子解析器动作
        hidden_names: 需要隐藏的子命令名称集合
    """
    visible_names = [name for name in subparsers.choices if name not in hidden_names]
    subparsers.metavar = "{" + ",".join(visible_names) + "}"
    subparsers._choices_actions = [
        action
        for action in subparsers._choices_actions
        if action.dest not in hidden_names
    ]


def build_parser() -> argparse.ArgumentParser:
    """构建命令行解析器"""
    parser = _LocalizedArgumentParser(
        prog="nasphotosync",
        description=tr("Automatically sync photos from camera SD cards to a NAS"),
        epilog=" ".join(
            [
                tr("Running without a subcommand is equivalent to nasphotosync sync."),
                _subcommand_help_epilog("nasphotosync sync --help"),
            ]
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

    sync_parser = subparsers.add_parser(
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
        description=tr(
            "Wait for a camera SD card, then sync it once. Use --loop to keep "
            "watching for the next card after each sync (NAS/container mode)."
        ),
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

    inspect_parser = subparsers.add_parser(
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

    verify_parser = subparsers.add_parser(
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

    status_parser = subparsers.add_parser(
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

    ledger_parser = subparsers.add_parser(
        "ledger",
        help=tr("Ledger operations"),
        description=tr(
            "Maintain the local ledger mirror and existing NAS photo records, "
            "including pulling, importing, and exporting ledger segments."
        ),
        epilog=_subcommand_help_epilog("nasphotosync ledger pull --help"),
    )
    ledger_sub = ledger_parser.add_subparsers(dest="ledger_command")

    pull_parser = ledger_sub.add_parser(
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

    import_parser = ledger_sub.add_parser(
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

    export_parser = ledger_sub.add_parser(
        "export",
        help=tr("Export the local ledger"),
        description=tr(
            "Merge and export the local ledger mirror to a single file for backup "
            "or analysis. The output file is written with 0600 permissions."
        ),
    )
    export_parser.add_argument("--out", required=True, help=tr("Output file path"))
    export_parser.set_defaults(func=cmd_ledger_export)

    rebuild_parser = subparsers.add_parser(
        "rebuild",
        help=tr("Rebuild the cache from the local mirror"),
        description=tr(
            "Rebuild the local SQLite cache by replaying the local ledger mirror, "
            "then try to pull and verify remote segments and refresh present status."
        ),
    )
    rebuild_parser.set_defaults(func=cmd_rebuild)

    reconcile_parser = subparsers.add_parser(
        "reconcile",
        help=tr("Scan the NAS directory and update present"),
        description=tr(
            "Scan the NAS photo directory and update local present/missing status "
            "without reading file contents. Suitable for scheduled daily runs."
        ),
    )
    reconcile_parser.set_defaults(func=cmd_reconcile)

    audit_parser = subparsers.add_parser(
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

    restore_parser = subparsers.add_parser(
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

    config_parser = subparsers.add_parser(
        "config",
        help=tr("Create or migrate the configuration file"),
        description=tr(
            "Create or migrate the configuration file, either interactively or "
            "from built-in profiles for common deployment scenarios."
        ),
        epilog=_subcommand_help_epilog("nasphotosync config init --help"),
    )
    config_sub = config_parser.add_subparsers(dest="config_command")

    init_parser = config_sub.add_parser(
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

    migrate_parser = config_sub.add_parser(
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

    doctor_parser = subparsers.add_parser(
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

    system_parser = subparsers.add_parser(
        "system",
        help=tr("Install or remove Linux udev/systemd integration"),
        description=tr(
            "Manage Linux udev rules, trigger services, and maintenance timers for "
            "automatic card detection and scheduled ledger upkeep."
        ),
        epilog=_subcommand_help_epilog("nasphotosync system status --help"),
    )
    system_sub = system_parser.add_subparsers(dest="system_command")

    install_udev_parser = system_sub.add_parser(
        "install-udev",
        help=tr("Install the udev rule and trigger service"),
        description=tr(
            "Install the udev rule and trigger service, optionally with --automount "
            "for read-only automatic mounting and unmounting after sync."
        ),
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

    install_timers_parser = system_sub.add_parser(
        "install-timers",
        help=tr("Install and enable maintenance timers"),
        description=tr(
            "Install and enable systemd timers for daily reconciliation and weekly "
            "ledger auditing."
        ),
    )
    _add_system_install_options(install_timers_parser)

    uninstall_timers_parser = system_sub.add_parser(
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

    system_status_parser = system_sub.add_parser(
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
    udev_mount_parser = system_sub.add_parser(
        "udev-mount",
        help=argparse.SUPPRESS,
        description=tr(
            "Internal helper used by the automount service to mount a card "
            "partition read-only before sync. Not intended for direct use."
        ),
    )
    udev_mount_parser.add_argument("device", help=tr("Device name, for example sdb1"))
    udev_mount_parser.set_defaults(func=cmd_system)

    udev_unmount_parser = system_sub.add_parser(
        "udev-unmount",
        help=argparse.SUPPRESS,
        description=tr(
            "Internal helper used by the automount service to clean up mounts "
            "after sync. Not intended for direct use."
        ),
    )
    udev_unmount_parser.add_argument("device", help=tr("Device name, for example sdb1"))
    udev_unmount_parser.set_defaults(func=cmd_system)
    _hide_subcommands(system_sub, {"udev-mount", "udev-unmount"})

    ignore_parser = subparsers.add_parser(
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

    return parser
