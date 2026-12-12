"""
维护命令

提供 reconcile、audit、restore 和 ignore 子命令。
"""

from __future__ import annotations

import argparse
import hashlib
import logging
from pathlib import Path

from nas_photosync.app.config import Config
from nas_photosync.app.logging import setup_logging
from nas_photosync.app.runtime import build_runtime
from nas_photosync.app.services import import_from_nas
from nas_photosync.cli.decorators import _locked
from nas_photosync.cli.output import _ensure_known_host, _print_status
from nas_photosync.core.events import (
    EVENT_FORGOTTEN,
    EVENT_IGNORED,
    LedgerEvent,
    utc_now_iso,
)

logger = logging.getLogger(__name__)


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
