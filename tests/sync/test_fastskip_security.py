"""
快速跳过信任边界安全测试

覆盖 L0 条目必须经过完整哈希确认（``verified_ts``）、可选 TTL 时间窗口、
清单权限异常降级、同大小同 mtime 替换后的残余风险，以及用户显式选择
全量哈希时的行为。
"""

from __future__ import annotations

import hashlib
import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from nas_photosync.app.config import Config
from nas_photosync.core.events import EVENT_UPLOADED, LedgerEvent
from nas_photosync.core.fsutil import InsecurePrivatePathError
from nas_photosync.core.photo import PhotoFile
from nas_photosync.core.results import SyncStatus
from nas_photosync.media.scanner import PhotoScanner
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.storage.manifest import CardRecord, ManifestEntry, ManifestStore
from nas_photosync.sync.fastskip import (
    FastSkipSettings,
    classify_photos,
    normalize_relpath,
    photo_mtime_ns,
)
from nas_photosync.sync.pipeline import SyncRequest
from nas_photosync.sync.verify import verify_samples
from tests.sync.factories import make_pipeline

CARD_ID = "linux-uuid:test-card"
HASH_OLD = hashlib.sha256(b"AAAA").hexdigest()
HASH_NEW = hashlib.sha256(b"BBBB").hexdigest()

posix_only = pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX permission and symlink semantics are required",
)


def _iso_ago(days: int) -> str:
    """返回若干天前的 UTC ISO 时间戳"""
    moment = datetime.now(UTC) - timedelta(days=days)
    return moment.isoformat().replace("+00:00", "Z")


def _card() -> CardIdentity:
    """可靠相机卡身份"""
    return CardIdentity(
        card_id=CARD_ID,
        source="linux_uuid",
        reliable=True,
        total_bytes=1024,
    )


def _settings(
    *,
    full_hash: bool = False,
    verify_sample: int = 0,
    verified_ttl_days: int = 0,
) -> FastSkipSettings:
    """构造快速跳过参数"""
    return FastSkipSettings(
        enabled=True,
        full_hash=full_hash,
        verify_sample=verify_sample,
        verified_ttl_days=verified_ttl_days,
    )


def _make_card_env(
    tmp_path: Path,
    *,
    manifest_path: Path | None = None,
) -> tuple[Path, list[PhotoFile], ManifestStore]:
    """创建带一张真实媒体文件的卡片与清单"""
    card_root = tmp_path / "card"
    dcf = card_root / "DCIM" / "100TEST"
    dcf.mkdir(parents=True)
    photo_path = dcf / "IMG_0001.JPG"
    photo_path.write_bytes(b"AAAA")
    photos = PhotoScanner(include_videos=True).scan_directory(card_root)
    assert len(photos) == 1
    photo = photos[0]
    store = ManifestStore(manifest_path or tmp_path / "manifest.db")
    store.upsert_card(
        CardRecord(
            card_id=CARD_ID,
            identity_source="linux_uuid",
            reliable=True,
            label="SD",
            total_bytes=1024,
            initialized=True,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
    )
    store.upsert_entry(
        ManifestEntry(
            card_id=CARD_ID,
            relpath=normalize_relpath(photo.path, card_root),
            size=photo.size,
            mtime_ns=photo_mtime_ns(photo),
            content_hash=HASH_OLD,
            source="full_hash",
            verified_ts=_iso_ago(1),
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
    )
    return card_root, photos, store


def _replace_same_size_and_mtime(path: Path, data: bytes) -> int:
    """用同长度内容替换文件并恢复原 mtime_ns"""
    info = path.stat()
    path.write_bytes(data)
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    after = path.stat()
    assert after.st_size == info.st_size
    assert after.st_mtime_ns == info.st_mtime_ns
    return info.st_mtime_ns


def _classify(
    photos: list[PhotoFile],
    *,
    mount_point: Path,
    store: ManifestStore,
    settings: FastSkipSettings,
    processed_hashes: set[str] | None = None,
    processed_metadata: list | None = None,
    now: datetime | None = None,
):
    """调用分类器并传入固定 EXIF 读取器"""
    return classify_photos(
        photos,
        mount_point=mount_point,
        card=_card(),
        manifest=store,
        processed_metadata=processed_metadata or [],
        processed_hashes=processed_hashes
        if processed_hashes is not None
        else {HASH_OLD},
        settings=settings,
        exif_reader=lambda _path: None,
        now=now,
    )


def test_same_size_same_mtime_replacement_residual_risk_and_full_hash(
    tmp_path: Path,
) -> None:
    """同大小同 mtime 替换可骗过 L0 与滚动校验，但 full-hash 能识别新内容"""
    card_root, photos, store = _make_card_env(tmp_path)
    try:
        # 替换为同长度、同 mtime 的不同内容；重扫得到新快照
        photo_path = photos[0].path
        _replace_same_size_and_mtime(photo_path, b"BBBB")
        replaced = PhotoScanner(include_videos=True).scan_directory(card_root)
        assert len(replaced) == 1
        assert replaced[0].content_hash is None

        # 默认 L0 仍信任旧哈希，这是元数据快速跳过的已知残余风险
        default_plan = _classify(
            replaced, mount_point=card_root, store=store, settings=_settings()
        )
        assert [match.photo for match in default_plan.trusted] == replaced
        assert default_plan.trusted[0].content_hash == HASH_OLD
        assert default_plan.candidates == []
        assert default_plan.reasons.get("l0") == 1

        # 滚动校验实际读取内容后发现不一致，整卡回退全量哈希
        verify_photos = PhotoScanner(include_videos=True).scan_directory(card_root)
        verify_plan = _classify(
            verify_photos,
            mount_point=card_root,
            store=store,
            settings=_settings(verify_sample=1),
        )
        assert verify_plan.verification
        scanner = PhotoScanner(include_videos=True)
        checked_plan, full_hash_effective = verify_samples(
            verify_plan,
            _card(),
            verify_photos,
            scanner=scanner,
            manifest=store,
            force_full_hash=False,
        )
        assert full_hash_effective is True
        assert checked_plan.reasons.get("verification_mismatch") == 1
        assert checked_plan.candidates == verify_photos
        entry = store.get_entry(
            CARD_ID,
            normalize_relpath(photo_path, card_root),
        )
        assert entry is not None
        assert entry.verified_ts is None

        # 用户选择全量哈希时忽略 L0，重新计算完整 SHA-256 得到新内容哈希
        full_photos = PhotoScanner(include_videos=True).scan_directory(card_root)
        full_plan = _classify(
            full_photos,
            mount_point=card_root,
            store=store,
            settings=_settings(full_hash=True),
        )
        assert full_plan.trusted == []
        assert full_plan.candidates == full_photos
        assert full_plan.reasons.get("full_hash") == 1
        scanner.calculate_hashes(full_plan.candidates)
        assert full_plan.candidates[0].content_hash == HASH_NEW
        assert HASH_NEW != HASH_OLD
    finally:
        store.close()


@pytest.mark.parametrize(
    ("verified_ts", "expected_reason"),
    [
        (None, "manifest_unverified"),
        ("not-a-timestamp", "manifest_verified_invalid"),
    ],
)
def test_l0_requires_valid_verified_timestamp(
    tmp_path: Path,
    verified_ts: str | None,
    expected_reason: str,
) -> None:
    """缺少或非法 verified_ts 的清单条目不能走 L0"""
    card_root, photos, store = _make_card_env(tmp_path)
    try:
        photo = photos[0]
        store.upsert_entry(
            ManifestEntry(
                card_id=CARD_ID,
                relpath=normalize_relpath(photo.path, card_root),
                size=photo.size,
                mtime_ns=photo_mtime_ns(photo),
                content_hash=HASH_OLD,
                source="full_hash",
                verified_ts=verified_ts,
                first_seen_ts="2026-12-01T00:00:00Z",
                last_seen_ts="2026-12-01T00:00:00Z",
            )
        )

        plan = _classify(
            photos, mount_point=card_root, store=store, settings=_settings()
        )

        assert plan.trusted == []
        assert plan.candidates == photos
        assert plan.reasons.get(expected_reason) == 1
    finally:
        store.close()


def test_l0_rejects_ambiguous_case_duplicate_manifest_keys(tmp_path: Path) -> None:
    """清单中存在仅大小写不同的重复键时不按 L0 信任"""
    card_root, photos, store = _make_card_env(tmp_path)
    try:
        photo = photos[0]
        # 先清空按平台规则写入的初始条目，确保下面得到两条仅大小写不同的行
        with store._conn:
            store._conn.execute("DELETE FROM card_files WHERE card_id = ?", (CARD_ID,))
        store.upsert_entry(
            ManifestEntry(
                card_id=CARD_ID,
                relpath="DCIM/100TEST/IMG_0001.JPG",
                size=photo.size,
                mtime_ns=photo_mtime_ns(photo),
                content_hash=HASH_OLD,
                source="full_hash",
                verified_ts=_iso_ago(1),
                first_seen_ts="2026-12-01T00:00:00Z",
                last_seen_ts="2026-12-01T00:00:00Z",
            )
        )
        # 模拟历史异常数据：仅大小写不同的重复行（upsert 本身会合并）
        with store._conn:
            store._conn.execute(
                """
                INSERT INTO card_files
                (card_id, relpath, size, mtime_ns, content_hash, source,
                 verified_ts, first_seen_ts, last_seen_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    CARD_ID,
                    "dcim/100test/img_0001.jpg",
                    photo.size,
                    photo_mtime_ns(photo),
                    HASH_OLD,
                    "full_hash",
                    _iso_ago(1),
                    "2026-12-01T00:00:00Z",
                    "2026-12-01T00:00:00Z",
                ),
            )

        plan = _classify(
            photos, mount_point=card_root, store=store, settings=_settings()
        )

        assert plan.trusted == []
        assert plan.reasons.get("manifest_missing_entry") == 1
    finally:
        store.close()


def test_l0_rejects_far_future_verified_timestamp(tmp_path: Path) -> None:
    """明显超前当前时间的 verified_ts 不能绕过 TTL 或直接获得信任"""
    card_root, photos, store = _make_card_env(tmp_path)
    try:
        photo = photos[0]
        store.upsert_entry(
            ManifestEntry(
                card_id=CARD_ID,
                relpath=normalize_relpath(photo.path, card_root),
                size=photo.size,
                mtime_ns=photo_mtime_ns(photo),
                content_hash=HASH_OLD,
                source="full_hash",
                verified_ts="9999-01-01T00:00:00Z",
                first_seen_ts="2026-12-01T00:00:00Z",
                last_seen_ts="2026-12-01T00:00:00Z",
            )
        )

        plan = _classify(
            photos, mount_point=card_root, store=store, settings=_settings()
        )

        assert plan.trusted == []
        assert plan.candidates == photos
        assert plan.reasons.get("manifest_verified_invalid") == 1
    finally:
        store.close()


@posix_only
def test_pipeline_disables_fast_skip_when_cache_permissions_untrusted(
    tmp_path: Path, caplog
) -> None:
    """清单正常但 cache.db 权限过宽时 pipeline 回退全量哈希"""
    card_root, photos, manifest = _make_card_env(tmp_path)
    cache_path = tmp_path / "cache.db"
    ledger = LedgerStore(cache_path)
    ledger.close()
    os.chmod(cache_path, 0o644)
    reopened = LedgerStore(cache_path)
    try:
        assert reopened.permission_anomalies
        assert reopened.trusted_permissions is False
        assert manifest.trusted_permissions is True

        pipeline = make_pipeline()
        pipeline._store = reopened
        pipeline._manifest = manifest
        pipeline._processed = {HASH_OLD}
        pipeline._processed_metadata = []
        pipeline._request = SyncRequest()
        with caplog.at_level("WARNING"):
            plan = pipeline._build_plan(card_root, _card(), photos)

        assert plan.trusted == []
        assert plan.candidates == photos
        assert plan.reasons.get("ledger_cache_permissions_untrusted") == 1
        assert "Ledger cache is untrusted" in caplog.text
    finally:
        reopened.close()
        manifest.close()


@posix_only
def test_pipeline_cache_anomaly_with_manifest_in_other_directory(
    tmp_path: Path,
) -> None:
    """state.manifest 指向其他目录时，cache.db 权限异常仍禁用快速跳过"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["state"]["dir"] = str(tmp_path / "state")
    config._config["state"]["manifest"] = str(
        tmp_path / "manifest-elsewhere" / "manifest.db"
    )
    assert config.manifest_path != config.database_path.with_name("manifest.db")

    card_root, photos, manifest = _make_card_env(
        tmp_path,
        manifest_path=config.manifest_path,
    )
    ledger = LedgerStore(config.database_path)
    ledger.close()
    os.chmod(config.database_path, 0o644)
    reopened = LedgerStore(config.database_path)
    try:
        assert manifest.trusted_permissions is True
        assert reopened.trusted_permissions is False

        pipeline = make_pipeline()
        pipeline.deps.config = config
        pipeline._store = reopened
        pipeline._manifest = manifest
        pipeline._processed = {HASH_OLD}
        pipeline._processed_metadata = []
        pipeline._request = SyncRequest()
        plan = pipeline._build_plan(card_root, _card(), photos)

        assert plan.trusted == []
        assert plan.candidates == photos
        assert plan.reasons.get("ledger_cache_permissions_untrusted") == 1
    finally:
        reopened.close()
        manifest.close()


@posix_only
def test_prepare_ledger_dry_run_untrusted_cache_ignores_local_processed(
    tmp_path: Path,
) -> None:
    """dry-run 遇到不可信缓存时先清空再严格只读拉取并忽略局部注入"""
    cache_path = tmp_path / "cache.db"
    ledger = LedgerStore(cache_path)
    ledger.apply_events(
        [
            LedgerEvent(
                event=EVENT_UPLOADED,
                hash=HASH_OLD,
                rev=1,
                host="evil",
                ts="2026-12-01T00:00:00Z",
                name="evil.JPG",
                size=4,
                src="IMG_0001.JPG",
                exif_time="2026-12-01T17:12:30",
                tz="Asia/Shanghai",
                taken_at="2026-12-01T09:12:30Z",
                time_source="exif",
            )
        ]
    )
    ledger.close()
    os.chmod(cache_path, 0o644)
    reopened = LedgerStore(cache_path)
    try:
        assert reopened.trusted_permissions is False
        pipeline = make_pipeline()
        pipeline._store = reopened
        pipeline._ledger = MagicMock()
        pipeline._ledger.pull.return_value = 0
        pipeline._ledger.known_host_ids.return_value = {"host-1"}
        pipeline.deps.backend.check_known_host.return_value = True
        pipeline._request = SyncRequest(dry_run=True)

        assert pipeline._prepare_ledger() is None
        assert pipeline._processed == set()
        assert pipeline._processed_metadata == []
        pipeline._ledger.pull.assert_called_once_with(strict=True, read_only=True)
    finally:
        reopened.close()


@posix_only
def test_prepare_ledger_after_prior_tightening_still_rebuilds(
    tmp_path: Path,
) -> None:
    """先打开收紧权限后，重开 sync 仍按不可信缓存严格重建而非信任注入行"""
    cache_path = tmp_path / "cache.db"
    ledger = LedgerStore(cache_path)
    ledger.apply_events(
        [
            LedgerEvent(
                event=EVENT_UPLOADED,
                hash=HASH_OLD,
                rev=1,
                host="evil",
                ts="2026-12-01T00:00:00Z",
                name="evil.JPG",
                size=4,
                src="IMG_0001.JPG",
                exif_time="2026-12-01T17:12:30",
                tz="Asia/Shanghai",
                taken_at="2026-12-01T09:12:30Z",
                time_source="exif",
            )
        ]
    )
    ledger.close()
    os.chmod(cache_path, 0o644)
    first = LedgerStore(cache_path)
    assert first.trusted_permissions is False
    first.close()

    reopened = LedgerStore(cache_path)
    try:
        assert reopened.trusted_permissions is False
        assert reopened.processed_hashes() == set()
        pipeline = make_pipeline()
        pipeline._store = reopened
        pipeline._ledger = MagicMock()
        pipeline._ledger.pull.return_value = 0
        pipeline._ledger.known_host_ids.return_value = {"host-1"}
        pipeline.deps.backend.check_known_host.return_value = True
        pipeline._request = SyncRequest()

        assert pipeline._prepare_ledger() is None
        assert pipeline._processed == set()
        pipeline._ledger.pull.assert_called_once_with(strict=True, read_only=False)
    finally:
        reopened.close()

    after = LedgerStore(cache_path)
    try:
        assert after.trusted_permissions is True
        assert after.processed_hashes() == set()
    finally:
        after.close()


@posix_only
def test_prepare_ledger_dry_run_untrusted_failure_keeps_marker(
    tmp_path: Path,
) -> None:
    """dry-run 严格拉取失败时保持不可信标记，后续仍不得信任缓存"""
    cache_path = tmp_path / "cache.db"
    ledger = LedgerStore(cache_path)
    ledger.apply_events(
        [
            LedgerEvent(
                event=EVENT_UPLOADED,
                hash=HASH_OLD,
                rev=1,
                host="evil",
                ts="2026-12-01T00:00:00Z",
                name="evil.JPG",
                size=4,
                src="IMG_0001.JPG",
                exif_time="2026-12-01T17:12:30",
                tz="Asia/Shanghai",
                taken_at="2026-12-01T09:12:30Z",
                time_source="exif",
            )
        ]
    )
    ledger.close()
    os.chmod(cache_path, 0o644)
    reopened = LedgerStore(cache_path)
    try:
        pipeline = make_pipeline()
        pipeline._store = reopened
        pipeline._ledger = MagicMock()
        pipeline._ledger.pull.side_effect = RuntimeError("offline")
        pipeline.deps.backend.check_known_host.return_value = True
        pipeline._request = SyncRequest(dry_run=True)

        result = pipeline._prepare_ledger()
        assert result is not None
        assert result.status is SyncStatus.NAS_UNREACHABLE
    finally:
        reopened.close()

    again = LedgerStore(cache_path)
    try:
        assert again.trusted_permissions is False
        assert again.processed_hashes() == set()
    finally:
        again.close()


def test_l0_verified_ttl_rejects_stale_and_accepts_recent(tmp_path: Path) -> None:
    """配置 TTL 后，过期 verified 条目回退，近期条目仍可 L0"""
    card_root, photos, store = _make_card_env(tmp_path)
    try:
        photo = photos[0]
        now = datetime.now(UTC)
        stale_ts = (now - timedelta(days=31)).isoformat().replace("+00:00", "Z")
        store.upsert_entry(
            ManifestEntry(
                card_id=CARD_ID,
                relpath=normalize_relpath(photo.path, card_root),
                size=photo.size,
                mtime_ns=photo_mtime_ns(photo),
                content_hash=HASH_OLD,
                source="full_hash",
                verified_ts=stale_ts,
                first_seen_ts="2026-12-01T00:00:00Z",
                last_seen_ts="2026-12-01T00:00:00Z",
            )
        )

        stale_plan = _classify(
            photos,
            mount_point=card_root,
            store=store,
            settings=_settings(verified_ttl_days=30),
            now=now,
        )
        assert stale_plan.trusted == []
        assert stale_plan.reasons.get("manifest_verified_stale") == 1

        fresh_ts = (now - timedelta(days=1)).isoformat().replace("+00:00", "Z")
        store.upsert_entry(
            ManifestEntry(
                card_id=CARD_ID,
                relpath=normalize_relpath(photo.path, card_root),
                size=photo.size,
                mtime_ns=photo_mtime_ns(photo),
                content_hash=HASH_OLD,
                source="full_hash",
                verified_ts=fresh_ts,
                first_seen_ts="2026-12-01T00:00:00Z",
                last_seen_ts="2026-12-01T00:00:00Z",
            )
        )
        fresh_plan = _classify(
            photos,
            mount_point=card_root,
            store=store,
            settings=_settings(verified_ttl_days=30),
            now=now,
        )
        assert len(fresh_plan.trusted) == 1
        assert fresh_plan.reasons.get("l0") == 1
    finally:
        store.close()


@posix_only
def test_manifest_permission_anomaly_degrades_fast_skip(tmp_path: Path) -> None:
    """清单文件权限过宽时告警、收紧并让本次快速跳过回退全量哈希"""
    card_root, photos, store = _make_card_env(tmp_path)
    store.close()
    manifest_path = tmp_path / "manifest.db"
    os.chmod(manifest_path, 0o644)

    reopened = ManifestStore(manifest_path)
    try:
        assert reopened.permission_anomalies
        assert reopened.trusted_permissions is False
        assert stat.S_IMODE(manifest_path.stat().st_mode) == 0o600

        plan = _classify(
            photos,
            mount_point=card_root,
            store=reopened,
            settings=_settings(),
        )
        assert plan.trusted == []
        assert plan.candidates == photos
        assert plan.reasons.get("manifest_permissions_untrusted") == 1
    finally:
        reopened.close()

    # 权限收紧成功后重新打开恢复可信
    fresh = ManifestStore(manifest_path)
    try:
        assert fresh.trusted_permissions is True
        assert fresh.permission_anomalies == ()
    finally:
        fresh.close()


@posix_only
def test_manifest_permission_anomaly_discards_forged_entry_across_reopen(
    tmp_path: Path,
) -> None:
    """清单权限异常后跨进程重开不会恢复伪造 verified 条目走 L0"""
    card_root, photos, manifest = _make_card_env(tmp_path)
    manifest_path = manifest.db_path
    manifest.close()
    os.chmod(manifest_path, 0o644)

    first = ManifestStore(manifest_path)
    try:
        assert first.trusted_permissions is False
        assert first.entries_for_card(CARD_ID) == {}
        plan = _classify(
            photos,
            mount_point=card_root,
            store=first,
            settings=_settings(),
        )
        assert plan.trusted == []
        assert plan.candidates == photos
        assert plan.reasons.get("manifest_permissions_untrusted") == 1
    finally:
        first.close()

    second = ManifestStore(manifest_path)
    try:
        assert second.trusted_permissions is True
        assert second.entries_for_card(CARD_ID) == {}
        plan = _classify(
            photos,
            mount_point=card_root,
            store=second,
            settings=_settings(),
        )
        assert plan.trusted == []
        assert plan.candidates == photos
        assert plan.reasons.get("manifest_not_initialized") == 1
    finally:
        second.close()


@posix_only
def test_readonly_manifest_rejects_loose_permissions(tmp_path: Path) -> None:
    """只读打开清单时拒绝权限过宽的历史文件，避免读取可能被篡改的数据"""
    _card_root, _photos, store = _make_card_env(tmp_path)
    manifest_path = store.db_path
    store.close()
    os.chmod(manifest_path, 0o640)

    with pytest.raises(InsecurePrivatePathError, match="broader than 0600"):
        ManifestStore(manifest_path, read_only=True)


@posix_only
def test_readonly_manifest_rejects_untrusted_parent_directory(tmp_path: Path) -> None:
    """只读打开清单时父目录权限过宽也按不可信处理"""
    _card_root, _photos, store = _make_card_env(tmp_path)
    manifest_path = store.db_path
    store.close()
    # 单独放一个子目录，避免收紧 tmp_path 本身
    shared = tmp_path / "shared"
    shared.mkdir()
    moved = shared / "manifest.db"
    manifest_path.replace(moved)
    os.chmod(shared, 0o755)
    os.chmod(moved, 0o600)

    with pytest.raises(InsecurePrivatePathError, match="broader than 0700"):
        ManifestStore(moved, read_only=True)
