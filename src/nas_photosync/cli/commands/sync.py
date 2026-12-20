"""
sync / watch / inspect 命令
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Any

from nas_photosync.app.logging import setup_logging
from nas_photosync.app.runner import run
from nas_photosync.app.services import (
    LockBusyError,
    LockPathError,
    list_candidate_mounts,
    operation_lock,
)
from nas_photosync.app.watch import watch_once
from nas_photosync.app.watch_loop import watch_loop
from nas_photosync.cli.context import get_config
from nas_photosync.cli.output import (
    _lock_busy_payload,
    _print_json,
    _sync_payload,
    _verdict_payload,
)
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.i18n import tr
from nas_photosync.core.results import SyncResult, SyncStatus

logger = logging.getLogger(__name__)


def _verdict_label(is_camera: bool) -> str:
    """
    把识别结果转换为可翻译的标签

    Args:
        is_camera: 该策略是否把卷识别为相机卡

    Returns:
        已本地化的“接受/拒绝”文案
    """
    return tr("accepted") if is_camera else tr("rejected")


def cmd_sync(args: argparse.Namespace) -> int:
    """
    执行同步（单卡）

    本阶段只支持单卡处理：操作锁被占用时立即退出，不排队。udev 模式把
    锁冲突视为良性跳过并返回 0；手动模式返回 1。

    ``--json`` 时 stdout 只输出一个 JSON 对象；日志仍写 stderr 和日志文件，
    退出码与账本行为不受影响。
    """
    as_json = bool(getattr(args, "json", False))
    config = get_config(args)
    if args.device and args.mount_point:
        logger.error("device and --mount-point cannot be used together")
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
    except LockPathError as exc:
        logger.error("Cannot use local operation lock: %s", exc)
        if as_json:
            _print_json(
                _sync_payload(
                    SyncResult(
                        status=SyncStatus.ERROR,
                        message="Cannot use local operation lock",
                        detail=str(exc),
                        mount_point=mount_point,
                    )
                )
            )
        else:
            print(
                tr("Error: %(error)s", error=escape_control_characters(str(exc))),
                file=sys.stderr,
            )
        return 1
    except LockBusyError:
        if args.udev:
            detail = (
                "Another NAS PhotoSync job is processing a card; skipping this insert"
            )
            logger.warning(
                "Another NAS PhotoSync job is processing a card; multi-card "
                "concurrency is not supported, skipping this insert: %s",
                args.device,
            )
            exit_code = 0
        else:
            detail = (
                "Another NAS PhotoSync job is running; concurrency is not supported"
            )
            logger.error(
                "Another NAS PhotoSync job is running; concurrency is not supported"
            )
            exit_code = 1

        if as_json:
            _print_json(
                _lock_busy_payload(
                    mount_point=mount_point,
                    detail=detail,
                    exit_code=exit_code,
                )
            )
        return exit_code

    if result.exit_code != 0:
        logger.error("Sync failed: %s", result.message or result.status.value)
    if as_json:
        _print_json(_sync_payload(result))
    return result.exit_code


def cmd_watch(args: argparse.Namespace) -> int:
    """
    等待 SD 卡并同步一次

    该命令不在外层持有操作锁：空闲等待期间必须允许 ``status`` 等命令
    正常运行，锁只在真正同步时由 :func:`nas_photosync.app.watch.watch_once` 获取。
    """
    try:
        config = get_config(args)
        setup_logging(config)
    except Exception as exc:
        print(
            tr(
                "Error: failed to load configuration: %(error)s",
                error=escape_control_characters(str(exc)),
            )
        )
        return 2

    mount_point = Path(args.mount_point).expanduser() if args.mount_point else None
    common = {
        "mount_point": mount_point,
        "timeout": args.timeout,
        "interval": args.interval,
        "eject": False if args.no_eject else None,
        "full_hash": bool(args.full_hash or args.no_fast_path),
        "verify_sample": args.verify_sample,
        "dry_run": args.dry_run,
    }
    use_loop = bool(getattr(args, "loop", False)) or bool(
        config.watch.get("loop", False)
    )
    if use_loop:
        return watch_loop(config, **common)
    return watch_once(config, **common)


def cmd_inspect(args: argparse.Namespace) -> int:
    """
    只读诊断相机卡识别结果

    不扫描全部照片、不计算哈希、不访问 NAS、不写数据库。
    """
    try:
        # 保留配置加载校验：配置损坏时应返回 2，而不是继续诊断
        config = get_config(args)
    except Exception as exc:
        print(
            tr(
                "Error: failed to load configuration: %(error)s",
                error=escape_control_characters(str(exc)),
            )
        )
        return 2

    include_videos = config.include_videos
    if args.path:
        path = Path(args.path).expanduser()
        if not path.exists():
            print(
                tr(
                    "Error: path does not exist: %(path)s",
                    path=escape_control_characters(str(path)),
                )
            )
            return 2
        paths = [path]
    else:
        paths = list_candidate_mounts()
        if not paths:
            print(tr("No candidate volumes found"))
            return 1

    payloads: list[dict[str, Any]] = []
    any_camera = False
    for path in paths:
        strict = _verdict_payload(
            path,
            "strict",
            include_videos=include_videos,
        )
        balanced = _verdict_payload(
            path,
            "balanced",
            include_videos=include_videos,
        )
        manual = _verdict_payload(
            path,
            "manual",
            include_videos=include_videos,
        )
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
            print(
                tr(
                    "Volume: %(path)s",
                    path=escape_control_characters(str(path)),
                )
            )
            has_dcim = tr("yes") if balanced["has_dcim"] else tr("no")
            print(tr("  DCIM: %(value)s", value=has_dcim))
            dcf_dirs = ", ".join(
                escape_control_characters(str(name)) for name in balanced["dcf_dirs"]
            )
            print(
                tr(
                    "  DCF directories: %(dirs)s",
                    dirs=dcf_dirs or "-",
                )
            )
            print(
                tr(
                    "  Media files: %(total)d (jpg=%(jpg)d, raw=%(raw)d, "
                    "heif=%(heif)d, video=%(video)d)",
                    total=balanced["media_total"],
                    jpg=balanced["jpg_count"],
                    raw=balanced["raw_count"],
                    heif=balanced["heif_count"],
                    video=balanced["video_count"],
                )
            )
            if balanced["sidecar_count"]:
                print(
                    tr(
                        "  Sidecar files: %(count)d (not copied)",
                        count=balanced["sidecar_count"],
                    )
                )
            if not include_videos and balanced["video_count"]:
                print(tr("  Videos: disabled by media.include_videos"))
            print(
                "  EXIF: {make} / {model} / {dt}".format(
                    make=escape_control_characters(str(exif.get("make") or "-")),
                    model=escape_control_characters(str(exif.get("model") or "-")),
                    dt=escape_control_characters(
                        str(exif.get("datetime_original") or "-")
                    ),
                )
            )
            print(
                tr(
                    "  Verdict: strict=%(strict)s balanced=%(balanced)s "
                    "manual=%(manual)s",
                    strict=_verdict_label(bool(strict["is_camera"])),
                    balanced=_verdict_label(bool(balanced["is_camera"])),
                    manual=_verdict_label(bool(manual["is_camera"])),
                )
            )
            print(
                tr(
                    "  Reason: %(reason)s",
                    reason=escape_control_characters(str(balanced["reason"])),
                )
            )
            if args.verbose:
                print(
                    tr(
                        "  Card ID: %(card_id)s",
                        card_id=escape_control_characters(
                            str(balanced["card_id"] or "-")
                        ),
                    )
                )
            print()

    if args.json:
        _print_json({"volumes": payloads})
    return 0 if any_camera else 1
