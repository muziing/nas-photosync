"""一次性 V1 账本迁移工具测试"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from nas_photosync.core.events import LedgerEvent

SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "devtools/migrations/migrate_ledger_v1_to_v2.py"
)


def _load_module():
    """按文件路径加载一次性迁移脚本"""
    spec = importlib.util.spec_from_file_location("migrate_ledger_v1_to_v2", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_convert_v1_event_preserves_utc_and_derives_offset() -> None:
    """V1 本地时间与 UTC 推导偏移且保留原始 UTC"""
    module = _load_module()
    data = {
        "v": 1,
        "event": "uploaded",
        "hash": "a" * 64,
        "rev": 1,
        "host": "host",
        "ts": "2026-12-01T00:00:00Z",
        "name": "a.JPG",
        "src": "a.JPG",
        "size": 1,
        "exif_time": "2026-12-01T17:12:30",
        "tz": "Asia/Shanghai",
        "taken_at": "2026-12-01T09:12:30Z",
        "time_source": "exif",
    }
    converted = module.convert_event(data)
    event = LedgerEvent.from_dict(converted)
    assert event.captured_at_utc == "2026-12-01T09:12:30Z"
    assert event.captured_local == "2026-12-01T17:12:30"
    assert event.utc_offset_minutes == 480
    assert event.offset_source == "legacy_v1"
    assert "tz" not in converted and "taken_at" not in converted


def test_convert_v1_mtime_event_derives_local_time() -> None:
    """没有本地时间的 V1 事件从 UTC 与旧时区偏移动式推导本地时间"""
    module = _load_module()
    data = {
        "event": "adopted",
        "hash": "b" * 64,
        "rev": 1,
        "host": "host",
        "ts": "2026-12-01T00:00:00Z",
        "name": "b.JPG",
        "src": "b.JPG",
        "size": 1,
        "exif_time": None,
        "tz": "UTC",
        "taken_at": "2026-12-01T09:12:30Z",
        "time_source": "mtime",
    }
    event = LedgerEvent.from_dict(module.convert_event(data))
    assert event.captured_local == "2026-12-01T09:12:30"
    assert event.utc_offset_minutes == 0


def test_migrate_root_rewrites_and_backs_up(tmp_path) -> None:
    """迁移会校验边车、写 V2 段并保留 V1 备份"""
    module = _load_module()
    root = tmp_path / "ledger"
    host_dir = root / "host"
    host_dir.mkdir(parents=True)
    v1 = {
        "v": 1,
        "event": "uploaded",
        "hash": "c" * 64,
        "rev": 1,
        "host": "host",
        "ts": "2026-12-01T00:00:00Z",
        "name": "c.JPG",
        "src": "c.JPG",
        "size": 1,
        "exif_time": "2026-12-01T17:12:30",
        "tz": "Asia/Shanghai",
        "taken_at": "2026-12-01T09:12:30Z",
        "time_source": "exif",
    }
    line = json.dumps(v1, separators=(",", ":")) + "\n"
    segment = host_dir / "seg.jsonl"
    segment.write_text(line, encoding="utf-8")
    (host_dir / "seg.jsonl.sha256").write_text(
        hashlib.sha256(line.encode()).hexdigest() + "\n", encoding="utf-8"
    )
    segments, events = module.migrate_root(root, apply=True)
    assert (segments, events) == (1, 1)
    converted = LedgerEvent.from_json(
        (root / "host" / "seg.jsonl").read_text(encoding="utf-8").strip()
    )
    assert converted.v == 2
    backups = list(tmp_path.glob("ledger.v1-backup-*"))
    assert len(backups) == 1
    assert (backups[0] / "host" / "seg.jsonl").read_text(encoding="utf-8") == line


def test_migrate_root_rejects_bad_json_and_checksum(tmp_path) -> None:
    """损坏 JSON 或边车不匹配时拒绝迁移"""
    module = _load_module()
    root = tmp_path / "ledger"
    host = root / "host"
    host.mkdir(parents=True)
    segment = host / "seg.jsonl"
    segment.write_text("{bad}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid JSON"):
        module.migrate_root(root, apply=False)
    segment.write_text('{"v":1,"event":"forgotten"}\n', encoding="utf-8")
    (host / "seg.jsonl.sha256").write_text("0" * 64 + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="checksum mismatch"):
        module.migrate_root(root, apply=False)
