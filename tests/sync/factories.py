"""
同步测试共用构造器

为流水线、发现、校验与哈希阶段测试提供一致的照片、卡片、清单和流水线
替身。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from nas_photosync.media.scanner import PhotoFile
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.storage.manifest import ManifestEntry
from nas_photosync.sync.pipeline import SyncPipeline, SyncRequest


def make_photo(tmp_path: Path, name: str = "a.JPG") -> PhotoFile:
    """构造一张测试照片"""
    return PhotoFile(
        path=tmp_path / name,
        filename=name,
        size=100,
        modification_time=1000.0,
        modification_time_ns=1000_000_000_000,
        content_hash=None,
    )


def make_card(card_id: str = "linux-uuid:test-card") -> CardIdentity:
    """构造一个可靠卡片标识"""
    return CardIdentity(
        card_id=card_id,
        source="linux_uuid",
        reliable=True,
        total_bytes=1024,
    )


def make_entry(relpath: str, content_hash: str) -> ManifestEntry:
    """构造一条清单记录"""
    return ManifestEntry(
        card_id="linux-uuid:test-card",
        relpath=relpath,
        size=100,
        mtime_ns=1000,
        content_hash=content_hash,
        source="full_hash",
        verified_ts=None,
        first_seen_ts="2026-12-01T00:00:00Z",
        last_seen_ts="2026-12-01T00:00:00Z",
    )


def make_pipeline() -> SyncPipeline:
    """构造注入了 MagicMock 依赖的流水线"""
    deps = MagicMock()
    deps.config.fast_skip_known = "auto"
    deps.config.verify_sample = 50
    deps.config.full_hash_interval_days = 30
    deps.config.verified_ttl_days = 0
    deps.config.source_mount_point = ""
    deps.config.source_scan_roots = []
    deps.config.source_discovery = "auto"
    deps.config.source_card_id = "auto"
    deps.config.include_videos = True
    deps.host_id = "host-1"
    pipeline = SyncPipeline(deps)
    pipeline._request = SyncRequest()
    return pipeline
