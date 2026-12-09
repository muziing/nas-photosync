"""
清单写入策略测试
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from snapsync.app.config import Config
from snapsync.media.scanner import PhotoFile
from snapsync.platforms.cardid import CardIdentity
from snapsync.storage.manifest import CardRecord, ManifestEntry
from snapsync.sync.fastskip import FastSkipPlan, TrustedMatch
from snapsync.sync.manifest_sync import (
    _card_capacity_mismatch,
    _ensure_card_record,
    _is_full_hash_overdue,
    _open_manifest,
    _update_manifest_after_scan,
    _update_manifest_hashed,
    _upsert_manifest_entry,
)


class TestManifestHelpers:
    """清单写入辅助函数测试"""

    def test_card_capacity_mismatch(self):
        """同一卡片标识容量明显不同视为克隆/异常卡"""
        record = CardRecord(
            card_id="linux-uuid:test-card",
            identity_source="linux_uuid",
            reliable=True,
            label="SD",
            total_bytes=1000,
            initialized=True,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
        same = CardIdentity(
            card_id="linux-uuid:test-card",
            source="linux_uuid",
            reliable=True,
            total_bytes=1000,
        )
        different = CardIdentity(
            card_id="linux-uuid:test-card",
            source="linux_uuid",
            reliable=True,
            total_bytes=2000,
        )
        assert _card_capacity_mismatch(record, same) is False
        assert _card_capacity_mismatch(record, different) is True

    def test_full_hash_overdue(self):
        """全量哈希提醒间隔判断"""
        assert _is_full_hash_overdue(None, 0) is False
        assert _is_full_hash_overdue(None, 30) is True
        assert _is_full_hash_overdue("2026-12-08T00:00:00Z", 30) is False
        assert _is_full_hash_overdue("2020-01-01T00:00:00Z", 30) is True

    def test_full_hash_overdue_invalid_timestamp(self):
        """非法时间戳不触发提醒"""
        assert _is_full_hash_overdue("not-a-time", 30) is False

    def test_full_hash_overdue_naive_timestamp(self):
        """无时区时间按 UTC 解释"""
        assert _is_full_hash_overdue("2020-01-01T00:00:00", 30) is True


class TestManifestWriters:
    """清单写入辅助函数分支测试"""

    def _card(self) -> CardIdentity:
        return CardIdentity(
            card_id="linux-uuid:test-card",
            source="linux_uuid",
            reliable=True,
            total_bytes=1024,
        )

    def test_open_manifest_missing_and_error(self, tmp_path, caplog):
        """dry-run 不创建清单；损坏清单回退 None"""
        import logging

        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["database"]["manifest_path"] = str(tmp_path / "manifest.db")

        assert _open_manifest(config, create=False) is None

        with patch(
            "snapsync.sync.manifest_sync.ManifestStore",
            side_effect=RuntimeError("cannot open"),
        ):
            with caplog.at_level(logging.ERROR):
                assert _open_manifest(config, create=True) is None

        assert "清单初始化失败" in caplog.text

    def test_ensure_card_record_skips_unreliable_card(self):
        """不可靠卡片不写入清单"""
        manifest = MagicMock()
        card = CardIdentity(card_id=None, source="unknown", reliable=False)

        _ensure_card_record(manifest, card, "2026-12-01T00:00:00Z")

        manifest.get_card.assert_not_called()
        manifest.upsert_card.assert_not_called()

    def test_ensure_card_record_updates_existing(self):
        """已有卡片记录时更新最近出现时间"""
        manifest = MagicMock()
        manifest.get_card.return_value = CardRecord(
            card_id="linux-uuid:test-card",
            identity_source="linux_uuid",
            reliable=True,
            label="OLD",
            total_bytes=1024,
            initialized=True,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )

        _ensure_card_record(manifest, self._card(), "2026-12-02T00:00:00Z")

        updated = manifest.upsert_card.call_args.args[0]
        assert updated.label == "OLD"
        assert updated.last_seen_ts == "2026-12-02T00:00:00Z"

    def test_upsert_entry_skips_card_without_id(self, tmp_path):
        """没有卡片 ID 时不写文件记录"""
        manifest = MagicMock()
        card = CardIdentity(card_id=None, source="unknown", reliable=True)
        photo = PhotoFile(
            path=tmp_path / "a.JPG",
            filename="a.JPG",
            size=1,
            modification_time=1.0,
        )

        _upsert_manifest_entry(
            manifest,
            card=card,
            mount_point=tmp_path,
            photo=photo,
            content_hash="a" * 64,
            source="full_hash",
            verified_ts=None,
            now="2026-12-01T00:00:00Z",
        )

        manifest.upsert_entry.assert_not_called()

    def test_upsert_entry_preserves_newer_verification(self, tmp_path):
        """已有更新的验证时间时不被旧值覆盖"""
        manifest = MagicMock()
        manifest.get_entry.return_value = ManifestEntry(
            card_id="linux-uuid:test-card",
            relpath="DCIM/100NZ502/a.JPG",
            size=1,
            mtime_ns=1,
            content_hash="a" * 64,
            source="full_hash",
            verified_ts="2026-12-05T00:00:00Z",
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
        photo = PhotoFile(
            path=tmp_path / "DCIM" / "100NZ502" / "a.JPG",
            filename="a.JPG",
            size=1,
            modification_time=1.0,
        )

        _upsert_manifest_entry(
            manifest,
            card=self._card(),
            mount_point=tmp_path,
            photo=photo,
            content_hash="a" * 64,
            source="full_hash",
            verified_ts="2026-12-01T00:00:00Z",
            now="2026-12-06T00:00:00Z",
        )

        entry = manifest.upsert_entry.call_args.args[0]
        assert entry.verified_ts == "2026-12-05T00:00:00Z"

    def test_hashed_skips_photo_without_hash(self, tmp_path):
        """未计算哈希的照片不会写入清单"""
        manifest = MagicMock()
        photo = PhotoFile(
            path=tmp_path / "a.JPG",
            filename="a.JPG",
            size=1,
            modification_time=1.0,
            content_hash=None,
        )

        _update_manifest_hashed(
            manifest,
            card=self._card(),
            mount_point=tmp_path,
            photos=[photo],
            now="2026-12-01T00:00:00Z",
        )

        manifest.upsert_entry.assert_not_called()

    def test_update_after_scan_noops_for_missing_manifest(self):
        """清单不可用或卡片不可靠时不做任何写入"""
        _update_manifest_after_scan(
            None,
            card=CardIdentity(card_id=None, source="unknown", reliable=False),
            mount_point=Path("/tmp"),
            plan=FastSkipPlan(),
            hashed_photos=[],
            now="2026-12-01T00:00:00Z",
            full_hash=False,
        )

        manifest = MagicMock()
        _update_manifest_after_scan(
            manifest,
            card=CardIdentity(card_id=None, source="unknown", reliable=False),
            mount_point=Path("/tmp"),
            plan=FastSkipPlan(),
            hashed_photos=[],
            now="2026-12-01T00:00:00Z",
            full_hash=False,
        )
        manifest.mark_initialized.assert_not_called()

    def test_update_after_scan_marks_initialized_and_full_hash(self, tmp_path):
        """正常扫描结束会初始化卡片并记录全量哈希时间"""
        manifest = MagicMock()
        manifest.get_card.return_value = None
        manifest.get_entry.return_value = None
        photo = PhotoFile(
            path=tmp_path / "a.JPG",
            filename="a.JPG",
            size=1,
            modification_time=1.0,
            content_hash="a" * 64,
        )
        plan = FastSkipPlan(
            trusted=[
                TrustedMatch(
                    photo=photo,
                    relpath="a.JPG",
                    content_hash="a" * 64,
                    source="full_hash",
                    verified_ts=None,
                )
            ]
        )

        _update_manifest_after_scan(
            manifest,
            card=self._card(),
            mount_point=tmp_path,
            plan=plan,
            hashed_photos=[photo],
            now="2026-12-01T00:00:00Z",
            full_hash=True,
        )

        manifest.mark_initialized.assert_called_once()
        manifest.mark_full_hash.assert_called_once()
