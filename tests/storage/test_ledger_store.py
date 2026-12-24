"""本地账本缓存测试"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import nas_photosync.storage.ledger_store as ledger_store_module
from nas_photosync.core.events import (
    EVENT_ADOPTED,
    EVENT_FORGOTTEN,
    EVENT_IGNORED,
    EVENT_UPLOADED,
    MAX_REV,
    LedgerEvent,
    RevisionLimitError,
    utc_now_iso,
)
from nas_photosync.storage.ledger_store import (
    LedgerStore,
    _validate_mirror_relative,
    parse_checksum_digest,
)


def h(value: str) -> str:
    """生成测试用的 64 位 SHA-256"""
    return hashlib.sha256(value.encode()).hexdigest()


def make_event(
    value: str,
    *,
    event: str = EVENT_UPLOADED,
    rev: int = 1,
    name: str | None = None,
    captured_local: str | None = "2026-12-01T17:12:30",
    captured_at_utc: str | None = "2026-12-01T09:12:30Z",
    time_source: str | None = "exif",
    offset_source: str | None = "exif_offset",
) -> LedgerEvent:
    """构造测试事件"""
    return LedgerEvent(
        event=event,
        hash=h(value),
        rev=rev,
        host="test-host",
        ts=utc_now_iso(),
        name=name if name is not None else f"{value}.JPG",
        size=1234,
        src=f"{value}.JPG",
        captured_local=captured_local,
        captured_at_utc=captured_at_utc,
        utc_offset_minutes=480,
        time_source=time_source,
        offset_source=offset_source,
    )


class TestLedgerStore:
    """LedgerStore 测试"""

    def test_initialization_creates_schema(self, tmp_path):
        """初始化创建表和索引"""
        import sqlite3

        db = LedgerStore(tmp_path / "cache.db")
        conn = sqlite3.connect(db.db_path)
        try:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        finally:
            conn.close()
        db.close()
        assert {"photos", "photo_locations", "ledger_segments"} <= tables

    def test_apply_uploaded_event(self, tmp_path):
        """上传事件进入 processed 集合"""
        store = LedgerStore(tmp_path / "cache.db")
        event = make_event("a")
        assert store.apply_events([event]) == 1

        assert event.hash in store.processed_hashes()
        photo = store.get_photo(event.hash)
        assert photo is not None
        assert photo["state"] == "processed"
        assert photo["utc_offset_minutes"] == 480
        assert photo["captured_at_utc"] == "2026-12-01T09:12:30Z"
        assert photo["present"] == 1
        assert store.all_locations() == [
            {"hash": event.hash, "name": "a.JPG", "source": EVENT_UPLOADED}
        ]
        store.close()

    def test_forgotten_event_overrides_processed(self, tmp_path):
        """forgotten 事件让哈希重新可上传"""
        store = LedgerStore(tmp_path / "cache.db")
        uploaded = make_event("a", rev=1)
        forgotten = LedgerEvent(
            event=EVENT_FORGOTTEN,
            hash=uploaded.hash,
            rev=2,
            host="test-host",
            ts=utc_now_iso(),
        )
        store.apply_events([uploaded, forgotten])

        assert uploaded.hash not in store.processed_hashes()
        photo = store.get_photo(uploaded.hash)
        assert photo is not None
        assert photo["state"] == "forgotten"
        # 位置信息仍然保留
        assert store.all_locations()[0]["name"] == "a.JPG"
        store.close()

    def test_higher_rev_wins(self, tmp_path):
        """rev 更大的事件决定状态"""
        store = LedgerStore(tmp_path / "cache.db")
        first = make_event("a", rev=1)
        second = make_event("a", rev=2, event=EVENT_ADOPTED, name="b.JPG")
        store.apply_events([first, second])

        photo = store.get_photo(first.hash)
        assert photo is not None
        assert photo["rev"] == 2
        assert photo["last_event"] == EVENT_ADOPTED
        names = {item["name"] for item in store.all_locations()}
        assert names == {"a.JPG", "b.JPG"}
        store.close()

    def test_same_rev_same_state_adds_location(self, tmp_path):
        """相同 rev 的同状态事件只增加位置"""
        store = LedgerStore(tmp_path / "cache.db")
        first = make_event("a", rev=1, name="a.JPG")
        second = make_event("a", rev=1, name="b.JPG")
        store.apply_events([first, second])

        photo = store.get_photo(first.hash)
        assert photo is not None
        assert photo["rev"] == 1
        assert {item["name"] for item in store.all_locations()} == {
            "a.JPG",
            "b.JPG",
        }
        store.close()

    def test_ignored_event_is_processed(self, tmp_path):
        """ignored 事件同样阻止上传"""
        store = LedgerStore(tmp_path / "cache.db")
        event = LedgerEvent(
            event=EVENT_IGNORED,
            hash=h("ignored"),
            rev=1,
            host="test-host",
            ts=utc_now_iso(),
            name="ignored.JPG",
            note="manual-ignore",
        )
        store.apply_events([event])
        assert event.hash in store.processed_hashes()
        store.close()

    def test_apply_segment_skips_bad_lines(self, tmp_path):
        """坏行被跳过，好行生效"""
        store = LedgerStore(tmp_path / "cache.db")
        event = make_event("a")
        segment = tmp_path / "segment.jsonl"
        segment.write_text(
            event.to_json() + "\nnot-json\n" + '{"event":"bad"}\n',
            encoding="utf-8",
        )

        applied = store.apply_segment_file(segment)
        assert applied == 1
        assert event.hash in store.processed_hashes()
        store.close()

    def test_next_rev(self, tmp_path):
        """next_rev 从 1 开始并递增"""
        store = LedgerStore(tmp_path / "cache.db")
        event = make_event("a", rev=1)
        assert store.next_rev(event.hash) == 1
        store.apply_events([event])
        assert store.next_rev(event.hash) == 2
        store.close()

    def test_mark_present(self, tmp_path):
        """对账更新 present"""
        store = LedgerStore(tmp_path / "cache.db")
        first = make_event("a", name="a.JPG")
        second = make_event("b", name="b.JPG")
        store.apply_events([first, second])

        store.mark_present({"a.JPG"})
        assert store.get_photo(first.hash)["present"] == 1  # type: ignore[index]
        assert store.get_photo(second.hash)["present"] == 0  # type: ignore[index]
        assert len(store.get_missing()) == 1
        store.close()

    def test_status_counts(self, tmp_path):
        """状态统计"""
        store = LedgerStore(tmp_path / "cache.db")
        store.apply_events([make_event("a"), make_event("b")])
        counts = store.status_counts()
        assert counts["total"] == 2
        assert counts["processed"] == 2
        assert counts["present"] == 2
        store.close()

    def test_rebuild_from_mirror(self, tmp_path):
        """从本地镜像重建缓存"""
        store = LedgerStore(tmp_path / "cache.db")
        mirror = tmp_path / "ledger"
        host_dir = mirror / "test-host"
        host_dir.mkdir(parents=True)
        event = make_event("a")
        (host_dir / "segment.jsonl").write_text(
            event.to_json() + "\n", encoding="utf-8"
        )

        segments = store.rebuild_from_mirror(mirror)
        assert segments == 1
        assert event.hash in store.processed_hashes()
        assert len(store.list_segments()) == 1
        store.close()

    def test_get_recent_photos(self, tmp_path):
        """最近记录"""
        store = LedgerStore(tmp_path / "cache.db")
        store.apply_events([make_event("a"), make_event("b")])
        recent = store.get_recent_photos(1)
        assert len(recent) == 1
        assert recent[0]["hash"] in {h("a"), h("b")}
        store.close()


class TestLedgerStoreEdges:
    """事件合并与状态统计边缘分支"""

    def test_context_manager_closes_connection(self, tmp_path):
        """上下文管理器退出时关闭连接"""
        with LedgerStore(tmp_path / "cache.db") as store:
            store.apply_events([make_event("a")])
            assert store.count() == 1

    def test_lower_rev_is_ignored(self, tmp_path):
        """低版本事件不会覆盖较新状态"""
        store = LedgerStore(tmp_path / "cache.db")
        newer = make_event("a", rev=2)
        older = LedgerEvent(
            event=EVENT_FORGOTTEN,
            hash=newer.hash,
            rev=1,
            host="test-host",
            ts=utc_now_iso(),
        )
        store.apply_events([newer, older])

        photo = store.get_photo(newer.hash)
        assert photo is not None
        assert photo["rev"] == 2
        assert photo["state"] == "processed"
        store.close()

    def test_same_rev_earlier_different_state_is_ignored(self, tmp_path):
        """同 rev 不同状态时按事件时间先后决定"""
        store = LedgerStore(tmp_path / "cache.db")
        current = make_event("a", rev=2)
        earlier = LedgerEvent(
            event=EVENT_FORGOTTEN,
            hash=current.hash,
            rev=2,
            host="test-host",
            ts="2020-01-01T00:00:00Z",
        )
        store.apply_events([current, earlier])

        photo = store.get_photo(current.hash)
        assert photo is not None
        assert photo["state"] == "processed"
        store.close()

    def test_same_rev_newer_different_state_updates(self, tmp_path):
        """同 rev 不同状态且事件更新时覆盖旧状态"""
        store = LedgerStore(tmp_path / "cache.db")
        current = make_event("a", rev=2)
        newer = LedgerEvent(
            event=EVENT_FORGOTTEN,
            hash=current.hash,
            rev=2,
            host="test-host",
            ts="2030-01-01T00:00:00Z",
        )
        store.apply_events([current, newer])

        photo = store.get_photo(current.hash)
        assert photo is not None
        assert photo["state"] == "forgotten"
        store.close()

    def test_apply_segment_skips_blank_lines(self, tmp_path):
        """段文件中的空行被忽略"""
        store = LedgerStore(tmp_path / "cache.db")
        event = make_event("a")
        segment = tmp_path / "segment.jsonl"
        segment.write_text(
            "\n\n" + event.to_json() + "\n\n",
            encoding="utf-8",
        )

        assert store.apply_segment_file(segment) == 1
        store.close()

    def test_status_counts_missing_and_unknown(self, tmp_path):
        """present=0 统计为 missing，NULL 统计为 unknown"""
        store = LedgerStore(tmp_path / "cache.db")
        uploaded = make_event("a", name="a.JPG")
        ignored = make_event("b", event=EVENT_IGNORED, name="b.JPG")
        store.apply_events([uploaded, ignored])
        store.mark_present(set())

        counts = store.status_counts()
        assert counts["missing"] == 1
        assert counts["unknown_presence"] == 1
        store.close()

    def test_mark_present_empty_keeps_unknown(self, tmp_path):
        """空扫描结果只更新有位置记录的照片"""
        store = LedgerStore(tmp_path / "cache.db")
        ignored = make_event("a", event=EVENT_IGNORED, name="a.JPG")
        store.apply_events([ignored])
        store.mark_present(set())

        photo = store.get_photo(ignored.hash)
        assert photo is not None
        assert photo["present"] is None
        store.close()


class TestMediaKindStorage:
    """kind 字段、审计查询与旧库迁移"""

    def test_kind_is_stored_and_returned_in_audit_locations(self, tmp_path):
        """视频事件写入 kind，audit_locations 返回大小与拍摄时间"""
        store = LedgerStore(tmp_path / "cache.db")
        event = make_event("v")
        event = LedgerEvent(
            event=event.event,
            hash=event.hash,
            rev=event.rev,
            host=event.host,
            ts=event.ts,
            name="2026-12/v.MP4",
            size=2048,
            src="v.MP4",
            captured_local="2026-12-01T17:12:30",
            captured_at_utc="2026-12-01T09:12:30Z",
            utc_offset_minutes=480,
            time_source="container",
            offset_source="exif_offset",
            kind="video",
        )
        store.apply_events([event])
        photo = store.get_photo(event.hash)
        assert photo is not None
        assert photo["kind"] == "video"
        location = store.audit_locations()[0]
        assert location["kind"] == "video"
        assert location["size"] == 2048
        assert location["captured_at_utc"] == "2026-12-01T09:12:30Z"
        store.close()

    def test_legacy_database_schema_is_discarded(self, tmp_path):
        """含 V1 时间列的旧缓存整体丢弃并由账本重建"""
        import sqlite3

        db_path = tmp_path / "cache.db"
        conn = sqlite3.connect(db_path)
        conn.executescript(
            """
            CREATE TABLE photos (
                hash TEXT PRIMARY KEY,
                algo TEXT NOT NULL DEFAULT 'sha256',
                state TEXT NOT NULL,
                rev INTEGER NOT NULL,
                last_event TEXT NOT NULL,
                size INTEGER,
                src_name TEXT,
                exif_time TEXT,
                tz TEXT,
                taken_at TEXT,
                time_source TEXT,
                host TEXT,
                event_ts TEXT NOT NULL,
                present INTEGER,
                checked_ts TEXT
            );
            """
        )
        conn.commit()
        conn.close()
        db_path.chmod(0o600)

        store = LedgerStore(db_path)
        columns = {
            row["name"]
            for row in store._conn.execute("PRAGMA table_info(photos)").fetchall()
        }
        assert "captured_at_utc" in columns
        assert "tz" not in columns
        assert store.count() == 0
        store.close()


class TestDatabaseEdgeCases:
    """账本缓存边缘情况测试"""

    @staticmethod
    def _hash(value: str) -> str:
        import hashlib

        return hashlib.sha256(value.encode()).hexdigest()

    def _event(self, value: str, *, size: int = 1000):
        from nas_photosync.core.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso

        return LedgerEvent(
            event=EVENT_UPLOADED,
            hash=self._hash(value),
            rev=1,
            host="test-host",
            ts=utc_now_iso(),
            name=f"{value}.JPG",
            size=size,
            src=f"{value}.JPG",
            captured_local="2026-12-01T17:12:30",
            captured_at_utc="2026-12-01T09:12:30Z",
            utc_offset_minutes=480,
            time_source="exif",
            offset_source="exif_offset",
        )

    def test_zero_size(self, tmp_path):
        """大小为 0 的照片也能记录"""

        db = LedgerStore(tmp_path / "test.db")
        event = self._event("zero", size=0)
        db.apply_events([event])
        assert event.hash in db.processed_hashes()
        assert db.get_photo(event.hash)["size"] == 0  # type: ignore[index]
        db.close()

    def test_special_characters_in_name(self, tmp_path):
        """文件名包含中文/特殊字符"""
        from dataclasses import replace

        db = LedgerStore(tmp_path / "test.db")
        event = replace(
            self._event("special"),
            name="20261112_特殊字符_DSC_0001.JPG",
        )
        db.apply_events([event])
        assert db.all_locations()[0]["name"] == ("20261112_特殊字符_DSC_0001.JPG")
        db.close()

    def test_recent_with_zero_limit(self, tmp_path):
        """获取 0 条最近记录"""

        db = LedgerStore(tmp_path / "test.db")
        db.apply_events([self._event("a")])
        assert db.get_recent_photos(limit=0) == []
        db.close()

    def test_recent_with_large_limit(self, tmp_path):
        """limit 超过实际数量"""

        db = LedgerStore(tmp_path / "test.db")
        for i in range(3):
            db.apply_events([self._event(f"v{i}")])
        assert len(db.get_recent_photos(limit=100)) == 3
        db.close()

    def test_corrupted_file_is_backed_up_and_rebuilt(self, tmp_path):
        """损坏的 SQLite 文件自动备份并重建空缓存"""

        db_path = tmp_path / "test.db"
        original = b"not a valid sqlite database"
        db_path.write_bytes(original)
        db_path.chmod(0o600)

        store = LedgerStore(str(db_path))

        assert store.processed_hashes() == set()
        assert store.status_counts()["total"] == 0
        backups = list(tmp_path.glob("test.db.corrupt.*"))
        assert len(backups) == 1
        assert backups[0].read_bytes() == original
        # 新库可正常写入
        store.apply_events([self._event("after-rebuild")])
        assert len(store.processed_hashes()) == 1
        store.close()

    def test_init_failure_closes_connection(self, tmp_path, monkeypatch):
        """schema 初始化失败时关闭连接再抛出"""

        conn = MagicMock()

        def fail_init(_self: LedgerStore) -> None:
            raise RuntimeError("boom")

        monkeypatch.setattr(ledger_store_module, "connect", lambda _path: conn)
        monkeypatch.setattr(LedgerStore, "_init_schema", fail_init)

        with pytest.raises(RuntimeError, match="boom"):
            LedgerStore(tmp_path / "test.db")

        conn.close.assert_called_once_with()


def _hash(value: str) -> str:
    """生成测试内容哈希"""
    return hashlib.sha256(value.encode()).hexdigest()


def _event(value: str = "a", **overrides: object) -> LedgerEvent:
    """构造合法上传事件"""
    data: dict[str, object] = {
        "event": EVENT_UPLOADED,
        "hash": _hash(value),
        "rev": 1,
        "host": "host-1",
        "ts": utc_now_iso(),
        "name": f"{value}.JPG",
        "size": 100,
        "src": f"{value}.JPG",
        "captured_local": "2026-12-01T17:12:30",
        "captured_at_utc": "2026-12-01T09:12:30Z",
        "utc_offset_minutes": 480,
        "time_source": "exif",
        "offset_source": "exif_offset",
    }
    data.update(overrides)
    return LedgerEvent(**data)  # type: ignore[arg-type]


def _corrupt_event(event: LedgerEvent, field: str, value: object) -> LedgerEvent:
    """绕过构造校验篡改不可变事件字段，模拟伪造事件对象"""
    object.__setattr__(event, field, value)
    return event


def _write_exact(path: Path, text: str) -> None:
    """按 UTF-8 精确字节写入，避免 Windows 文本模式转换换行"""
    path.write_bytes(text.encode("utf-8"))


class TestApplyEventsValidation:
    """apply_events 对非法事件的安全处理"""

    def test_skips_invalid_events_and_summarizes(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = LedgerStore(tmp_path / "cache.db")
        good = _event("good")
        bad_size = _corrupt_event(_event("bad-size"), "size", True)
        bad_name = _corrupt_event(_event("bad-name"), "name", "../evil")
        bad_rev = _corrupt_event(_event("bad-rev"), "rev", 10**9)
        try:
            with caplog.at_level("WARNING"):
                updated = store.apply_events(
                    [good, bad_size, bad_name, bad_rev, object()]  # type: ignore[list-item]
                )
            assert updated == 1
            assert store.processed_hashes() == {good.hash}
            assert store.all_locations() == [
                {"hash": good.hash, "name": "good.JPG", "source": EVENT_UPLOADED}
            ]
            assert "Skipping invalid ledger event" in caplog.text
            assert "Skipped 4 invalid ledger event(s)" in caplog.text
            assert "size must be an integer" in caplog.text
            assert "name" in caplog.text
            assert "rev exceeds maximum" in caplog.text
        finally:
            store.close()

    def test_strict_apply_events_raises_before_writing(self, tmp_path) -> None:
        store = LedgerStore(tmp_path / "cache.db")
        good = _event("good")
        bad = _corrupt_event(_event("bad"), "size", -1)
        try:
            with pytest.raises(ValueError, match="size must be >= 0"):
                store.apply_events([good, bad], strict=True)
            assert store.count() == 0
        finally:
            store.close()


class TestRevisionLimit:
    """rev 上限边界"""

    def test_next_rev_raises_at_max_rev(self, tmp_path) -> None:
        store = LedgerStore(tmp_path / "cache.db")
        event = _event("max", rev=MAX_REV)
        try:
            store.apply_events([event])
            with pytest.raises(RevisionLimitError, match="revision limit reached"):
                store.next_rev(event.hash)
            assert store.next_rev("f" * 64) == 1
        finally:
            store.close()


class TestSegmentReplaySecurity:
    """apply_segment_file 对损坏/恶意内容的边界"""

    def test_mixed_segment_applies_only_valid_events_and_summarizes(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = LedgerStore(tmp_path / "cache.db")
        good = _event("good")
        malicious_lines = [
            "{not-json}",
            '{"event":"uploaded"}',
            '{"event":"uploaded","hash":"' + "a" * 64 + '","rev":1,'
            '"host":"host-1","ts":"2026-12-01T00:00:00Z",'
            '"name":"../evil.JPG","captured_local":"2026-12-01T00:00:00",'
            '"captured_at_utc":"2026-12-01T00:00:00Z",'
            '"utc_offset_minutes":0,"time_source":"exif",'
            '"offset_source":"default"}',
            '{"event":"uploaded","hash":"' + "b" * 64 + '","rev":1,'
            '"host":"host-1","ts":"2026-12-01T00:00:00Z",'
            '"name":"ok.JPG","size":true,"captured_local":"2026-12-01T00:00:00",'
            '"captured_at_utc":"2026-12-01T00:00:00Z",'
            '"utc_offset_minutes":0,"time_source":"exif",'
            '"offset_source":"default"}',
            '{"event":"uploaded","hash":"'
            + "c" * 64
            + '","rev":'
            + str(10**9)
            + ',"host":"host-1","ts":"2026-12-01T00:00:00Z",'
            '"name":"ok.JPG","captured_local":"2026-12-01T00:00:00",'
            '"captured_at_utc":"2026-12-01T00:00:00Z",'
            '"utc_offset_minutes":0,"time_source":"exif",'
            '"offset_source":"default"}',
        ]
        segment = tmp_path / "segment.jsonl"
        _write_exact(segment, good.to_json() + "\n" + "\n".join(malicious_lines) + "\n")
        try:
            with caplog.at_level("WARNING"):
                applied = store.apply_segment_file(segment)
            assert applied == 1
            assert store.processed_hashes() == {good.hash}
            assert "Skipped 5 invalid ledger line(s)" in caplog.text
            assert segment.name in caplog.text
        finally:
            store.close()

    def test_strict_segment_rejects_malicious_event(self, tmp_path) -> None:
        store = LedgerStore(tmp_path / "cache.db")
        segment = tmp_path / "segment.jsonl"
        _write_exact(
            segment,
            '{"event":"uploaded","hash":"' + "a" * 64 + '","rev":1,'
            '"host":"host-1","ts":"2026-12-01T00:00:00Z",'
            '"name":"../evil.JPG","captured_local":"2026-12-01T00:00:00",'
            '"captured_at_utc":"2026-12-01T00:00:00Z",'
            '"utc_offset_minutes":0,"time_source":"exif",'
            '"offset_source":"default"}\n',
        )
        try:
            with pytest.raises(ValueError, match="invalid ledger line"):
                store.apply_segment_file(segment, strict=True)
            assert store.count() == 0
        finally:
            store.close()

    def test_non_utf8_segment_is_skipped_with_error(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = LedgerStore(tmp_path / "cache.db")
        segment = tmp_path / "segment.jsonl"
        segment.write_bytes(b"\xff\xfe\x00bad")
        try:
            with caplog.at_level("ERROR"):
                assert store.apply_segment_file(segment) == 0
            assert "not valid UTF-8" in caplog.text
            assert store.count() == 0
        finally:
            store.close()

    def test_strict_non_utf8_segment_raises(self, tmp_path) -> None:
        store = LedgerStore(tmp_path / "cache.db")
        segment = tmp_path / "segment.jsonl"
        segment.write_bytes(b"\xff\xfe")
        try:
            with pytest.raises(ValueError, match="encoding"):
                store.apply_segment_file(segment, strict=True)
        finally:
            store.close()


class TestMirrorVerification:
    """rebuild_from_mirror 回放前摘要/边车校验"""

    @staticmethod
    def _mirror(tmp_path, content: str) -> tuple:
        root = tmp_path / "mirror"
        segment = root / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        _write_exact(segment, content)
        return root, segment

    def test_rejects_recorded_digest_mismatch(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        content = _event("a").to_json() + "\n"
        mirror, _segment = self._mirror(tmp_path, content)
        store = LedgerStore(tmp_path / "cache.db")
        try:
            store.record_segment("host-1/seg.jsonl", len(content), "b" * 64)
            with caplog.at_level("ERROR"):
                assert store.rebuild_from_mirror(mirror) == 0
            assert store.count() == 0
            assert store.list_segments() == []
            assert "failed recorded checksum verification" in caplog.text
            assert "verification failed" in caplog.text
        finally:
            store.close()

    def test_rejects_sidecar_mismatch(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        content = _event("a").to_json() + "\n"
        mirror, segment = self._mirror(tmp_path, content)
        _write_exact(segment.with_name(segment.name + ".sha256"), "c" * 64 + "\n")
        store = LedgerStore(tmp_path / "cache.db")
        try:
            with caplog.at_level("ERROR"):
                assert store.rebuild_from_mirror(mirror) == 0
            assert store.count() == 0
            assert "failed sidecar checksum verification" in caplog.text
        finally:
            store.close()

    def test_accepts_matching_recorded_digest_and_sidecar(self, tmp_path) -> None:
        content = _event("a").to_json() + "\n"
        digest = _hash(content)
        mirror, segment = self._mirror(tmp_path, content)
        _write_exact(segment.with_name(segment.name + ".sha256"), digest + "\n")
        store = LedgerStore(tmp_path / "cache.db")
        try:
            store.record_segment("host-1/seg.jsonl", len(content), digest)
            assert store.rebuild_from_mirror(mirror) == 1
            assert store.processed_hashes() == {_event("a").hash}
            recorded = store.get_segment("host-1/seg.jsonl")
            assert recorded is not None
            assert recorded["sha256"] == digest
            assert store.get_segment("missing.jsonl") is None
        finally:
            store.close()

    def test_accepts_matching_recorded_digest_without_sidecar(self, tmp_path) -> None:
        content = _event("a").to_json() + "\n"
        digest = _hash(content)
        mirror, _segment = self._mirror(tmp_path, content)
        store = LedgerStore(tmp_path / "cache.db")
        try:
            store.record_segment("host-1/seg.jsonl", len(content), digest)
            assert store.rebuild_from_mirror(mirror) == 1
            assert store.processed_hashes() == {_event("a").hash}
        finally:
            store.close()

    def test_unverified_legacy_segment_replays_and_records_digest(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        content = _event("a").to_json() + "\n"
        mirror, _segment = self._mirror(tmp_path, content)
        store = LedgerStore(tmp_path / "cache.db")
        try:
            with caplog.at_level("WARNING"):
                assert store.rebuild_from_mirror(mirror) == 1
            assert "without a recorded digest or sidecar" in caplog.text
            recorded = store.get_segment("host-1/seg.jsonl")
            assert recorded is not None
            assert recorded["sha256"] == _hash(content)
        finally:
            store.close()

    def test_rejects_unsafe_paths_and_unusable_sidecars(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        mirror = tmp_path / "mirror"
        nested = mirror / "host-1" / "sub" / "seg.jsonl"
        nested.parent.mkdir(parents=True)
        _write_exact(nested, _event("nested").to_json() + "\n")

        bad_sidecar_segment = mirror / "host-1" / "bad.jsonl"
        _write_exact(bad_sidecar_segment, _event("bad").to_json() + "\n")
        bad_sidecar = bad_sidecar_segment.with_name("bad.jsonl.sha256")
        _write_exact(bad_sidecar, "not-a-digest\n")

        dir_sidecar_segment = mirror / "host-1" / "dir.jsonl"
        _write_exact(dir_sidecar_segment, _event("dir").to_json() + "\n")
        dir_sidecar_segment.with_name("dir.jsonl.sha256").mkdir()

        store = LedgerStore(tmp_path / "cache.db")
        try:
            with caplog.at_level("ERROR"):
                assert store.rebuild_from_mirror(mirror) == 0
            assert store.count() == 0
            assert "unsafe or unreadable local mirror segment" in caplog.text
            assert "invalid mirror sidecar checksum file" in caplog.text
            assert "cannot read mirror sidecar" in caplog.text
        finally:
            store.close()

    def test_rejects_escaping_symlink_segment(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        mirror = tmp_path / "mirror"
        host_dir = mirror / "host-1"
        host_dir.mkdir(parents=True)
        outside = tmp_path / "outside.jsonl"
        _write_exact(outside, _event("outside").to_json() + "\n")
        (host_dir / "seg.jsonl").symlink_to(outside)
        store = LedgerStore(tmp_path / "cache.db")
        try:
            with caplog.at_level("WARNING"):
                assert store.rebuild_from_mirror(mirror) == 0
            assert store.count() == 0
            assert "Skipping symlink or non-regular file" in caplog.text
        finally:
            store.close()

    def test_rejects_sidecar_escaping_symlink(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        content = _event("a").to_json() + "\n"
        mirror, segment = self._mirror(tmp_path, content)
        outside = tmp_path / "outside.sha256"
        _write_exact(outside, _hash(content) + "\n")
        segment.with_name(segment.name + ".sha256").symlink_to(outside)
        store = LedgerStore(tmp_path / "cache.db")
        try:
            with caplog.at_level("ERROR"):
                assert store.rebuild_from_mirror(mirror) == 0
            assert "escapes its root" in caplog.text
        finally:
            store.close()


class TestMirrorPathValidation:
    """本地镜像路径校验分支"""

    @pytest.mark.parametrize(
        "relative",
        [
            "",
            "/host-1/seg.jsonl",
            "host-1/seg\x00.jsonl",
            "host\\seg.jsonl",
        ],
    )
    def test_rejects_unsafe_paths(self, relative: str) -> None:
        with pytest.raises(ValueError, match="unsafe mirror path"):
            _validate_mirror_relative(relative)

    def test_rejects_wrong_depth_host_basename_and_suffix(self) -> None:
        with pytest.raises(ValueError, match="host_id"):
            _validate_mirror_relative("host-1/sub/seg.jsonl")
        with pytest.raises(ValueError, match="invalid mirror host id"):
            _validate_mirror_relative("../evil.jsonl")
        with pytest.raises(ValueError, match="invalid mirror segment name"):
            _validate_mirror_relative("host-1/..")
        with pytest.raises(ValueError, match="not portable"):
            _validate_mirror_relative("host-1/bad:name.jsonl")
        with pytest.raises(ValueError, match="must end with .jsonl"):
            _validate_mirror_relative("host-1/seg.txt")
        with pytest.raises(ValueError, match="must end with .jsonl"):
            _validate_mirror_relative("host-1/.jsonl")
        assert _validate_mirror_relative("host-1/seg.jsonl") == "host-1/seg.jsonl"


class TestChecksumParser:
    """边车摘要解析"""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("", None),
            ("   ", None),
            ("not-a-digest\n", None),
            ("A" * 64 + "\n", None),
            ("a" * 64 + "\n", "a" * 64),
            ("b" * 64 + "  seg.jsonl\n", "b" * 64),
        ],
    )
    def test_parse_checksum_digest(self, text: str, expected: str | None) -> None:
        assert parse_checksum_digest(text) == expected


class TestMirrorCrlf:
    """重建时对 CRLF 镜像段与摘要保持兼容"""

    def test_rebuild_accepts_crlf_segment_with_lf_digest(self, tmp_path) -> None:
        lf_content = _event("a").to_json() + "\n"
        crlf_content = lf_content.replace("\n", "\r\n")
        lf_digest = _hash(lf_content)
        crlf_digest = _hash(crlf_content)
        mirror = tmp_path / "mirror"
        segment = mirror / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        segment.write_bytes(crlf_content.encode("utf-8"))
        segment.with_name(segment.name + ".sha256").write_bytes(
            (lf_digest + "\n").encode("utf-8")
        )
        store = LedgerStore(tmp_path / "cache.db")
        try:
            store.record_segment("host-1/seg.jsonl", len(crlf_content), lf_digest)
            assert store.rebuild_from_mirror(mirror) == 1
            recorded = store.get_segment("host-1/seg.jsonl")
            assert recorded is not None
            assert recorded["sha256"] == crlf_digest
            assert store.processed_hashes() == {_event("a").hash}
        finally:
            store.close()

    def test_read_mirror_sidecar_uses_exact_newlines(
        self, tmp_path, monkeypatch
    ) -> None:
        import nas_photosync.storage.ledger_store as store_module

        lf_content = _event("a").to_json() + "\n"
        crlf_content = lf_content.replace("\n", "\r\n")
        digest = _hash(crlf_content)
        mirror = tmp_path / "mirror"
        segment = mirror / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        segment.write_bytes(crlf_content.encode("utf-8"))
        sidecar = segment.with_name(segment.name + ".sha256")
        sidecar.write_bytes((digest + "\r\n").encode("utf-8"))
        seen: list[str | None] = []
        real_fdopen = store_module.os.fdopen

        def spy(fd, *args, **kwargs):
            if kwargs.get("newline") == "":
                seen.append(kwargs.get("newline"))
            return real_fdopen(fd, *args, **kwargs)

        store = LedgerStore(tmp_path / "cache.db")
        try:
            monkeypatch.setattr(store_module.os, "fdopen", spy)
            assert store.rebuild_from_mirror(mirror) == 1
            assert seen and all(value == "" for value in seen)
        finally:
            store.close()


class TestLedgerSegmentResourceLimits:
    """账本段大小、行数与单行大小上限"""

    def test_apply_segment_file_size_limit_non_strict_and_strict(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        import nas_photosync.storage.ledger_store as store_module

        path = tmp_path / "seg.jsonl"
        _write_exact(path, _event("a").to_json() + "\n")
        monkeypatch.setattr(store_module, "MAX_LEDGER_SEGMENT_BYTES", 10)
        store = LedgerStore(tmp_path / "cache.db")
        try:
            with caplog.at_level("ERROR"):
                assert store.apply_segment_file(path) == 0
            assert "exceeds size limit" in caplog.text
            with pytest.raises(ValueError, match="exceeds size limit"):
                store.apply_segment_file(path, strict=True)
        finally:
            store.close()

    def test_apply_segment_file_line_and_line_byte_limits(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        import nas_photosync.storage.ledger_store as store_module

        path = tmp_path / "seg.jsonl"
        lines = [_event("a").to_json(), _event("b").to_json()]
        _write_exact(path, "\n".join(lines) + "\n")
        store = LedgerStore(tmp_path / "cache.db")
        try:
            monkeypatch.setattr(store_module, "MAX_LEDGER_SEGMENT_LINES", 1)
            with caplog.at_level("ERROR"):
                assert store.apply_segment_file(path) == 0
            assert "line limit" in caplog.text
            with pytest.raises(ValueError, match="line limit"):
                store.apply_segment_file(path, strict=True)

            monkeypatch.setattr(store_module, "MAX_LEDGER_SEGMENT_LINES", 100)
            monkeypatch.setattr(store_module, "MAX_LEDGER_LINE_BYTES", 5)
            with caplog.at_level("WARNING"):
                assert store.apply_segment_file(path) == 0
            assert "Skipping oversized ledger line" in caplog.text
            with pytest.raises(ValueError, match="exceeds 5 bytes"):
                store.apply_segment_file(path, strict=True)
        finally:
            store.close()

    def test_rebuild_skips_oversized_mirror_segment(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        import nas_photosync.storage.ledger_store as store_module

        mirror = tmp_path / "mirror"
        segment = mirror / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        _write_exact(segment, _event("a").to_json() + "\n")
        monkeypatch.setattr(store_module, "MAX_LEDGER_SEGMENT_BYTES", 10)
        store = LedgerStore(tmp_path / "cache.db")
        try:
            with caplog.at_level("ERROR"):
                assert store.rebuild_from_mirror(mirror) == 0
            assert "Skipping unsafe or unreadable" in caplog.text
            assert store.count() == 0
        finally:
            store.close()


def test_mirror_sidecar_size_limit(tmp_path, monkeypatch, caplog) -> None:
    """镜像边车读取前按小上限拒绝超大文件"""
    import nas_photosync.storage.ledger_store as store_module

    mirror = tmp_path / "mirror"
    segment = mirror / "host-1" / "seg.jsonl"
    segment.parent.mkdir(parents=True)
    content = _event("a").to_json() + "\n"
    _write_exact(segment, content)
    sidecar = segment.with_name(segment.name + ".sha256")
    _write_exact(sidecar, _hash(content) + "\n")
    monkeypatch.setattr(store_module, "MAX_LEDGER_SIDECAR_BYTES", 8)
    store = LedgerStore(tmp_path / "cache.db")
    try:
        with caplog.at_level("ERROR"):
            assert store.rebuild_from_mirror(mirror) == 0
        assert "mirror sidecar exceeds size limit" in caplog.text
    finally:
        store.close()
