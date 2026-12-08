"""
清单写入策略测试
"""

from __future__ import annotations

from snapsync.platforms.cardid import CardIdentity
from snapsync.storage.manifest import CardRecord
from snapsync.sync.manifest_sync import (
    _card_capacity_mismatch,
    _is_full_hash_overdue,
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
