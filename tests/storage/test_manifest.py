"""本地卡片清单测试"""

from __future__ import annotations

import sqlite3
from unittest.mock import patch

import pytest

import nas_photosync.storage.manifest as manifest_module
from nas_photosync.storage.manifest import CardRecord, ManifestEntry, ManifestStore
from nas_photosync.storage.sqlite import connect as real_connect


def make_card(card_id: str = "card-1", initialized: bool = True) -> CardRecord:
    """构造卡片记录"""
    return CardRecord(
        card_id=card_id,
        identity_source="linux_uuid",
        reliable=True,
        label="SD",
        total_bytes=1024,
        initialized=initialized,
        first_seen_ts="2026-12-01T00:00:00Z",
        last_seen_ts="2026-12-01T00:00:00Z",
    )


def make_entry(
    relpath: str,
    *,
    card_id: str = "card-1",
    content_hash: str | None = "a" * 64,
    verified_ts: str | None = "2026-12-01T00:00:00Z",
    mtime_ns: int = 100,
) -> ManifestEntry:
    """构造文件记录"""
    return ManifestEntry(
        card_id=card_id,
        relpath=relpath,
        size=100,
        mtime_ns=mtime_ns,
        content_hash=content_hash,
        source="full_hash",
        verified_ts=verified_ts,
        first_seen_ts="2026-12-01T00:00:00Z",
        last_seen_ts="2026-12-01T00:00:00Z",
    )


class TestManifestStore:
    """ManifestStore 基础行为"""

    def test_card_and_entry_roundtrip(self, tmp_path):
        """卡片和文件记录可以写入并读回"""
        store = ManifestStore(tmp_path / "manifest.db")
        store.upsert_card(make_card())
        store.upsert_entry(make_entry("DCIM/100NZ502/DSC_0001.JPG"))

        card = store.get_card("card-1")
        entry = store.get_entry("card-1", "DCIM/100NZ502/DSC_0001.JPG")

        assert card is not None
        assert card.initialized is True
        assert entry is not None
        assert entry.content_hash == "a" * 64
        assert store.count_entries("card-1") == 1
        store.close()

    def test_upsert_preserves_first_seen(self, tmp_path):
        """更新记录时保留 first_seen_ts"""
        store = ManifestStore(tmp_path / "manifest.db")
        store.upsert_card(make_card())
        store.upsert_entry(make_entry("a.JPG"))
        updated = make_entry("a.JPG", content_hash="b" * 64)
        store.upsert_entry(
            ManifestEntry(
                card_id=updated.card_id,
                relpath=updated.relpath,
                size=updated.size,
                mtime_ns=updated.mtime_ns,
                content_hash=updated.content_hash,
                source=updated.source,
                verified_ts=None,
                first_seen_ts="2026-12-02T00:00:00Z",
                last_seen_ts="2026-12-02T00:00:00Z",
            )
        )

        entry = store.get_entry("card-1", "a.JPG")
        assert entry is not None
        assert entry.content_hash == "b" * 64
        assert entry.verified_ts is None
        assert entry.first_seen_ts == "2026-12-01T00:00:00Z"
        store.close()

    def test_mark_verified_and_unverified(self, tmp_path):
        """验证状态可以更新和整体清除"""
        store = ManifestStore(tmp_path / "manifest.db")
        store.upsert_card(make_card())
        store.upsert_entry(make_entry("a.JPG", verified_ts=None))

        store.mark_verified("card-1", "a.JPG", "c" * 64, "2026-12-03T00:00:00Z")
        entry = store.get_entry("card-1", "a.JPG")
        assert entry is not None
        assert entry.content_hash == "c" * 64
        assert entry.verified_ts == "2026-12-03T00:00:00Z"

        store.mark_card_unverified("card-1")
        entry = store.get_entry("card-1", "a.JPG")
        assert entry is not None
        assert entry.verified_ts is None
        store.close()

    def test_select_verification_batch_prefers_unverified_then_oldest(self, tmp_path):
        """滚动校验优先未验证，其次最久未验证"""
        store = ManifestStore(tmp_path / "manifest.db")
        store.upsert_card(make_card())
        store.upsert_entry(make_entry("new.JPG", verified_ts="2026-12-05T00:00:00Z"))
        store.upsert_entry(make_entry("old.JPG", verified_ts="2026-12-01T00:00:00Z"))
        store.upsert_entry(make_entry("never.JPG", verified_ts=None))

        batch = store.select_verification_batch("card-1", 2)
        assert [entry.relpath for entry in batch] == ["never.JPG", "old.JPG"]
        store.close()

    def test_select_verification_batch_filters_relpaths(self, tmp_path):
        """滚动校验可以限制在 trusted 路径集合内"""
        store = ManifestStore(tmp_path / "manifest.db")
        store.upsert_card(make_card())
        store.upsert_entry(make_entry("a.JPG", verified_ts=None))
        store.upsert_entry(make_entry("b.JPG", verified_ts=None))

        batch = store.select_verification_batch("card-1", 10, {"b.JPG"})
        assert [entry.relpath for entry in batch] == ["b.JPG"]
        store.close()

    def test_entry_lookup_is_case_insensitive(self, tmp_path):
        """Windows 小写键与 Linux 原始大小写键可以互相命中"""
        store = ManifestStore(tmp_path / "manifest.db")
        store.upsert_card(make_card())
        store.upsert_entry(make_entry("DCIM/100NZ502/DSC_0001.JPG"))

        entry = store.get_entry("card-1", "dcim/100nz502/dsc_0001.jpg")

        assert entry is not None
        assert entry.relpath == "DCIM/100NZ502/DSC_0001.JPG"
        store.close()

    def test_upsert_reuses_case_variant_row(self, tmp_path):
        """不同大小写写入不会产生重复清单行"""
        store = ManifestStore(tmp_path / "manifest.db")
        store.upsert_card(make_card())
        store.upsert_entry(make_entry("DCIM/100NZ502/DSC_0001.JPG"))
        store.upsert_entry(
            make_entry(
                "dcim/100nz502/dsc_0001.jpg",
                content_hash="b" * 64,
                verified_ts=None,
            )
        )

        entry = store.get_entry("card-1", "DCIM/100NZ502/DSC_0001.JPG")

        assert store.count_entries("card-1") == 1
        assert entry is not None
        assert entry.content_hash == "b" * 64
        assert entry.verified_ts is None
        assert entry.first_seen_ts == "2026-12-01T00:00:00Z"
        store.close()

    def test_touch_and_mark_verified_are_case_insensitive(self, tmp_path):
        """touch / mark_verified 使用不同大小写也能命中同一行"""
        store = ManifestStore(tmp_path / "manifest.db")
        store.upsert_card(make_card())
        store.upsert_entry(make_entry("DCIM/100NZ502/DSC_0001.JPG"))

        store.touch_entry(
            "card-1",
            "dcim/100nz502/dsc_0001.jpg",
            ts="2026-12-02T00:00:00Z",
        )
        store.mark_verified(
            "card-1",
            "dcim/100nz502/dsc_0001.jpg",
            "c" * 64,
            ts="2026-12-03T00:00:00Z",
        )

        entry = store.get_entry("card-1", "DCIM/100NZ502/DSC_0001.JPG")
        assert entry is not None
        assert entry.content_hash == "c" * 64
        assert entry.verified_ts == "2026-12-03T00:00:00Z"
        assert entry.last_seen_ts == "2026-12-03T00:00:00Z"
        store.close()

    def test_verification_filter_is_case_insensitive(self, tmp_path):
        """滚动校验的 relpath 过滤不区分大小写"""
        store = ManifestStore(tmp_path / "manifest.db")
        store.upsert_card(make_card())
        store.upsert_entry(make_entry("DCIM/100NZ502/DSC_0001.JPG"))

        batch = store.select_verification_batch(
            "card-1",
            10,
            {"dcim/100nz502/dsc_0001.jpg"},
        )

        assert [entry.relpath for entry in batch] == ["DCIM/100NZ502/DSC_0001.JPG"]
        store.close()

    def test_ambiguous_case_rows_are_treated_as_miss(self, tmp_path):
        """清单已有仅大小写不同的多行时按未命中处理"""
        store = ManifestStore(tmp_path / "manifest.db")
        store.upsert_card(make_card())
        store.upsert_entry(make_entry("DCIM/100NZ502/DSC_0001.JPG"))
        store._conn.execute(
            """
            INSERT INTO card_files
            (card_id, relpath, size, mtime_ns, content_hash, source,
             verified_ts, first_seen_ts, last_seen_ts)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "card-1",
                "dcim/100nz502/dsc_0001.jpg",
                100,
                100,
                "d" * 64,
                "full_hash",
                None,
                "2026-12-01T00:00:00Z",
                "2026-12-01T00:00:00Z",
            ),
        )
        store._conn.commit()

        assert store.get_entry("card-1", "DCIM/100NZ502/DSC_0001.JPG") is not None
        assert store.get_entry("card-1", "dcim/100nz502/dsc_0001.jpg") is not None
        assert store.get_entry("card-1", "Dcim/100Nz502/Dsc_0001.Jpg") is None
        store.close()

    def test_delete_card_cascades(self, tmp_path):
        """删除卡片时级联删除文件记录"""
        store = ManifestStore(tmp_path / "manifest.db")
        store.upsert_card(make_card())
        store.upsert_entry(make_entry("a.JPG"))
        store.delete_card("card-1")
        assert store.get_card("card-1") is None
        assert store.count_entries("card-1") == 0
        store.close()

    def test_corrupt_database_is_backed_up_and_rebuilt(self, tmp_path):
        """损坏的清单会备份并重建"""
        path = tmp_path / "manifest.db"
        path.write_bytes(b"not a sqlite database")
        path.chmod(0o600)

        store = ManifestStore(path)
        assert store.count_cards() == 0
        backups = list(tmp_path.glob("manifest.db.corrupt.*"))
        assert backups
        store.close()

    def test_context_manager_closes_store(self, tmp_path):
        """上下文管理器退出时关闭连接"""
        path = tmp_path / "manifest.db"
        with ManifestStore(path) as store:
            store.upsert_card(make_card())
            assert store.count_cards() == 1

    def test_rejects_newer_schema_version(self, tmp_path):
        """schema version is too new时拒绝打开，避免错误写入"""
        path = tmp_path / "manifest.db"
        conn = sqlite3.connect(path)
        conn.execute("PRAGMA user_version = 2")
        conn.commit()
        conn.close()
        path.chmod(0o600)

        with pytest.raises(RuntimeError, match="schema version is too new"):
            ManifestStore(path)

    def test_corrupt_database_close_error_is_ignored(self, tmp_path):
        """损坏数据库关闭失败不影响重建"""

        class FakeConnection:
            def executescript(self, _script: str) -> None:
                raise sqlite3.DatabaseError("corrupt")

            def close(self) -> None:
                raise sqlite3.Error("close failed")

        calls = 0

        def fake_connect(path):
            nonlocal calls
            calls += 1
            if calls == 1:
                return FakeConnection()
            return real_connect(path)

        with patch.object(manifest_module, "connect", side_effect=fake_connect):
            store = ManifestStore(tmp_path / "manifest.db")

        assert store.count_cards() == 0
        store.close()

    def test_timestamp_helpers_default_to_now(self, tmp_path):
        """未显式传入时间时使用当前 UTC 时间"""
        store = ManifestStore(tmp_path / "manifest.db")
        store.upsert_card(make_card())
        store.upsert_entry(make_entry("a.JPG"))

        store.mark_initialized("card-1")
        store.mark_full_hash("card-1", "2026-12-01T00:00:00Z")
        store.touch_card("card-1")
        store.touch_entry("card-1", "a.JPG")

        card = store.get_card("card-1")
        entry = store.get_entry("card-1", "a.JPG")
        assert card is not None and card.last_seen_ts
        assert entry is not None and entry.last_seen_ts
        store.close()

    def test_select_verification_batch_zero_limit(self, tmp_path):
        """limit=0 时返回空批次"""
        store = ManifestStore(tmp_path / "manifest.db")
        assert store.select_verification_batch("card-1", 0) == []
        store.close()
