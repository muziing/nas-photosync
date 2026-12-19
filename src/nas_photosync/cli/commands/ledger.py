"""
账本维护命令

提供 status、ledger pull/import/export 和 rebuild 子命令。
"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

from nas_photosync.app.logging import setup_logging
from nas_photosync.app.runtime import build_runtime
from nas_photosync.app.services import (
    LedgerPushError,
    TargetError,
    import_from_nas,
)
from nas_photosync.cli.context import get_config
from nas_photosync.cli.decorators import _locked
from nas_photosync.cli.output import (
    _ensure_known_host,
    _host_key_error,
    _print_status,
)
from nas_photosync.core.fsutil import (
    atomic_writer,
    iter_regular_files,
    open_regular_file,
)
from nas_photosync.core.i18n import tr

logger = logging.getLogger(__name__)


@_locked(blocking=True)
def cmd_status(args: argparse.Namespace) -> int:
    """查看状态"""
    config = get_config(args)
    setup_logging(config)
    as_json = bool(getattr(args, "json", False))
    with build_runtime(config) as runtime:
        if as_json:
            if not runtime.backend.check_known_host():
                _print_status(runtime, as_json=True, error=_host_key_error(runtime))
                return 1
        elif not _ensure_known_host(runtime):
            return 1
        try:
            runtime.ledger.flush_outbox()
            runtime.ledger.pull()
        except Exception as exc:
            if not as_json:
                raise
            logger.error("Ledger pull failed: %s", exc)
            _print_status(runtime, as_json=True, error=str(exc))
            return 1
        _print_status(runtime, as_json=as_json)
    return 0


@_locked(blocking=True)
def cmd_ledger_pull(args: argparse.Namespace) -> int:
    """拉取账本"""
    config = get_config(args)
    setup_logging(config)
    with build_runtime(config) as runtime:
        if not _ensure_known_host(runtime):
            return 1
        pushed = runtime.ledger.flush_outbox()
        fetched = runtime.ledger.pull(force=args.force)
        print(tr("outbox push: %(n)d segments", n=pushed))
        print(tr("remote pull: %(n)d segments", n=fetched))
        _print_status(runtime)
    return 0


@_locked(blocking=True)
def cmd_ledger_import(args: argparse.Namespace) -> int:
    """从 NAS 已有照片生成账本"""
    config = get_config(args)
    setup_logging(config)
    if not args.from_nas:
        print(tr("Only --from-nas is supported"))
        return 2
    with build_runtime(config) as runtime:
        if not _ensure_known_host(runtime):
            return 1
        try:
            stats = import_from_nas(
                runtime.backend,
                runtime.ledger,
                runtime.store,
                str(config.photo_root),
                config.timezone,
                runtime.host_id,
            )
        except (LedgerPushError, TargetError, RuntimeError, ValueError, OSError) as exc:
            # 远程命令失败、流式下载/网络错误、JSON 输出异常或推送失败都
            # 属于可预期的运行失败，不能让堆栈直接暴露给用户；已写入
            # outbox 的段会由下次同步重试。
            print(tr("Import failed: %(error)s", error=exc))
            return 1
        print(
            tr(
                "Migration complete: %(hashes)d hashes, "
                "%(events)d events, %(segments)d segments",
                hashes=stats["hashes"],
                events=stats["events"],
                segments=stats["segments"],
            )
        )
        _print_status(runtime)
    return 0


def cmd_ledger_export(args: argparse.Namespace) -> int:
    """
    导出本地账本镜像

    逐行流式读取本地镜像段并写入随机临时文件，完成后 fsync 并原子替换到
    输出路径（权限 ``0o600``）；符号链接段会被跳过，输出路径若是符号链接只会
    替换链接本身而不会写穿目标。单段/总大小与行数上限统一由 SEC-10 处理。
    """
    config = get_config(args)
    setup_logging(config)
    with build_runtime(config) as runtime:
        output = Path(args.out).expanduser()
        segments = iter_regular_files(runtime.paths.local_root, ".jsonl")
        count = 0
        with atomic_writer(output, mode=0o600) as target:
            for segment in segments:
                fd = open_regular_file(
                    segment,
                    os.O_RDONLY,
                    enforce_mode=None,
                    purpose="ledger export segment",
                )
                try:
                    with os.fdopen(fd, "r", encoding="utf-8") as handle:
                        fd = -1
                        ends_with_newline = False
                        for line in handle:
                            target.write(line.encode("utf-8"))
                            ends_with_newline = line.endswith("\n")
                        if not ends_with_newline:
                            target.write(b"\n")
                finally:
                    if fd >= 0:
                        os.close(fd)
                count += 1
        print(tr("Exported %(n)d segments to %(path)s", n=count, path=output))
    return 0


@_locked(blocking=True)
def cmd_rebuild(args: argparse.Namespace) -> int:
    """从本地账本镜像重建缓存"""
    config = get_config(args)
    setup_logging(config)
    with build_runtime(config) as runtime:
        segments = runtime.store.rebuild_from_mirror(runtime.paths.local_root)
        if _ensure_known_host(runtime):
            try:
                fetched = runtime.ledger.pull(force=True)
                files = runtime.backend.list_files(config.photo_root)
                runtime.store.mark_present({item.path for item in files})
                print(
                    tr(
                        "Local replay: %(n)d segments, "
                        "remote verification/supplement: %(fetched)d segments",
                        n=segments,
                        fetched=fetched,
                    )
                )
            except Exception as exc:
                logger.error("Remote verification failed: %s", exc)
                print(
                    tr(
                        "Local replay: %(n)d segments "
                        "(remote verification failed: %(error)s)",
                        n=segments,
                        error=exc,
                    )
                )
        else:
            print(
                tr(
                    "Local replay: %(n)d segments (remote not pulled)",
                    n=segments,
                )
            )
        _print_status(runtime)
    return 0
