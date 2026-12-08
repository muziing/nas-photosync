"""本地卡片清单测试"""

from __future__ import annotations

from snapsync.storage.manifest import CardRecord, ManifestEntry, ManifestStore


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

        store = ManifestStore(path)
        assert store.count_cards() == 0
        backups = list(tmp_path.glob("manifest.db.corrupt.*"))
        assert backups
        store.close()
