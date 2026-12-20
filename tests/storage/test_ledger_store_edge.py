"""
账本缓存边缘情况测试
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

import nas_photosync.storage.ledger_store as ledger_store_module
from nas_photosync.storage.ledger_store import LedgerStore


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
            exif_time="2026-12-01T17:12:30",
            tz="Asia/Shanghai",
            taken_at="2026-12-01T09:12:30Z",
            time_source="exif",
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
