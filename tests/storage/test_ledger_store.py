"""
本地账本缓存测试
"""

from __future__ import annotations

import hashlib

from nas_photosync.core.events import (
    EVENT_ADOPTED,
    EVENT_FORGOTTEN,
    EVENT_IGNORED,
    EVENT_UPLOADED,
    LedgerEvent,
    utc_now_iso,
)
from nas_photosync.storage.ledger_store import LedgerStore


def h(value: str) -> str:
    """生成测试用的 64 位 SHA-256"""
    return hashlib.sha256(value.encode()).hexdigest()


def make_event(
    value: str,
    *,
    event: str = EVENT_UPLOADED,
    rev: int = 1,
    name: str | None = None,
    tz: str | None = "Asia/Shanghai",
    taken_at: str | None = "2026-12-01T09:12:30Z",
    time_source: str | None = "exif",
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
        exif_time="2026-12-01T17:12:30",
        tz=tz,
        taken_at=taken_at,
        time_source=time_source,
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
        assert photo["tz"] == "Asia/Shanghai"
        assert photo["taken_at"] == "2026-12-01T09:12:30Z"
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
            exif_time="2026-12-01T17:12:30",
            tz=event.tz,
            taken_at=event.taken_at,
            time_source="container",
            kind="video",
        )
        store.apply_events([event])
        photo = store.get_photo(event.hash)
        assert photo is not None
        assert photo["kind"] == "video"
        location = store.audit_locations()[0]
        assert location["kind"] == "video"
        assert location["size"] == 2048
        assert location["taken_at"] == "2026-12-01T09:12:30Z"
        store.close()

    def test_old_database_gets_kind_column(self, tmp_path):
        """旧缓存缺少 kind 列时原地补齐"""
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
        assert "kind" in columns
        store.close()
