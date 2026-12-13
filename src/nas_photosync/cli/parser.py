"""
命令行参数解析

只负责定义子命令和参数，不执行 I/O。
"""

from __future__ import annotations

import argparse

from nas_photosync.app.i18n import available_languages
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
from nas_photosync.cli.commands.sync import cmd_inspect, cmd_sync, cmd_watch


def _add_fast_skip_options(parser: argparse.ArgumentParser) -> None:
    """为 sync / watch 添加快速跳过相关参数"""
    parser.add_argument(
        "--full-hash",
        action="store_true",
        help="强制对所有照片计算完整 SHA-256",
    )
    parser.add_argument(
        "--no-fast-path",
        action="store_true",
        help="本次禁用快速跳过（等价于 --full-hash）",
    )
    parser.add_argument(
        "--verify-sample",
        type=int,
        default=None,
        help="本次滚动校验数量，0 表示关闭（默认使用配置）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只扫描和分类，不哈希、不上传、不写清单",
    )


def build_parser() -> argparse.ArgumentParser:
    """构建命令行解析器"""
    parser = argparse.ArgumentParser(
        prog="nasphotosync",
        description="相机 SD 卡照片自动同步到 NAS",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="配置文件路径（默认 ~/.config/nas-photosync/config.yaml）",
    )
    parser.add_argument(
        "--lang",
        default="auto",
        choices=["auto", *available_languages()],
        help="界面语言：auto 跟随系统，en 英文，zh-Hans 简体中文",
    )

    subparsers = parser.add_subparsers(dest="command")

    sync_parser = subparsers.add_parser("sync", help="同步 SD 卡照片")
    sync_parser.add_argument("device", nargs="?", help="设备名称，如 sda1")
    sync_parser.add_argument(
        "--mount-point",
        default=None,
        help="显式指定挂载点，跳过卷枚举",
    )
    sync_parser.add_argument(
        "--udev",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    _add_fast_skip_options(sync_parser)
    sync_parser.set_defaults(func=cmd_sync)

    watch_parser = subparsers.add_parser(
        "watch",
        help="等待 SD 卡插入并同步一次",
    )
    watch_parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="等待有效卡的超时秒数，0 表示无限（默认使用配置）",
    )
    watch_parser.add_argument(
        "--interval",
        type=float,
        default=None,
        help="轮询间隔秒数（默认使用配置）",
    )
    watch_parser.add_argument(
        "--mount-point",
        default=None,
        help="只检查指定挂载点，如 /media/user/SD_CARD 或 E:\\",
    )
    watch_parser.add_argument(
        "--no-eject",
        action="store_true",
        help="本次运行不卸载 SD 卡（覆盖配置）",
    )
    _add_fast_skip_options(watch_parser)
    watch_parser.add_argument(
        "--config",
        default=argparse.SUPPRESS,
        help="配置文件路径，可放在 watch 子命令之前或之后",
    )
    watch_parser.set_defaults(func=cmd_watch)

    inspect_parser = subparsers.add_parser(
        "inspect",
        help="诊断相机卡识别结果（只读，不访问 NAS）",
    )
    inspect_parser.add_argument("path", nargs="?", help="挂载点或盘符")
    inspect_parser.add_argument(
        "--json",
        action="store_true",
        help="输出 JSON",
    )
    inspect_parser.add_argument(
        "--verbose",
        action="store_true",
        help="输出更多诊断信息",
    )
    inspect_parser.set_defaults(func=cmd_inspect)

    status_parser = subparsers.add_parser("status", help="查看账本状态")
    status_parser.set_defaults(func=cmd_status)

    ledger_parser = subparsers.add_parser("ledger", help="账本操作")
    ledger_sub = ledger_parser.add_subparsers(dest="ledger_command")

    pull_parser = ledger_sub.add_parser("pull", help="拉取账本")
    pull_parser.add_argument(
        "--force",
        action="store_true",
        help="重新下载所有远端段，修复本地镜像",
    )
    pull_parser.set_defaults(func=cmd_ledger_pull)

    import_parser = ledger_sub.add_parser("import", help="从 NAS 导入")
    import_parser.add_argument(
        "--from-nas",
        action="store_true",
        help="扫描 NAS 已有照片并生成 adopted 事件",
    )
    import_parser.set_defaults(func=cmd_ledger_import)

    export_parser = ledger_sub.add_parser("export", help="导出本地账本")
    export_parser.add_argument("--out", required=True, help="输出文件路径")
    export_parser.set_defaults(func=cmd_ledger_export)

    rebuild_parser = subparsers.add_parser("rebuild", help="从本地镜像重建缓存")
    rebuild_parser.set_defaults(func=cmd_rebuild)

    reconcile_parser = subparsers.add_parser(
        "reconcile", help="扫描 NAS 目录并更新 present"
    )
    reconcile_parser.set_defaults(func=cmd_reconcile)

    audit_parser = subparsers.add_parser("audit", help="审计账本")
    audit_parser.add_argument(
        "--hash",
        action="store_true",
        help="在 NAS 上计算 SHA-256 做全量校验",
    )
    audit_parser.add_argument(
        "--adopt",
        action="store_true",
        help="采纳 NAS 上未登记的文件",
    )
    audit_parser.set_defaults(func=cmd_audit)

    restore_parser = subparsers.add_parser("restore", help="恢复被忘记的哈希")
    restore_parser.add_argument("hash", nargs="?")
    restore_parser.add_argument(
        "--missing",
        action="store_true",
        help="恢复所有 present=0 的照片",
    )
    restore_parser.add_argument(
        "--yes",
        action="store_true",
        help="确认批量恢复",
    )
    restore_parser.set_defaults(func=cmd_restore)

    ignore_parser = subparsers.add_parser("ignore", help="忽略照片")
    ignore_parser.add_argument("hash", nargs="?")
    ignore_parser.add_argument("--path", help="按本地文件路径计算哈希并忽略")
    ignore_parser.set_defaults(func=cmd_ignore)

    return parser
