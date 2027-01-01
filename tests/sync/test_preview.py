"""
本地 preview 编排测试

覆盖完全离线路径、本地只读缓存/清单降级、L0 分类、目标路径生成、
错误映射以及无反馈/无 NAS 访问语义。
"""

from __future__ import annotations

import hashlib
import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from nas_photosync.core.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso
from nas_photosync.core.preview import (
    PREVIEW_WARNING_CACHE_MISSING,
    PREVIEW_WARNING_CACHE_UNREADABLE,
    PREVIEW_WARNING_ITEM_FAILED,
    PREVIEW_WARNING_MANIFEST_MISSING,
    PREVIEW_WARNING_MANIFEST_UNINITIALIZED,
    PREVIEW_WARNING_MANIFEST_UNREADABLE,
    PreviewStatus,
)
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.media.scanner import PhotoScanner
from nas_photosync.media.timezone import CaptureTimeResolver
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.storage.manifest import CardRecord, ManifestEntry, ManifestStore
from nas_photosync.sync.fastskip import FastSkipPlan
from nas_photosync.sync.preview import (
    PreviewDeps,
    PreviewRequest,
    _build_preview_items,
    _preview_status_from_sync,
    build_preview,
)

# 固定 mtime，避免目标路径随运行日期变化；Asia/Shanghai 下为 2026-12-01 17:12:30
_FIXED_MTIME_SECONDS = datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC).timestamp()


def make_card_root(tmp_path: Path, count: int = 1) -> Path:
    """创建带媒体的临时相机卡目录，并固定各照片 mtime 使目标路径可重复"""
    card = tmp_path / "card"
    dcf = card / "DCIM" / "100TEST"
    dcf.mkdir(parents=True)
    for index in range(count):
        photo = dcf / f"IMG_{index:04d}.JPG"
        photo.write_bytes(b"photo-" + bytes([index]))
        # 每张照片错开 1 秒，保持 mtime 互异，避免触发快速跳过健康降级
        mtime = _FIXED_MTIME_SECONDS + index
        os.utime(photo, (mtime, mtime))
    return card


def make_config(
    *,
    layout: str = "monthly",
    photo_root: str = "/photos",
) -> MagicMock:
    """构造满足 PreviewConfig 的替身配置"""
    config = MagicMock()
    config.fast_skip_known = "auto"
    config.full_hash_interval_days = 0
    config.verified_ttl_days = 0
    config.source_card_id = "auto"
    config.source_mount_point = ""
    config.source_scan_roots = []
    config.source_discovery = "auto"
    config.include_videos = True
    config.photo_root = photo_root
    config.photo_layout = layout
    return config


def make_deps(
    tmp_path: Path,
    card: Path,
    *,
    config: MagicMock | None = None,
) -> PreviewDeps:
    """构造测试用预览依赖"""
    detector = MagicMock()
    detector.detect_camera_sd_card.return_value = True
    cfg = config or make_config()
    return PreviewDeps(
        config=cfg,
        detector=detector,
        scanner=PhotoScanner(include_videos=True, timezone="Asia/Shanghai"),
        renamer=PhotoRenamer(timezone="Asia/Shanghai", layout=cfg.photo_layout),
        resolver=CaptureTimeResolver(default_timezone="Asia/Shanghai"),
        database_path=tmp_path / "state" / "cache.db",
        manifest_path=tmp_path / "state" / "manifest.db",
    )


def test_preview_success_with_missing_local_state(tmp_path):
    """缓存和清单缺失时仍能预览，并给出降级 warning"""
    card = make_card_root(tmp_path)
    deps = make_deps(tmp_path, card)

    with patch(
        "nas_photosync.sync.discovery.identify_card",
        return_value=CardIdentity(
            card_id="card-1",
            source="linux_uuid",
            reliable=True,
            total_bytes=1024,
        ),
    ):
        result = build_preview(deps, PreviewRequest(mount_point=card, policy="manual"))

    assert result.status is PreviewStatus.SUCCESS
    assert result.exit_code == 0
    assert result.cache_available is False
    assert result.manifest_available is False
    assert result.processed_hashes == 0
    assert result.candidate_count == 1
    assert result.classification_reasons == (("manifest_unavailable", 1),)
    assert len(result.candidates) == 1
    assert (
        result.candidates[0].target
        == "/photos/2026-12/20261201_171230_000_IMG_0000.JPG"
    )
    assert set(result.warnings) == {
        PREVIEW_WARNING_CACHE_MISSING,
        PREVIEW_WARNING_MANIFEST_MISSING,
    }
    assert not deps.database_path.exists()
    assert not deps.manifest_path.exists()
    assert deps.detector.detect_camera_sd_card.called


def test_preview_uses_local_cache_and_manifest_l0(tmp_path):
    """本地缓存+已初始化清单命中 L0 时不再列为候选"""
    card = make_card_root(tmp_path)
    deps = make_deps(tmp_path, card)
    deps.database_path.parent.mkdir(parents=True, mode=0o700)
    photo = next((card / "DCIM" / "100TEST").glob("*.JPG"))
    stat = photo.stat()
    content_hash = hashlib.sha256(photo.read_bytes()).hexdigest()

    store = LedgerStore(deps.database_path)
    store.apply_events(
        [
            LedgerEvent(
                event=EVENT_UPLOADED,
                hash=content_hash,
                rev=1,
                host="host-1",
                ts=utc_now_iso(),
                name="existing.JPG",
                size=stat.st_size,
                src=photo.name,
                captured_local="2026-12-01T17:12:30",
                captured_at_utc="2026-12-01T09:12:30Z",
                utc_offset_minutes=480,
                time_source="exif",
                offset_source="exif_offset",
            )
        ]
    )
    store.close()

    manifest = ManifestStore(deps.manifest_path)
    manifest.upsert_card(
        CardRecord(
            card_id="card-1",
            identity_source="linux_uuid",
            reliable=True,
            label="SD",
            total_bytes=1024,
            initialized=True,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
    )
    manifest.upsert_entry(
        ManifestEntry(
            card_id="card-1",
            relpath="DCIM/100TEST/" + photo.name,
            size=stat.st_size,
            mtime_ns=stat.st_mtime_ns,
            content_hash=content_hash,
            source="full_hash",
            verified_ts="2026-12-01T00:00:00Z",
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
    )
    manifest.close()

    with patch(
        "nas_photosync.sync.discovery.identify_card",
        return_value=CardIdentity(
            card_id="card-1",
            source="linux_uuid",
            reliable=True,
            total_bytes=1024,
        ),
    ):
        result = build_preview(deps, PreviewRequest(mount_point=card, policy="manual"))

    assert result.status is PreviewStatus.SUCCESS
    assert result.cache_available is True
    assert result.manifest_available is True
    assert result.manifest_initialized is True
    assert result.processed_hashes == 1
    assert result.total == 1
    assert result.trusted == 1
    assert result.candidate_count == 0
    assert result.l0 == 1
    assert result.classification_reasons == (("l0", 1),)
    assert result.candidates == ()
    assert result.warnings == ()


def test_preview_not_camera_card_has_no_feedback(tmp_path):
    """非相机卡返回错误状态且不触发声音反馈"""
    card = make_card_root(tmp_path)
    deps = make_deps(tmp_path, card)
    deps.detector.detect_camera_sd_card.return_value = False

    result = build_preview(deps, PreviewRequest(mount_point=card, policy="manual"))

    assert result.status is PreviewStatus.NOT_CAMERA_CARD
    assert result.exit_code == 1
    assert result.mount_point == card
    assert result.detail == "No camera SD card detected"
    assert result.classification_reasons == ()


def test_preview_mount_not_found_for_device(tmp_path):
    """设备找不到挂载点时返回 mount_not_found"""
    card = make_card_root(tmp_path)
    deps = make_deps(tmp_path, card)

    with patch(
        "nas_photosync.sync.discovery.find_mount_point_with_retry",
        return_value=None,
    ):
        result = build_preview(deps, PreviewRequest(device_name="sda1"))

    assert result.status is PreviewStatus.MOUNT_NOT_FOUND
    assert result.device == "sda1"
    assert "sda1" in result.detail
    assert result.classification_reasons == ()


def test_preview_unknown_sync_status_maps_to_error():
    """挂载阶段返回未知同步状态时映射为预览错误"""
    assert _preview_status_from_sync(SyncStatus.NOT_CAMERA_CARD) is (
        PreviewStatus.NOT_CAMERA_CARD
    )
    assert _preview_status_from_sync(SyncStatus.MOUNT_NOT_FOUND) is (
        PreviewStatus.MOUNT_NOT_FOUND
    )
    assert _preview_status_from_sync(SyncStatus.ERROR) is PreviewStatus.ERROR


def test_preview_unknown_early_status_returns_error(tmp_path):
    """resolve_mount 返回其他状态时返回结构化错误"""
    card = make_card_root(tmp_path)
    deps = make_deps(tmp_path, card)
    early = SyncResult(status=SyncStatus.ERROR, detail="boom")

    with patch(
        "nas_photosync.sync.preview.resolve_mount",
        return_value=(None, early),
    ):
        result = build_preview(deps, PreviewRequest())

    assert result.status is PreviewStatus.ERROR
    assert result.detail == "boom"
    assert result.classification_reasons == ()


def test_preview_no_photos_returns_no_photos(tmp_path):
    """空相机卡返回 no_photos 且退出码为 0"""
    card = tmp_path / "empty"
    (card / "DCIM" / "100TEST").mkdir(parents=True)
    deps = make_deps(tmp_path, card)

    result = build_preview(deps, PreviewRequest(mount_point=card, policy="manual"))

    assert result.status is PreviewStatus.NO_PHOTOS
    assert result.exit_code == 0
    assert result.mount_point == card
    assert result.classification_reasons == ()


def test_preview_scan_failure_returns_error(tmp_path):
    """扫描异常转换为 error 结果"""
    card = make_card_root(tmp_path)
    deps = make_deps(tmp_path, card)
    deps.scanner.scan_directory = MagicMock(side_effect=OSError("read failed"))

    result = build_preview(deps, PreviewRequest(mount_point=card, policy="manual"))

    assert result.status is PreviewStatus.ERROR
    assert result.exit_code == 1
    assert "scan failed" in result.detail
    assert result.classification_reasons == ()


def test_preview_corrupt_local_state_degrades_without_modifying(tmp_path):
    """损坏的本地缓存/清单只降级，不备份、不重建、不创建"""
    card = make_card_root(tmp_path)
    deps = make_deps(tmp_path, card)
    deps.database_path.parent.mkdir(parents=True)
    deps.database_path.write_bytes(b"not sqlite")
    deps.manifest_path.write_bytes(b"not sqlite either")

    with patch(
        "nas_photosync.sync.discovery.identify_card",
        return_value=CardIdentity(
            card_id="card-1",
            source="linux_uuid",
            reliable=True,
            total_bytes=1024,
        ),
    ):
        result = build_preview(deps, PreviewRequest(mount_point=card, policy="manual"))

    assert result.status is PreviewStatus.SUCCESS
    assert result.cache_available is False
    assert result.manifest_available is False
    assert result.candidate_count == 1
    assert {
        PREVIEW_WARNING_CACHE_UNREADABLE,
        PREVIEW_WARNING_MANIFEST_UNREADABLE,
    } <= set(result.warnings)
    assert not list(deps.database_path.parent.glob("*.corrupt.*"))
    assert deps.database_path.read_bytes() == b"not sqlite"


def test_preview_uninitialized_manifest_warning(tmp_path):
    """清单存在但当前卡片未初始化时给出 warning 并全部按候选"""
    card = make_card_root(tmp_path)
    deps = make_deps(tmp_path, card)
    deps.manifest_path.parent.mkdir(parents=True)
    manifest = ManifestStore(deps.manifest_path)
    manifest.upsert_card(
        CardRecord(
            card_id="card-1",
            identity_source="linux_uuid",
            reliable=True,
            label="SD",
            total_bytes=1024,
            initialized=False,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
    )
    manifest.close()

    with patch(
        "nas_photosync.sync.discovery.identify_card",
        return_value=CardIdentity(
            card_id="card-1",
            source="linux_uuid",
            reliable=True,
            total_bytes=1024,
        ),
    ):
        result = build_preview(deps, PreviewRequest(mount_point=card, policy="manual"))

    assert result.status is PreviewStatus.SUCCESS
    assert result.manifest_available is True
    assert result.manifest_initialized is False
    assert PREVIEW_WARNING_MANIFEST_UNINITIALIZED in result.warnings
    assert result.candidate_count == 1
    assert result.classification_reasons == (("manifest_not_initialized", 1),)


def test_build_preview_items_handles_exif_and_rename_failures(tmp_path):
    """EXIF 异常回退 mtime；目标名失败只跳过该项并给出 warning"""
    photo1 = tmp_path / "a.JPG"
    photo2 = tmp_path / "b.JPG"
    photo1.write_bytes(b"a")
    photo2.write_bytes(b"b")
    scanner = MagicMock()
    scanner.read_exif_datetime.side_effect = [
        RuntimeError("bad exif"),
        datetime(2026, 12, 1, 12, 0, 0),
    ]
    renamer = MagicMock()
    renamer.rename_photo.side_effect = [
        ValueError("bad name"),
        "2026-12/20261201_000000_000_b.JPG",
    ]
    plan = FastSkipPlan(
        candidates=[
            SimpleNamespace(
                path=photo1, filename="a.JPG", size=1, modification_time=1.0
            ),
            SimpleNamespace(
                path=photo2, filename="b.JPG", size=1, modification_time=2.0
            ),
        ]
    )
    warnings: list[str] = []

    items = _build_preview_items(
        plan,
        scanner=scanner,
        renamer=renamer,
        resolver=MagicMock(),
        photo_root="/photos",
        warnings=warnings,
    )

    assert warnings == [PREVIEW_WARNING_ITEM_FAILED]
    assert [(item.source, item.target, item.size) for item in items] == [
        (photo2, "/photos/2026-12/20261201_000000_000_b.JPG", 1)
    ]
    renamer.reset.assert_called()


def test_preview_manifest_close_failure_is_logged(tmp_path, caplog):
    """清单关闭失败只记录 warning，不影响结果"""
    card = make_card_root(tmp_path)
    deps = make_deps(tmp_path, card)
    deps.manifest_path.parent.mkdir(parents=True)
    deps.manifest_path.write_bytes(b"placeholder")
    manifest = MagicMock()
    manifest.get_card.return_value = CardRecord(
        card_id="card-1",
        identity_source="linux_uuid",
        reliable=True,
        label="SD",
        total_bytes=1024,
        initialized=True,
        first_seen_ts="2026-12-01T00:00:00Z",
        last_seen_ts="2026-12-01T00:00:00Z",
    )
    manifest.entries_for_card.return_value = {}
    manifest.close.side_effect = RuntimeError("close failed")

    with (
        patch(
            "nas_photosync.sync.preview._load_local_manifest",
            return_value=manifest,
        ),
        patch(
            "nas_photosync.sync.discovery.identify_card",
            return_value=CardIdentity(
                card_id="card-1",
                source="linux_uuid",
                reliable=True,
                total_bytes=1024,
            ),
        ),
        caplog.at_level(logging.WARNING),
    ):
        result = build_preview(deps, PreviewRequest(mount_point=card, policy="manual"))

    assert result.status is PreviewStatus.SUCCESS
    assert "Failed to close the preview manifest" in caplog.text


def test_preview_full_hash_treats_all_as_candidates(tmp_path):
    """full_hash 预览时忽略本地清单，把全部媒体作为候选"""
    card = make_card_root(tmp_path, count=2)
    deps = make_deps(tmp_path, card)

    with patch(
        "nas_photosync.sync.discovery.identify_card",
        return_value=CardIdentity(
            card_id="card-1",
            source="linux_uuid",
            reliable=True,
            total_bytes=1024,
        ),
    ):
        result = build_preview(
            deps,
            PreviewRequest(mount_point=card, policy="manual", full_hash=True),
        )

    assert result.candidate_count == 2
    assert result.trusted == 0
    assert result.classification_reasons == (("manifest_unavailable", 1),)


def test_preview_full_hash_reports_full_hash_reason(tmp_path):
    """--full-hash 且本地清单可用时 classification.reasons 记录 full_hash"""
    card = make_card_root(tmp_path, count=2)
    deps = make_deps(tmp_path, card)
    deps.manifest_path.parent.mkdir(parents=True, mode=0o700)
    manifest = ManifestStore(deps.manifest_path)
    manifest.upsert_card(
        CardRecord(
            card_id="card-1",
            identity_source="linux_uuid",
            reliable=True,
            label="SD",
            total_bytes=1024,
            initialized=True,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
    )
    manifest.close()

    with patch(
        "nas_photosync.sync.discovery.identify_card",
        return_value=CardIdentity(
            card_id="card-1",
            source="linux_uuid",
            reliable=True,
            total_bytes=1024,
        ),
    ):
        result = build_preview(
            deps,
            PreviewRequest(mount_point=card, policy="manual", full_hash=True),
        )

    assert result.status is PreviewStatus.SUCCESS
    assert result.candidate_count == 2
    assert result.classification_reasons == (("full_hash", 1),)


def test_preview_classification_reasons_sorted_and_degraded_hidden(tmp_path):
    """分类原因按键排序；plan.degraded 自由文本不进入 PreviewResult"""
    card = make_card_root(tmp_path)
    deps = make_deps(tmp_path, card)
    plan = FastSkipPlan(
        reasons={"zeta": 2, "alpha": 1},
        degraded={"mtime": "退化自由文本"},
    )

    with (
        patch(
            "nas_photosync.sync.discovery.identify_card",
            return_value=CardIdentity(
                card_id="card-1",
                source="linux_uuid",
                reliable=True,
                total_bytes=1024,
            ),
        ),
        patch("nas_photosync.sync.preview._build_plan", return_value=plan),
    ):
        result = build_preview(deps, PreviewRequest(mount_point=card, policy="manual"))

    assert result.status is PreviewStatus.SUCCESS
    assert result.classification_reasons == (("alpha", 1), ("zeta", 2))
    assert not hasattr(result, "degraded")
    assert "退化自由文本" not in repr(result)
