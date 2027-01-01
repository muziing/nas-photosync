"""
维护命令

提供 reconcile、audit、restore 和 ignore 子命令。
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import math
import posixpath
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

from nas_photosync.app.logging import setup_logging
from nas_photosync.app.runtime import build_runtime
from nas_photosync.app.services import (
    LedgerPushError,
    TargetError,
    adopt_unknown_from_nas,
    backend_supports_remote_shell,
    scan_and_adopt_unknown,
)
from nas_photosync.cli.context import get_config
from nas_photosync.cli.decorators import _locked
from nas_photosync.cli.output import _ensure_known_host, _print_status
from nas_photosync.core.events import (
    EVENT_FORGOTTEN,
    EVENT_IGNORED,
    LedgerEvent,
    RevisionLimitError,
    utc_now_iso,
)
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.i18n import tr
from nas_photosync.core.media import extension_of, extensions_for_media

logger = logging.getLogger(__name__)

# 审计 --max-size 支持 4G / 512M / 1024K 等写法
_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmgt]?)i?b?\s*$", re.IGNORECASE)
_SIZE_UNITS = {
    "": 1,
    "k": 1024,
    "m": 1024**2,
    "g": 1024**3,
    "t": 1024**4,
}

# 文件大小参数上限（字节），避免浮点溢出或超出文件系统可表示范围
_MAX_SIZE_BYTES = 2**63 - 1


def _parse_size(text: str) -> int:
    """
    解析人类可读的文件大小

    Args:
        text: 例如 ``4096``、``512M``、``4G``

    Returns:
        字节数

    Raises:
        ValueError: 格式不支持、结果不是正数或超出合理范围
    """
    match = _SIZE_RE.match(text)
    if match is None:
        raise ValueError(f"invalid size: {text!r}")
    number = float(match.group(1))
    multiplier = _SIZE_UNITS[match.group(2).lower()]
    if not math.isfinite(number):
        raise ValueError(f"size is too large: {text!r}")
    scaled = number * multiplier
    if not math.isfinite(scaled) or scaled > _MAX_SIZE_BYTES:
        raise ValueError(f"size is too large: {text!r}")
    value = int(scaled)
    if value <= 0:
        raise ValueError(f"size must be positive: {text!r}")
    return value


def _parse_optional_int(
    value: object,
    *,
    name: str,
    minimum: int,
    maximum: int,
) -> int | None:
    """
    解析可选整数配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于日志
        minimum: 允许的最小值
        maximum: 允许的最大值

    Returns:
        合法整数；未配置返回 ``None``，非法类型或越界时告警并返回 ``None``
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        logger.warning(
            "%s must be an integer between %s and %s: %r; ignoring",
            name,
            minimum,
            maximum,
            value,
        )
        return None
    if not minimum <= value <= maximum:
        logger.warning(
            "%s must be between %s and %s: %s; ignoring",
            name,
            minimum,
            maximum,
            value,
        )
        return None
    return value


def _parse_since(text: str) -> float:
    """
    解析审计起始时间

    Args:
        text: ``YYYY-MM-DD`` 或 ISO8601 时间；无时区时按 UTC 解释

    Returns:
        Unix 时间戳

    Raises:
        ValueError: 无法解析
    """
    try:
        parsed = datetime.fromisoformat(text.strip())
    except ValueError as exc:
        raise ValueError(f"invalid date: {text!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _known_location_timestamp(item: dict[str, object]) -> float | None:
    """
    读取账本位置的拍摄/事件时间戳

    优先使用 ``captured_at_utc``；缺失时尝试从重命名文件名前部解析
    ``YYYYMMDD_HHMMSS``；最后回退 ``event_ts``。

    Args:
        item: ``audit_locations`` 返回的记录

    Returns:
        Unix 时间戳；无法判断时返回 ``None``
    """
    captured_at = item.get("captured_at_utc")
    if isinstance(captured_at, str) and captured_at:
        try:
            parsed = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.timestamp()
        except ValueError:
            pass

    name = item.get("name")
    if isinstance(name, str):
        match = re.match(r"^(\d{8})_(\d{6})", posixpath.basename(name))
        if match is not None:
            try:
                return (
                    datetime.strptime(
                        f"{match.group(1)}_{match.group(2)}",
                        "%Y%m%d_%H%M%S",
                    )
                    .replace(tzinfo=UTC)
                    .timestamp()
                )
            except ValueError:
                pass

    event_ts = item.get("event_ts")
    if isinstance(event_ts, str) and event_ts:
        try:
            parsed = datetime.fromisoformat(event_ts.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.timestamp()
        except ValueError:
            return None
    return None


def _filter_known_locations(
    locations: list[dict[str, object]],
    *,
    extensions: frozenset[str] | None,
    since: float | None,
    max_size: int | None,
) -> tuple[dict[str, str], int]:
    """
    按审计条件过滤账本已知位置

    Args:
        locations: ``audit_locations`` 结果
        extensions: 允许的扩展名集合；``None`` 表示不过滤
        since: 起始时间戳
        max_size: 最大文件字节数

    Returns:
        ``(name -> hash, 被过滤数量)``
    """
    known: dict[str, str] = {}
    filtered = 0
    for item in locations:
        name = str(item.get("name") or "")
        content_hash = str(item.get("hash") or "")
        if not name or not content_hash:
            filtered += 1
            continue
        if extensions is not None and extension_of(name) not in extensions:
            filtered += 1
            continue
        if since is not None:
            timestamp = _known_location_timestamp(item)
            if timestamp is None or timestamp < since:
                filtered += 1
                continue
        size = item.get("size")
        if max_size is not None and isinstance(size, int) and size > max_size:
            filtered += 1
            continue
        known[name] = content_hash
    return known, filtered


@_locked(blocking=True)
def cmd_reconcile(args: argparse.Namespace) -> int:
    """扫描 NAS 目录并更新 present 状态"""
    config = get_config(args)
    setup_logging(config)
    with build_runtime(config) as runtime:
        if not _ensure_known_host(runtime):
            return 1
        runtime.ledger.pull()
        files = runtime.backend.list_files(config.photo_root)
        names = {item.path for item in files}
        runtime.store.mark_present(names)
        counts = runtime.store.status_counts()
        print(
            tr(
                "Reconcile complete: %(files)d files found, "
                "present=%(present)d, missing=%(missing)d",
                files=len(names),
                present=counts.get("present", 0),
                missing=counts.get("missing", 0),
            )
        )
        missing = runtime.store.get_missing()
        for row in missing[:20]:
            label = str(row["name"] or row["src_name"] or row["hash"])
            print(
                tr(
                    "  missing: %(label)s",
                    label=escape_control_characters(label),
                )
            )
        if len(missing) > 20:
            print(tr("  ... and %(n)d more", n=len(missing) - 20))
    return 0


@_locked(blocking=True)
def cmd_audit(args: argparse.Namespace) -> int:
    """审计账本和照片内容"""
    if args.adopt and not args.hash:
        print(
            tr("Error: --adopt requires --hash"),
            file=sys.stderr,
        )
        return 2
    config = get_config(args)
    setup_logging(config)

    media = str(getattr(args, "media", "all") or "all")
    since_text = getattr(args, "since", None)
    max_size_text = getattr(args, "max_size", None)
    try:
        since = _parse_since(since_text) if since_text else None
        max_size = _parse_size(max_size_text) if max_size_text else None
    except ValueError as exc:
        print(tr("Error: %(error)s", error=escape_control_characters(str(exc))))
        return 2
    extensions = None if media == "all" else extensions_for_media(media)

    with build_runtime(config) as runtime:
        if not _ensure_known_host(runtime):
            return 1
        runtime.ledger.pull()
        print(tr("Ledger segments:"))
        for segment in runtime.store.list_segments():
            print(
                f"  {escape_control_characters(str(segment['path']))} "
                f"({segment['size']} bytes)"
            )

        if not args.hash:
            _print_status(runtime)
            return 0

        photo_root = config.photo_root
        print(
            tr(
                "Computing SHA-256 for NAS files: %(path)s",
                path=escape_control_characters(photo_root),
            )
        )
        nice_arg = _parse_optional_int(
            config.audit.get("nice"),
            name="audit.nice",
            minimum=-20,
            maximum=19,
        )
        ionice_arg = _parse_optional_int(
            config.audit.get("ionice_class"),
            name="audit.ionice_class",
            minimum=0,
            maximum=3,
        )

        locations = runtime.store.audit_locations()
        if not isinstance(locations, list):
            locations = runtime.store.all_locations()
        known, filtered_locations = _filter_known_locations(
            locations,
            extensions=extensions,
            since=since,
            max_size=max_size,
        )
        client_adopt = bool(
            args.adopt and not backend_supports_remote_shell(runtime.backend)
        )
        adopt_stats: dict[str, int] | None = None
        if client_adopt:
            # 无远端 shell 时合并扫描与采纳：每个文件只下载一次，仅未知
            # 路径解析元数据，避免 audit hash 后再下载一遍整个照片库。
            try:
                actual, adopt_stats = scan_and_adopt_unknown(
                    runtime.backend,
                    runtime.ledger,
                    runtime.store,
                    photo_root,
                    config.timezone,
                    runtime.host_id,
                    known_names=set(known),
                    extensions=extensions,
                    since=since,
                    max_size=max_size,
                )
            except (
                LedgerPushError,
                TargetError,
                RuntimeError,
                ValueError,
                OSError,
            ) as exc:
                print(
                    tr(
                        "Adoption failed: %(error)s",
                        error=escape_control_characters(str(exc)),
                    )
                )
                return 1
        elif extensions is None and since is None and max_size is None:
            actual = runtime.backend.hash_files(
                photo_root,
                nice=nice_arg,
                ionice_class=ionice_arg,
            )
        else:
            actual = runtime.backend.hash_files(
                photo_root,
                nice=nice_arg,
                ionice_class=ionice_arg,
                extensions=extensions,
                since=since,
                max_size=max_size,
            )

        missing = [name for name in known if name not in actual]
        changed = [
            name
            for name, content_hash in known.items()
            if name in actual and actual[name] != content_hash
        ]
        unknown = [name for name in actual if name not in known]

        print(tr("NAS files: %(n)d", n=len(actual)))
        print(tr("Ledger locations: %(n)d", n=len(known)))
        if filtered_locations:
            print(tr("Filtered ledger locations: %(n)d", n=filtered_locations))
        print(tr("Missing: %(n)d", n=len(missing)))
        for name in missing[:20]:
            print(
                tr(
                    "  missing: %(label)s",
                    label=escape_control_characters(name),
                )
            )
        print(tr("Changed content: %(n)d", n=len(changed)))
        for name in changed[:20]:
            print(
                tr(
                    "  changed: %(label)s",
                    label=escape_control_characters(name),
                )
            )
        print(tr("Unregistered: %(n)d", n=len(unknown)))
        for name in unknown[:20]:
            print(
                tr(
                    "  unknown: %(label)s",
                    label=escape_control_characters(name),
                )
            )

        if args.adopt and unknown:
            print(tr("Adopting unregistered files..."))
            if client_adopt:
                assert adopt_stats is not None
                stats = adopt_stats
            else:
                unknown_hashes = {name: actual[name] for name in unknown}
                try:
                    stats = adopt_unknown_from_nas(
                        runtime.backend,
                        runtime.ledger,
                        runtime.store,
                        photo_root,
                        config.timezone,
                        runtime.host_id,
                        unknown_hashes=unknown_hashes,
                        scanned_hashes=actual,
                    )
                except (
                    LedgerPushError,
                    TargetError,
                    RuntimeError,
                    ValueError,
                    OSError,
                ) as exc:
                    print(
                        tr(
                            "Adoption failed: %(error)s",
                            error=escape_control_characters(str(exc)),
                        )
                    )
                    return 1
            print(
                tr(
                    "Adoption complete: %(events)d events, %(segments)d segments",
                    events=stats["events"],
                    segments=stats["segments"],
                )
            )
    return 0


@_locked(blocking=True)
def cmd_restore(args: argparse.Namespace) -> int:
    """恢复被忘记的哈希，允许重新上传"""
    config = get_config(args)
    setup_logging(config)
    with build_runtime(config) as runtime:
        if args.missing:
            if not args.yes:
                print(tr("Restoring all missing photos requires --yes"))
                return 2
            hashes = [row["hash"] for row in runtime.store.get_missing()]
        elif args.hash:
            hashes = [args.hash]
        else:
            print(tr("Provide a hash or use --missing"))
            return 2

        events = []
        for content_hash in hashes:
            try:
                rev = runtime.store.next_rev(content_hash)
            except RevisionLimitError as exc:
                logger.error("Cannot restore %s: %s", content_hash, exc)
                print(
                    tr(
                        "Error: cannot restore %(hash)s: ledger revision limit reached",
                        hash=escape_control_characters(content_hash),
                    )
                )
                return 1
            events.append(
                LedgerEvent(
                    event=EVENT_FORGOTTEN,
                    hash=content_hash,
                    rev=rev,
                    host=runtime.host_id,
                    ts=utc_now_iso(),
                    note="manual-restore",
                )
            )
        if not events:
            print(tr("No records to restore"))
            return 0
        try:
            runtime.ledger.append(events)
        except LedgerPushError as exc:
            # 事件已写入本地 outbox 与缓存，下一次同步会先重试推送
            print(
                tr(
                    "Warning: ledger push failed; events are kept in the "
                    "outbox and will be retried: %(error)s",
                    error=escape_control_characters(str(exc)),
                )
            )
            return 1
        print(tr("Wrote %(n)d forgotten events", n=len(events)))
    return 0


@_locked(blocking=True)
def cmd_ignore(args: argparse.Namespace) -> int:
    """忽略一个哈希或文件"""
    config = get_config(args)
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
            print(tr("Provide a hash or --path"))
            return 2

        try:
            rev = runtime.store.next_rev(content_hash)
        except RevisionLimitError as exc:
            logger.error("Cannot ignore %s: %s", content_hash, exc)
            print(
                tr(
                    "Error: cannot ignore: ledger revision limit reached for %(hash)s",
                    hash=escape_control_characters(content_hash),
                )
            )
            return 1
        event = LedgerEvent(
            event=EVENT_IGNORED,
            hash=content_hash,
            rev=rev,
            host=runtime.host_id,
            ts=utc_now_iso(),
            name=name,
            size=size,
            note="manual-ignore",
        )
        try:
            runtime.ledger.append([event])
        except LedgerPushError as exc:
            # 忽略事件已写入本地缓存与 outbox，下次同步会先重试推送
            print(
                tr(
                    "Warning: ledger push failed; events are kept in the "
                    "outbox and will be retried: %(error)s",
                    error=escape_control_characters(str(exc)),
                )
            )
            return 1
        print(tr("Ignored: %(hash)s", hash=escape_control_characters(content_hash)))
    return 0
