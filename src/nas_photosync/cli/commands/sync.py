"""
sync / watch / inspect 命令
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Any

from nas_photosync.app.config import Config
from nas_photosync.app.logging import setup_logging
from nas_photosync.app.runner import run
from nas_photosync.app.services import (
    LockBusyError,
    list_candidate_mounts,
    operation_lock,
)
from nas_photosync.app.watch import watch_once
from nas_photosync.cli.output import _verdict_payload

logger = logging.getLogger(__name__)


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
        with operation_lock(config.lock_path, blocking=False):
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
                "已有 NAS PhotoSync 任务正在处理另一张卡，当前版本不支持多卡并发，"
                "已跳过本次插入: %s",
                args.device,
            )
            return 0
        logger.error("另一个 NAS PhotoSync 任务正在运行，当前版本不支持并发")
        return 1

    if result.exit_code != 0:
        logger.error("同步失败: %s", result.message or result.status.value)
    return result.exit_code


def cmd_watch(args: argparse.Namespace) -> int:
    """
    等待 SD 卡并同步一次

    该命令不在外层持有操作锁：空闲等待期间必须允许 ``status`` 等命令
    正常运行，锁只在真正同步时由 :func:`nas_photosync.app.watch.watch_once` 获取。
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


def cmd_inspect(args: argparse.Namespace) -> int:
    """
    只读诊断相机卡识别结果

    不扫描全部照片、不计算哈希、不访问 NAS、不写数据库。
    """
    try:
        # 保留配置加载校验：配置损坏时应返回 2，而不是继续诊断
        Config(args.config)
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
        paths = list_candidate_mounts()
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
