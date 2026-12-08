"""
命令行入口

提供同步、账本、重建、对账、审计、恢复和忽略等子命令。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import shutil
import sys
from collections.abc import Callable
from functools import wraps
from pathlib import Path
from typing import Any

from snapsync.app.config import Config
from snapsync.app.logging import setup_logging
from snapsync.app.runner import run
from snapsync.app.runtime import Runtime, build_runtime
from snapsync.core.events import (
    EVENT_FORGOTTEN,
    EVENT_IGNORED,
    LedgerEvent,
    utc_now_iso,
)
from snapsync.device.cardcheck import inspect_card
from snapsync.ledger.client import import_from_nas
from snapsync.platforms.cardid import identify_card
from snapsync.platforms.locking import LockBusyError, operation_lock
from snapsync.platforms.mounts import list_candidate_mounts
from snapsync.sync.watch import watch_once

logger = logging.getLogger(__name__)

CommandFunc = Callable[[argparse.Namespace], int]


def _locked(blocking: bool) -> Callable[[CommandFunc], CommandFunc]:
    """
    命令装饰器：在命令执行期间持有本地操作锁

    Args:
        blocking: 为 ``True`` 时等待其他操作结束；为 ``False`` 时
            遇到占用立即返回错误

    Returns:
        装饰器
    """

    def decorator(func: CommandFunc) -> CommandFunc:
        @wraps(func)
        def wrapper(args: argparse.Namespace) -> int:
            config = Config(args.config)
            try:
                with operation_lock(config, blocking=blocking):
                    return func(args)
            except LockBusyError as exc:
                logger.error("%s", exc)
                print(f"错误: {exc}")
                return 1

        return wrapper

    return decorator


def _ensure_known_host(runtime: Runtime) -> bool:
    """检查 known_hosts"""
    if runtime.ssh_config.check_known_host():
        return True
    print(
        "错误: known_hosts 中找不到 "
        f"[{runtime.ssh_config.host}]:{runtime.ssh_config.port} 的主机密钥。"
    )
    print(f"请先确认 NAS 主机密钥，并添加到 {runtime.ssh_config.known_hosts_path}")
    return False


def _print_status(runtime: Runtime) -> None:
    """打印状态"""
    counts = runtime.store.status_counts()
    print("账本缓存状态:")
    for key in (
        "total",
        "processed",
        "forgotten",
        "present",
        "missing",
        "unknown_presence",
    ):
        print(f"  {key}: {counts.get(key, 0)}")
    print(f"  段数量: {len(runtime.store.list_segments())}")

    recent = runtime.store.get_recent_photos(10)
    if recent:
        print("最近记录:")
        for row in recent:
            print(
                "  {event:<10} {time} {tz:<20} {name}".format(
                    event=row["last_event"],
                    time=row["taken_at"] or row["event_ts"],
                    tz=row["tz"] or "-",
                    name=row["name"] or "-",
                )
            )


def cmd_sync(args: argparse.Namespace) -> int:
    """
    执行同步（单卡）

    本阶段只支持单卡处理：操作锁被占用时立即退出，不排队。udev 模式把
    锁冲突视为良性跳过并返回 0；手动模式返回 1。
    """
    config = Config(args.config)
    if args.device and args.mount_point:
        logger.error("device 与 --mount-point 不能同时指定")
        return 2

    if args.udev:
        policy = "strict"
        mount_point = None
    elif args.mount_point:
        policy = "manual"
        mount_point = Path(args.mount_point).expanduser()
    elif args.device:
        policy = "balanced"
        mount_point = None
    else:
        policy = "strict"
        mount_point = None

    full_hash = bool(args.full_hash or args.no_fast_path)
    try:
        with operation_lock(config, blocking=False):
            result = run(
                device_name=args.device,
                mount_point=mount_point,
                config=config,
                policy=policy,
                udev_mode=bool(args.udev),
                full_hash=full_hash,
                verify_sample=args.verify_sample,
                dry_run=args.dry_run,
            )
    except LockBusyError:
        if args.udev:
            logger.warning(
                "已有 SnapSync 任务正在处理另一张卡，当前版本不支持多卡并发，"
                "已跳过本次插入: %s",
                args.device,
            )
            return 0
        logger.error("另一个 SnapSync 任务正在运行，当前版本不支持并发")
        return 1

    if result.exit_code != 0:
        logger.error("同步失败: %s", result.message or result.status.value)
    return result.exit_code


def cmd_watch(args: argparse.Namespace) -> int:
    """
    等待 SD 卡并同步一次

    该命令不在外层持有操作锁：空闲等待期间必须允许 ``status`` 等命令
    正常运行，锁只在真正同步时由 :func:`snapsync.sync.watch.watch_once` 获取。
    """
    try:
        config = Config(args.config)
        setup_logging(config)
    except Exception as exc:
        print(f"错误: 加载配置失败: {exc}")
        return 2

    mount_point = Path(args.mount_point).expanduser() if args.mount_point else None
    return watch_once(
        config,
        mount_point=mount_point,
        timeout=args.timeout,
        interval=args.interval,
        eject=False if args.no_eject else None,
        full_hash=bool(args.full_hash or args.no_fast_path),
        verify_sample=args.verify_sample,
        dry_run=args.dry_run,
    )


def _verdict_payload(path: Path, policy: str) -> dict[str, Any]:
    """构造 inspect 的 JSON 片段"""
    verdict = inspect_card(path, policy=policy, use_cache=False)
    card = identify_card(path)
    try:
        usage = shutil.disk_usage(path)
        total_bytes: int | None = usage.total
        free_bytes: int | None = usage.free
    except OSError:
        total_bytes = None
        free_bytes = None
    return {
        "mount_point": str(path),
        "policy": policy,
        "is_camera": verdict.is_camera,
        "reason": verdict.reason,
        "has_dcim": verdict.has_dcim,
        "dcf_dirs": list(verdict.dcf_dirs),
        "media_total": verdict.media_total,
        "jpg_count": verdict.jpg_count,
        "raw_count": verdict.raw_count,
        "raw_fallback": verdict.raw_fallback,
        "exif": (
            {
                "make": verdict.exif.make,
                "model": verdict.exif.model,
                "datetime_original": (
                    verdict.exif.datetime_original.isoformat()
                    if verdict.exif and verdict.exif.datetime_original
                    else None
                ),
            }
            if verdict.exif is not None
            else None
        ),
        "card_id": card.card_id,
        "card_id_source": card.source,
        "card_id_reliable": card.reliable,
        "total_bytes": total_bytes,
        "free_bytes": free_bytes,
    }


def cmd_inspect(args: argparse.Namespace) -> int:
    """
    只读诊断相机卡识别结果

    不扫描全部照片、不计算哈希、不访问 NAS、不写数据库。
    """
    try:
        config = Config(args.config)
    except Exception as exc:
        print(f"错误: 加载配置失败: {exc}")
        return 2

    if args.path:
        path = Path(args.path).expanduser()
        if not path.exists():
            print(f"错误: 路径不存在: {path}")
            return 2
        paths = [path]
    else:
        paths = list_candidate_mounts(config)
        if not paths:
            print("没有找到候选卷")
            return 1

    payloads: list[dict[str, Any]] = []
    any_camera = False
    for path in paths:
        strict = _verdict_payload(path, "strict")
        balanced = _verdict_payload(path, "balanced")
        manual = _verdict_payload(path, "manual")
        any_camera = any_camera or bool(balanced["is_camera"])
        item = {
            "mount_point": str(path),
            "strict": strict,
            "balanced": balanced,
            "manual": manual,
        }
        payloads.append(item)

        if not args.json:
            exif = balanced.get("exif") or {}
            print(f"卷: {path}")
            print(f"  DCIM: {'是' if balanced['has_dcim'] else '否'}")
            print(f"  DCF 目录: {', '.join(balanced['dcf_dirs']) or '-'}")
            print(
                "  媒体文件: {total} (jpg={jpg}, raw={raw})".format(
                    total=balanced["media_total"],
                    jpg=balanced["jpg_count"],
                    raw=balanced["raw_count"],
                )
            )
            print(
                "  EXIF: {make} / {model} / {dt}".format(
                    make=exif.get("make") or "-",
                    model=exif.get("model") or "-",
                    dt=exif.get("datetime_original") or "-",
                )
            )
            print(
                "  判定: strict={strict} balanced={balanced} manual={manual}".format(
                    strict="接受" if strict["is_camera"] else "拒绝",
                    balanced="接受" if balanced["is_camera"] else "拒绝",
                    manual="接受" if manual["is_camera"] else "拒绝",
                )
            )
            print(f"  原因: {balanced['reason']}")
            if args.verbose:
                print(f"  卡片标识: {balanced['card_id'] or '-'}")
            print()

    if args.json:
        print(json.dumps({"volumes": payloads}, ensure_ascii=False, indent=2))
    return 0 if any_camera else 1


@_locked(blocking=True)
def cmd_status(args: argparse.Namespace) -> int:
    """查看状态"""
    config = Config(args.config)
    setup_logging(config)
    with build_runtime(config) as runtime:
        if not _ensure_known_host(runtime):
            return 1
        runtime.ledger.flush_outbox()
        runtime.ledger.pull()
        _print_status(runtime)
    return 0


@_locked(blocking=True)
def cmd_ledger_pull(args: argparse.Namespace) -> int:
    """拉取账本"""
    config = Config(args.config)
    setup_logging(config)
    with build_runtime(config) as runtime:
        if not _ensure_known_host(runtime):
            return 1
        pushed = runtime.ledger.flush_outbox()
        fetched = runtime.ledger.pull(force=args.force)
        print(f"outbox 推送: {pushed} 段")
        print(f"远端拉取: {fetched} 段")
        _print_status(runtime)
    return 0


@_locked(blocking=True)
def cmd_ledger_import(args: argparse.Namespace) -> int:
    """从 NAS 已有照片生成账本"""
    config = Config(args.config)
    setup_logging(config)
    if not args.from_nas:
        print("当前只支持 --from-nas")
        return 2
    with build_runtime(config) as runtime:
        if not _ensure_known_host(runtime):
            return 1
        stats = import_from_nas(
            runtime.backend,
            runtime.ledger,
            runtime.store,
            str(config.nas["remote_path"]),
            config.timezone,
            runtime.host_id,
        )
        print(
            "迁移完成: "
            f"{stats['hashes']} 个哈希, "
            f"{stats['events']} 个事件, "
            f"{stats['segments']} 个段"
        )
        _print_status(runtime)
    return 0


def cmd_ledger_export(args: argparse.Namespace) -> int:
    """导出本地账本镜像"""
    config = Config(args.config)
    setup_logging(config)
    with build_runtime(config) as runtime:
        output = Path(args.out).expanduser()
        output.parent.mkdir(parents=True, exist_ok=True)
        count = 0
        with open(output, "w", encoding="utf-8") as target:
            for segment in sorted(runtime.paths.local_root.rglob("*.jsonl")):
                text = segment.read_text(encoding="utf-8")
                target.write(text)
                if not text.endswith("\n"):
                    target.write("\n")
                count += 1
        print(f"已导出 {count} 个段到 {output}")
    return 0


@_locked(blocking=True)
def cmd_rebuild(args: argparse.Namespace) -> int:
    """从本地账本镜像重建缓存"""
    config = Config(args.config)
    setup_logging(config)
    with build_runtime(config) as runtime:
        segments = runtime.store.rebuild_from_mirror(runtime.paths.local_root)
        if _ensure_known_host(runtime):
            try:
                fetched = runtime.ledger.pull(force=True)
                files = runtime.backend.list_files(str(config.nas["remote_path"]))
                runtime.store.mark_present({item.path for item in files})
                print(f"本地回放: {segments} 段，远端校验/补充: {fetched} 段")
            except Exception as exc:
                logger.error("远端校验失败: %s", exc)
                print(f"本地回放: {segments} 段（远端校验失败: {exc}）")
        else:
            print(f"本地回放: {segments} 段（远端未拉取）")
        _print_status(runtime)
    return 0


@_locked(blocking=True)
def cmd_reconcile(args: argparse.Namespace) -> int:
    """扫描 NAS 目录并更新 present 状态"""
    config = Config(args.config)
    setup_logging(config)
    with build_runtime(config) as runtime:
        if not _ensure_known_host(runtime):
            return 1
        runtime.ledger.pull()
        files = runtime.backend.list_files(str(config.nas["remote_path"]))
        names = {item.path for item in files}
        runtime.store.mark_present(names)
        counts = runtime.store.status_counts()
        print(
            f"对账完成: 发现 {len(names)} 个文件, "
            f"present={counts.get('present', 0)}, "
            f"missing={counts.get('missing', 0)}"
        )
        missing = runtime.store.get_missing()
        for row in missing[:20]:
            print(f"  missing: {row['name'] or row['src_name'] or row['hash']}")
        if len(missing) > 20:
            print(f"  ... 另有 {len(missing) - 20} 个")
    return 0


@_locked(blocking=True)
def cmd_audit(args: argparse.Namespace) -> int:
    """审计账本和照片内容"""
    config = Config(args.config)
    setup_logging(config)
    with build_runtime(config) as runtime:
        if not _ensure_known_host(runtime):
            return 1
        runtime.ledger.pull()
        print("账本段:")
        for segment in runtime.store.list_segments():
            print(f"  {segment['path']} ({segment['size']} bytes)")

        if not args.hash:
            _print_status(runtime)
            return 0

        photo_root = str(config.nas["remote_path"])
        print(f"计算 NAS 文件 SHA-256: {photo_root}")
        nice_value = config.audit.get("nice")
        ionice_value = config.audit.get("ionice_class")
        actual = runtime.backend.hash_files(
            photo_root,
            nice=int(nice_value) if nice_value is not None else None,
            ionice_class=(int(ionice_value) if ionice_value is not None else None),
        )

        locations = runtime.store.all_locations()
        known = {item["name"]: item["hash"] for item in locations}

        missing = [name for name in known if name not in actual]
        changed = [
            name
            for name, content_hash in known.items()
            if name in actual and actual[name] != content_hash
        ]
        unknown = [name for name in actual if name not in known]

        print(f"NAS 文件: {len(actual)}")
        print(f"账本位置: {len(known)}")
        print(f"缺失: {len(missing)}")
        for name in missing[:20]:
            print(f"  missing: {name}")
        print(f"内容变化: {len(changed)}")
        for name in changed[:20]:
            print(f"  changed: {name}")
        print(f"未登记: {len(unknown)}")
        for name in unknown[:20]:
            print(f"  unknown: {name}")

        if args.adopt and unknown:
            print("采纳未登记文件...")
            stats = import_from_nas(
                runtime.backend,
                runtime.ledger,
                runtime.store,
                photo_root,
                config.timezone,
                runtime.host_id,
            )
            print(f"采纳完成: {stats['events']} 个事件，{stats['segments']} 个段")
    return 0


@_locked(blocking=True)
def cmd_restore(args: argparse.Namespace) -> int:
    """恢复被忘记的哈希，允许重新上传"""
    config = Config(args.config)
    setup_logging(config)
    with build_runtime(config) as runtime:
        if args.missing:
            if not args.yes:
                print("恢复所有 missing 照片需要加 --yes 确认")
                return 2
            hashes = [row["hash"] for row in runtime.store.get_missing()]
        elif args.hash:
            hashes = [args.hash]
        else:
            print("请提供 hash 或使用 --missing")
            return 2

        events = []
        for content_hash in hashes:
            events.append(
                LedgerEvent(
                    event=EVENT_FORGOTTEN,
                    hash=content_hash,
                    rev=runtime.store.next_rev(content_hash),
                    host=runtime.host_id,
                    ts=utc_now_iso(),
                    note="manual-restore",
                )
            )
        if not events:
            print("没有需要恢复的记录")
            return 0
        runtime.ledger.append(events)
        print(f"已写入 {len(events)} 个 forgotten 事件")
    return 0


@_locked(blocking=True)
def cmd_ignore(args: argparse.Namespace) -> int:
    """忽略一个哈希或文件"""
    config = Config(args.config)
    setup_logging(config)
    with build_runtime(config) as runtime:
        content_hash = args.hash
        name = None
        size = None
        if args.path:
            path = Path(args.path).expanduser()
            digest = hashlib.sha256()
            with open(path, "rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            content_hash = digest.hexdigest()
            name = path.name
            size = path.stat().st_size

        if not content_hash:
            print("请提供 hash 或 --path")
            return 2

        event = LedgerEvent(
            event=EVENT_IGNORED,
            hash=content_hash,
            rev=runtime.store.next_rev(content_hash),
            host=runtime.host_id,
            ts=utc_now_iso(),
            name=name,
            size=size,
            note="manual-ignore",
        )
        runtime.ledger.append([event])
        print(f"已忽略: {content_hash}")
    return 0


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
        prog="snapsync",
        description="相机 SD 卡照片自动同步到 NAS",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="配置文件路径（默认 ~/.config/snapsync/config.yaml）",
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


def main(argv: list[str] | None = None) -> int:
    """CLI 入口"""
    args_list = list(sys.argv[1:] if argv is None else argv)

    parser = build_parser()
    args = parser.parse_args(args_list)

    if not hasattr(args, "func"):
        if args.command is None:
            # 没有子命令时默认 sync；把全局选项保留在 sync 之前
            args = parser.parse_args([*args_list, "sync"])
        else:
            parser.print_help()
            return 2

    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
