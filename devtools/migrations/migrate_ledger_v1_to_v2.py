"""
一次性把 V1 账本段转换为 V2 时间模型的本地迁移工具

只处理 NAS 账本根（以及可选的本地 outbox）下 ``<host_id>/*.jsonl`` 段。
默认只做校验与统计，传入 ``--apply`` 才会备份原目录并原子切换为 V2。
本工具不兼容旧版本的其他命令，转换完成后不应继续随发行包长期维护。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

# 允许在仓库根目录直接通过 uv run 执行
_REPO_ROOT = Path(__file__).resolve().parents[2]
_SRC = _REPO_ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from nas_photosync.core.events import LedgerEvent  # noqa: E402
from nas_photosync.storage.ledger_format import parse_checksum_digest  # noqa: E402


def _parse_v1_local(value: str) -> datetime:
    """解析 V1 本地时间字符串为 naive datetime"""
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        parsed = None
        for pattern in ("%Y:%m:%d %H:%M:%S", "%Y:%m:%d %H:%M:%S.%f"):
            try:
                parsed = datetime.strptime(value, pattern)
                break
            except ValueError:
                continue
        if parsed is None:
            raise ValueError(f"invalid V1 local time: {value!r}") from None
    if parsed.tzinfo is not None:
        parsed = parsed.replace(tzinfo=None)
    return parsed


def _offset_from_local_and_utc(local: datetime, utc: datetime) -> int | None:
    """用本地时间与 UTC 时刻之差推导整数分钟偏移"""
    delta = local - utc.astimezone(UTC).replace(tzinfo=None)
    seconds = delta.total_seconds()
    minutes = round(seconds / 60)
    if abs(seconds - minutes * 60) > 1:
        return None
    if not -12 * 60 <= minutes <= 14 * 60:
        return None
    return int(minutes)


def convert_event(data: dict[str, object]) -> dict[str, object]:
    """
    把单个 V1 事件字典转换为 V2

    Args:
        data: 原始 V1 事件

    Returns:
        已通过 V2 schema 校验的事件字典
    """
    if data.get("v", 1) != 1:
        raise ValueError(f"expected V1 event, got v={data.get('v')!r}")
    event = str(data.get("event"))
    if event not in {"uploaded", "adopted"}:
        converted = dict(data)
        converted["v"] = 2
        converted.pop("exif_time", None)
        converted.pop("tz", None)
        converted.pop("taken_at", None)
        return converted

    utc_text = data.get("taken_at")
    tz_text = data.get("tz")
    local_text = data.get("exif_time")
    if not isinstance(utc_text, str) or not utc_text:
        raise ValueError("uploaded/adopted V1 event missing taken_at")
    if not isinstance(tz_text, str) or not tz_text:
        raise ValueError("uploaded/adopted V1 event missing tz")
    utc = datetime.fromisoformat(utc_text.replace("Z", "+00:00")).astimezone(UTC)
    local: datetime | None = None
    if isinstance(local_text, str) and local_text:
        local = _parse_v1_local(local_text)

    offset = _offset_from_local_and_utc(local, utc) if local is not None else None
    if offset is None:
        zone = ZoneInfo(tz_text)
        zone_offset = utc.astimezone(zone).utcoffset()
        if zone_offset is None:
            raise ValueError(f"cannot resolve UTC offset for {tz_text!r}")
        offset = int(zone_offset.total_seconds() // 60)
    if local is None:
        local = utc.replace(tzinfo=None) + timedelta(minutes=offset)

    converted = dict(data)
    converted.pop("exif_time", None)
    converted.pop("tz", None)
    converted.pop("taken_at", None)
    converted["v"] = 2
    converted["captured_local"] = local.isoformat(timespec="seconds")
    converted["captured_at_utc"] = utc.isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )
    converted["utc_offset_minutes"] = offset
    converted["offset_source"] = "legacy_v1"
    if "time_source" not in converted:
        raise ValueError("uploaded/adopted V1 event missing time_source")

    # 用新 schema 完整校验一次，避免写出新程序无法读取的数据
    validated = LedgerEvent.from_dict(converted)
    return validated.to_dict()


def _sha256_text(text: str) -> str:
    """计算 UTF-8 文本的 SHA-256"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _convert_segment(path: Path) -> tuple[str, int]:
    """读取并转换单个段文件，返回新文本与事件数量"""
    sidecar = path.with_name(path.name + ".sha256")
    original = path.read_text(encoding="utf-8")
    if sidecar.exists():
        expected = parse_checksum_digest(sidecar.read_text(encoding="utf-8"))
        actual = hashlib.sha256(original.encode("utf-8")).hexdigest()
        if expected is not None and expected != actual:
            raise ValueError(f"checksum mismatch for {path}")
    lines = original.splitlines()
    converted_lines: list[str] = []
    for line_no, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{line_no}: invalid JSON") from exc
        if not isinstance(data, dict):
            raise ValueError(f"{path}:{line_no}: event is not an object")
        converted = convert_event(data)
        converted_lines.append(
            json.dumps(converted, ensure_ascii=False, separators=(",", ":"))
        )
    if not converted_lines:
        raise ValueError(f"segment contains no events: {path}")
    return "\n".join(converted_lines) + "\n", len(converted_lines)


def migrate_root(root: Path, *, apply: bool) -> tuple[int, int]:
    """
    校验并迁移一个账本根目录

    Args:
        root: 包含 ``<host_id>/*.jsonl`` 的账本根
        apply: 是否写入并切换目录

    Returns:
        ``(段数量, 事件数量)``
    """
    if not root.is_dir():
        raise ValueError(f"ledger root is not a directory: {root}")
    segments = sorted(
        path
        for path in root.glob("*/*.jsonl")
        if path.is_file() and not path.is_symlink()
    )
    converted: dict[Path, str] = {}
    event_count = 0
    for segment in segments:
        text, count = _convert_segment(segment)
        converted[segment] = text
        event_count += count
    print(f"validated {len(segments)} segment(s), {event_count} event(s) under {root}")
    if not apply:
        print("dry-run only; pass --apply to write converted ledger")
        return len(segments), event_count

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    backup = root.with_name(f"{root.name}.v1-backup-{stamp}")
    staging = root.with_name(f"{root.name}.v2-staging-{stamp}")
    if backup.exists() or staging.exists():
        raise ValueError("backup or staging directory already exists")
    shutil.copytree(root, staging, symlinks=True)
    for segment, text in converted.items():
        relative = segment.relative_to(root)
        target = staging / relative
        target.write_text(text, encoding="utf-8")
        target.with_name(target.name + ".sha256").write_text(
            _sha256_text(text) + "\n", encoding="utf-8"
        )
    shutil.copystat(root, staging)
    root.rename(backup)
    try:
        staging.rename(root)
    except Exception:
        backup.rename(root)
        raise
    print(f"backup kept at {backup}")
    print(f"converted ledger written to {root}")
    return len(segments), event_count


def main(argv: list[str] | None = None) -> int:
    """命令行入口"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger_root", type=Path, help="V1 ledger root directory")
    parser.add_argument(
        "--outbox-root",
        type=Path,
        default=None,
        help="optional local outbox root containing <host_id>/*.jsonl",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write converted ledger and keep a timestamped V1 backup",
    )
    args = parser.parse_args(argv)
    migrate_root(args.ledger_root, apply=args.apply)
    if args.outbox_root is not None:
        migrate_root(args.outbox_root, apply=args.apply)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
