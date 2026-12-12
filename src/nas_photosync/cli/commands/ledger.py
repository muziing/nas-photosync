"""
账本维护命令

提供 status、ledger pull/import/export 和 rebuild 子命令。
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from nas_photosync.app.config import Config
from nas_photosync.app.logging import setup_logging
from nas_photosync.app.runtime import build_runtime
from nas_photosync.app.services import import_from_nas
from nas_photosync.cli.decorators import _locked
from nas_photosync.cli.output import _ensure_known_host, _print_status

logger = logging.getLogger(__name__)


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
