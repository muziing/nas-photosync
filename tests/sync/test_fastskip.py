"""快速跳过分类器测试"""

from __future__ import annotations

import hashlib
import os
import stat
import sys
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
from nas_photosync.storage.ledger_store import LedgerStore, ProcessedMetadata
from nas_photosync.storage.manifest import CardRecord, ManifestEntry, ManifestStore
from nas_photosync.sync.fastskip import (
    FastSkipSettings,
    _check_exif_health,
    _check_mtime_health,
    _parse_ledger_exif,
    classify_photos,
    normalize_relpath,
    photo_mtime_ns,
)
from nas_photosync.sync.pipeline import SyncRequest
from nas_photosync.sync.verify import verify_samples
from tests.sync.factories import make_pipeline

CARD_ID = "linux-uuid:test-card"
HASH_A = "a" * 64
HASH_B = "b" * 64
EXIF = "2026-12-01T17:12:30"


def relkey(relpath: str) -> str:
    """返回当前平台的清单相对路径键（Windows 统一小写）"""
    return relpath.lower() if sys.platform == "win32" else relpath


def make_photo(
    mount: Path,
    name: str,
    *,
    size: int = 100,
    mtime_ns: int = 1000,
    subdir: str = "DCIM/100NZ502",
) -> PhotoFile:
    """构造照片对象"""
    path = mount / subdir / name
    return PhotoFile(
        path=path,
        filename=name,
        size=size,
        modification_time=mtime_ns / 1_000_000_000,
        modification_time_ns=mtime_ns,
    )


def make_card(reliable: bool = True, card_id: str = CARD_ID) -> CardIdentity:
    """构造卡片标识"""
    if not reliable:
        return CardIdentity(card_id=None, source="unknown", reliable=False)
    return CardIdentity(
        card_id=card_id,
        source="linux_uuid",
        reliable=True,
        label="SD",
        total_bytes=1024,
    )


def make_store(tmp_path: Path, initialized: bool = True) -> ManifestStore:
    """构造已初始化的清单"""
    store = ManifestStore(tmp_path / "manifest.db")
    store.upsert_card(
        CardRecord(
            card_id=CARD_ID,
            identity_source="linux_uuid",
            reliable=True,
            label="SD",
            total_bytes=1024,
            initialized=initialized,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
    )
    return store


def add_card(store: ManifestStore, card_id: str) -> None:
    """写入额外的卡片记录"""
    store.upsert_card(
        CardRecord(
            card_id=card_id,
            identity_source="linux_uuid",
            reliable=True,
            label="SD",
            total_bytes=1024,
            initialized=True,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
    )


def add_entry(
    store: ManifestStore,
    relpath: str,
    *,
    card_id: str = CARD_ID,
    content_hash: str = HASH_A,
    size: int = 100,
    mtime_ns: int = 1000,
    verified_ts: str | None = "2026-12-01T00:00:00Z",
) -> None:
    """写入清单记录"""
    store.upsert_entry(
        ManifestEntry(
            card_id=card_id,
            relpath=relpath,
            size=size,
            mtime_ns=mtime_ns,
            content_hash=content_hash,
            source="full_hash",
            verified_ts=verified_ts,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
    )


def metadata(
    *,
    content_hash: str = HASH_A,
    src_name: str = "DSC_0001.JPG",
    size: int = 100,
    captured_local: str | None = EXIF,
) -> ProcessedMetadata:
    """构造账本元数据"""
    return ProcessedMetadata(
        content_hash=content_hash,
        src_name=src_name,
        size=size,
        captured_local=captured_local,
    )


def settings(
    *,
    enabled: bool = True,
    full_hash: bool = False,
    verify_sample: int = 0,
) -> FastSkipSettings:
    """构造快速跳过参数"""
    return FastSkipSettings(
        enabled=enabled,
        full_hash=full_hash,
        verify_sample=verify_sample,
    )


def exif_reader(value: datetime | None = None):
    """构造 EXIF 读取器"""
    result = value or datetime(2026, 12, 1, 17, 12, 30)
    return lambda _path: result


class TestClassify:
    """分类规则测试"""

    def test_l0_exact_match(self, tmp_path):
        """清单精确命中时走 L0"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path)
        add_entry(
            store,
            relkey("DCIM/100NZ502/DSC_0001.JPG"),
            size=photo.size,
            mtime_ns=photo_mtime_ns(photo),
        )

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert len(plan.trusted) == 1
        assert plan.trusted[0].source == "full_hash"
        assert plan.candidates == []
        store.close()

    @pytest.mark.parametrize(
        "stored_key",
        ["DCIM/100NZ502/DSC_0001.JPG", "dcim/100nz502/dsc_0001.jpg"],
    )
    def test_l0_matches_case_insensitive_manifest(self, tmp_path, stored_key):
        """跨平台共享清单时，键大小写不同也能走 L0"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path)
        add_entry(
            store,
            stored_key,
            size=photo.size,
            mtime_ns=photo_mtime_ns(photo),
        )

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert len(plan.trusted) == 1
        assert plan.trusted[0].source == "full_hash"
        assert plan.candidates == []
        store.close()

    def test_case_colliding_paths_do_not_use_l0(self, tmp_path):
        """仅大小写不同的两个路径不能互相命中清单"""
        mount = tmp_path / "sd"
        photo_a = make_photo(mount, "DSC_0001.JPG")
        photo_b = make_photo(mount, "dsc_0001.jpg")
        photos = [photo_a, photo_b]
        photos += [
            make_photo(
                mount,
                f"DSC_{index:04d}.JPG",
                size=100 + index,
                mtime_ns=1000 * index,
            )
            for index in range(2, 8)
        ]
        store = make_store(tmp_path)
        add_entry(
            store,
            "DCIM/100NZ502/DSC_0001.JPG",
            size=photo_a.size,
            mtime_ns=photo_mtime_ns(photo_a),
        )

        plan = classify_photos(
            photos,
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert plan.trusted == []
        assert plan.candidates == photos
        assert plan.reasons.get("case_ambiguous_path") == 2
        store.close()

    def test_verification_selection_matches_case_insensitive(self, tmp_path):
        """滚动校验按大小写不敏感路径匹配 trusted"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path)
        add_entry(
            store,
            "dcim/100nz502/dsc_0001.jpg",
            size=photo.size,
            mtime_ns=photo_mtime_ns(photo),
        )

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes={HASH_A},
            settings=settings(verify_sample=1),
            exif_reader=exif_reader(),
        )

        assert len(plan.trusted) == 1
        assert len(plan.verification) == 1
        assert plan.verification[0].expected_hash == HASH_A
        store.close()

    def test_l0_forgotten_hash_falls_back(self, tmp_path):
        """清单 hash 不在 processed 时不能走 L0"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path)
        add_entry(
            store,
            relkey("DCIM/100NZ502/DSC_0001.JPG"),
            size=photo.size,
            mtime_ns=photo_mtime_ns(photo),
        )

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes=set(),
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert plan.trusted == []
        assert plan.candidates == [photo]
        assert plan.reasons.get("manifest_hash_not_processed") == 1
        store.close()

    def test_l1_matches_ledger_metadata(self, tmp_path):
        """清单没有同一路径时用账本元数据 + EXIF 匹配"""
        mount = tmp_path / "sd"
        photo = make_photo(
            mount,
            "DSC_0001.JPG",
            subdir="DCIM/101NZ502",
        )
        store = make_store(tmp_path)
        add_entry(
            store,
            relkey("DCIM/100NZ502/DSC_0001.JPG"),
            size=photo.size,
            mtime_ns=9999,
        )

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[metadata()],
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert len(plan.trusted) == 1
        assert plan.trusted[0].source == "ledger_metadata"
        assert plan.trusted[0].verified_ts is None
        assert plan.reasons.get("l1") == 1
        store.close()

    def test_l1_does_not_cross_cards(self, tmp_path):
        """L1 只匹配本卡清单中的 hash，不能被别的卡命中"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        card_b = "linux-uuid:card-b"
        store = make_store(tmp_path)
        add_card(store, card_b)
        # 卡 A 上有同一 basename 的旧内容
        add_entry(store, relkey("DCIM/100NZ502/DSC_0001.JPG"), content_hash=HASH_A)
        # 卡 B 上只有一个无关文件，保证 EXIF 健康检查可用
        add_entry(
            store,
            "DCIM/100NZ502/DSC_9999.JPG",
            card_id=card_b,
            content_hash=HASH_B,
        )

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(card_id=card_b),
            manifest=store,
            processed_metadata=[
                metadata(content_hash=HASH_A),
                metadata(
                    content_hash=HASH_B,
                    src_name="DSC_9999.JPG",
                ),
            ],
            processed_hashes={HASH_A, HASH_B},
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert plan.trusted == []
        assert plan.candidates == [photo]
        store.close()

    def test_l1_exif_mismatch_falls_back(self, tmp_path):
        """EXIF 时间不一致时回退全量哈希"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG", subdir="DCIM/101NZ502")
        store = make_store(tmp_path)
        add_entry(store, relkey("DCIM/100NZ502/DSC_0001.JPG"), mtime_ns=9999)

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[metadata()],
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=exif_reader(datetime(2026, 12, 2, 8, 0, 0)),
        )

        assert plan.trusted == []
        assert plan.candidates == [photo]
        store.close()

    def test_l1_duplicate_basename_falls_back(self, tmp_path):
        """同一张卡上 basename 重复时禁用 L1"""
        mount = tmp_path / "sd"
        photo_a = make_photo(mount, "DSC_0001.JPG", subdir="DCIM/100NZ502")
        photo_b = make_photo(
            mount,
            "DSC_0001.JPG",
            size=101,
            subdir="DCIM/101NZ502",
            mtime_ns=1001,
        )
        store = make_store(tmp_path)
        add_entry(store, relkey("DCIM/100NZ502/DSC_0001.JPG"), mtime_ns=9999)

        plan = classify_photos(
            [photo_a, photo_b],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[metadata()],
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert plan.trusted == []
        assert plan.candidates == [photo_a, photo_b]
        assert plan.reasons.get("duplicate_basename") == 2
        store.close()

    def test_unreliable_card_falls_back(self, tmp_path):
        """卡片标识不可靠时全部走 L2"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path)

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(reliable=False),
            manifest=store,
            processed_metadata=[],
            processed_hashes=set(),
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert plan.trusted == []
        assert plan.candidates == [photo]
        assert plan.reasons.get("unreliable_card_id") == 1
        store.close()

    def test_manifest_not_initialized_falls_back(self, tmp_path):
        """清单未初始化时全部走 L2"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path, initialized=False)

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes=set(),
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert plan.candidates == [photo]
        assert plan.reasons.get("manifest_not_initialized") == 1
        store.close()

    def test_full_hash_forces_all_candidates(self, tmp_path):
        """--full-hash 强制全部走 L2"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path)
        add_entry(
            store,
            relkey("DCIM/100NZ502/DSC_0001.JPG"),
            size=photo.size,
            mtime_ns=photo_mtime_ns(photo),
        )

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes={HASH_A},
            settings=settings(full_hash=True),
            exif_reader=exif_reader(),
        )

        assert plan.trusted == []
        assert plan.candidates == [photo]
        assert plan.reasons.get("full_hash") == 1
        store.close()

    def test_mtime_degenerate_disables_l0(self, tmp_path):
        """mtime 全部相同时禁用 L0"""
        mount = tmp_path / "sd"
        photos = [
            make_photo(mount, f"DSC_{index:04d}.JPG", mtime_ns=1000)
            for index in range(10)
        ]
        store = make_store(tmp_path)
        for photo in photos:
            add_entry(
                store,
                normalize_relpath(photo.path, mount),
                size=photo.size,
                mtime_ns=photo_mtime_ns(photo),
            )

        plan = classify_photos(
            photos,
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert plan.degraded["mtime"] != "ok"
        assert plan.reasons.get("mtime_degenerate") == 1
        store.close()

    def test_verification_batch_is_selected(self, tmp_path):
        """滚动校验从 trusted 中选最久未验证的文件"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path)
        add_entry(
            store,
            relkey("DCIM/100NZ502/DSC_0001.JPG"),
            size=photo.size,
            mtime_ns=photo_mtime_ns(photo),
            verified_ts="2026-12-01T00:00:00Z",
        )

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes={HASH_A},
            settings=settings(verify_sample=10),
            exif_reader=exif_reader(),
        )

        assert len(plan.verification) == 1
        assert plan.verification[0].expected_hash == HASH_A
        store.close()


class TestDegradedHealth:
    """mtime/size/EXIF 健康检查分支"""

    def test_mtime_top_ratio_disables_l0(self, tmp_path):
        """单个 mtime 覆盖比例过高时禁用 L0"""
        mount = tmp_path / "sd"
        photos = [
            make_photo(mount, f"DSC_{index:04d}.JPG", mtime_ns=mtime)
            for index, mtime in enumerate([1000, 1000, 1000, 2000])
        ]
        store = make_store(tmp_path)

        plan = classify_photos(
            photos,
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes=set(),
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert "单个 mtime 覆盖" in plan.degraded["mtime"]
        assert plan.reasons.get("mtime_degenerate") == 1
        store.close()

    def test_empty_card_hashes_disables_l1(self, tmp_path):
        """清单中没有可用哈希时禁用 L1"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path)

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes=set(),
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert plan.degraded["exif"] == "本卡没有可用账本元数据"
        assert plan.reasons.get("exif_or_size_degenerate") == 1
        store.close()

    def test_high_missing_exif_ratio_disables_l1(self, tmp_path):
        """EXIF 缺失比例过高时禁用 L1"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path)
        add_entry(store, "DCIM/100NZ502/OTHER.JPG")

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[metadata(captured_local=None)],
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert "EXIF 缺失比例" in plan.degraded["exif"]
        store.close()

    def test_exif_top_ratio_disables_l1(self, tmp_path):
        """大量样本使用同一 EXIF 时间时禁用 L1"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path)
        add_entry(store, "DCIM/100NZ502/OTHER.JPG")
        processed = [metadata() for _ in range(50)]

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=processed,
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert "单个 EXIF 时间覆盖" in plan.degraded["exif"]
        store.close()

    def test_default_captured_local_disables_l1(self, tmp_path):
        """异常默认 EXIF 时间禁用 L1"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path)
        add_entry(store, "DCIM/100NZ502/OTHER.JPG")

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[metadata(captured_local="1999-01-01T00:00:00")],
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert "异常默认 EXIF 时间" in plan.degraded["exif"]
        store.close()


class TestClassifyEdgeBranches:
    """分类器边缘分支测试"""

    def test_normalize_relpath_outside_mount(self, tmp_path):
        """照片不在挂载点下时只保留文件名"""
        assert normalize_relpath(
            tmp_path / "other" / "a.JPG", tmp_path / "sd"
        ) == relkey("a.JPG")

    def test_parse_ledger_exif_invalid(self):
        assert _parse_ledger_exif("invalid") is None

    def test_trusted_photos_property(self, tmp_path):
        """trusted_photos 返回照片列表"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path)
        add_entry(
            store,
            relkey("DCIM/100NZ502/DSC_0001.JPG"),
            size=photo.size,
            mtime_ns=photo_mtime_ns(photo),
        )

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert plan.trusted_photos == [photo]
        store.close()

    def test_disabled_settings_skip_manifest(self, tmp_path):
        """禁用快速跳过时直接全部走 L2"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path)

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes=set(),
            settings=settings(enabled=False),
            exif_reader=exif_reader(),
        )

        assert plan.candidates == [photo]
        assert plan.reasons.get("disabled") == 1
        store.close()

    def test_manifest_changed_falls_back(self, tmp_path):
        """清单 size 变化时回退全量哈希"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG", size=200)
        store = make_store(tmp_path)
        add_entry(
            store,
            relkey("DCIM/100NZ502/DSC_0001.JPG"),
            size=100,
            mtime_ns=photo_mtime_ns(photo),
        )

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert plan.candidates == [photo]
        assert plan.reasons.get("manifest_changed") == 1
        store.close()

    def test_l1_unreadable_exif_falls_back(self, tmp_path):
        """L1 Failed to read EXIF时回退"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG", subdir="DCIM/101NZ502")
        store = make_store(tmp_path)
        add_entry(store, relkey("DCIM/100NZ502/DSC_0001.JPG"), mtime_ns=9999)

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[metadata()],
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=lambda _path: None,
        )

        assert plan.candidates == [photo]
        assert plan.reasons.get("exif_unreadable") == 1
        store.close()

    def test_l1_invalid_ledger_exif_falls_back(self, tmp_path):
        """账本 EXIF 时间非法时回退"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG", subdir="DCIM/101NZ502")
        store = make_store(tmp_path)
        add_entry(store, relkey("DCIM/100NZ502/DSC_0001.JPG"), mtime_ns=9999)

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[metadata(captured_local="invalid")],
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=exif_reader(),
        )

        assert plan.candidates == [photo]
        assert plan.reasons.get("ledger_exif_invalid") == 1
        store.close()

    def test_l1_default_photo_exif_falls_back(self, tmp_path):
        """照片 EXIF 为异常默认时间时回退"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG", subdir="DCIM/101NZ502")
        store = make_store(tmp_path)
        add_entry(store, relkey("DCIM/100NZ502/DSC_0001.JPG"), mtime_ns=9999)

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[metadata()],
            processed_hashes={HASH_A},
            settings=settings(),
            exif_reader=exif_reader(datetime(1999, 1, 1, 0, 0, 0)),
        )

        assert plan.candidates == [photo]
        assert plan.reasons.get("exif_default") == 1
        store.close()

    def test_verification_skips_missing_trusted_match(self, tmp_path, monkeypatch):
        """校验批次中无法匹配 trusted 的条目会被跳过"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        store = make_store(tmp_path)
        add_entry(
            store,
            relkey("DCIM/100NZ502/DSC_0001.JPG"),
            size=photo.size,
            mtime_ns=photo_mtime_ns(photo),
        )
        monkeypatch.setattr(
            store,
            "select_verification_batch",
            lambda *_args, **_kwargs: [
                ManifestEntry(
                    card_id=CARD_ID,
                    relpath="DCIM/100NZ502/OTHER.JPG",
                    size=100,
                    mtime_ns=1000,
                    content_hash=None,
                    source="full_hash",
                    verified_ts=None,
                    first_seen_ts="2026-12-01T00:00:00Z",
                    last_seen_ts="2026-12-01T00:00:00Z",
                )
            ],
        )

        plan = classify_photos(
            [photo],
            mount_point=mount,
            card=make_card(),
            manifest=store,
            processed_metadata=[],
            processed_hashes={HASH_A},
            settings=settings(verify_sample=10),
            exif_reader=exif_reader(),
        )

        assert plan.verification == []
        store.close()


_test_fastskip_health__hash_a = "a" * 64
_test_fastskip_health__exif = "2026-12-01T17:12:30"


def _test_fastskip_health__make_photo(
    mount: Path, name: str, *, mtime_ns: int = 1000
) -> PhotoFile:
    """构造照片对象"""
    return PhotoFile(
        path=mount / "DCIM" / "100NZ502" / name,
        filename=name,
        size=100,
        modification_time=mtime_ns / 1_000_000_000,
        modification_time_ns=mtime_ns,
    )


def _test_fastskip_health__metadata(
    *,
    content_hash: str = _test_fastskip_health__hash_a,
    captured_local: str | None = _test_fastskip_health__exif,
) -> ProcessedMetadata:
    """构造账本元数据"""
    return ProcessedMetadata(
        content_hash=content_hash,
        src_name="DSC_0001.JPG",
        size=100,
        captured_local=captured_local,
    )


class TestHealthHelpers:
    """健康检查辅助函数正常路径"""

    def test_mtime_healthy(self, tmp_path):
        """mtime 分布合理时健康检查通过"""
        photos = [
            _test_fastskip_health__make_photo(
                tmp_path / "sd", f"DSC_{index:04d}.JPG", mtime_ns=1000 + index
            )
            for index in range(4)
        ]

        ok, reason = _check_mtime_health(photos)

        assert ok is True
        assert reason == "ok"

    def test_exif_top_ratio_at_threshold_is_healthy(self):
        """EXIF 最高占比未超过阈值时健康检查通过"""
        values = [f"2026-12-{day:02d}T17:12:30" for day in range(1, 11)]
        metadata_items = [
            _test_fastskip_health__metadata(
                content_hash=_test_fastskip_health__hash_a, captured_local=value
            )
            for value in values
            for _ in range(5)
        ]

        ok, reason = _check_exif_health({_test_fastskip_health__hash_a}, metadata_items)

        assert ok is True
        assert reason == "ok"


_test_fastskip_security__card_id = "linux-uuid:test-card"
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
        card_id=_test_fastskip_security__card_id,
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
            card_id=_test_fastskip_security__card_id,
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
            card_id=_test_fastskip_security__card_id,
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
            _test_fastskip_security__card_id,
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
                card_id=_test_fastskip_security__card_id,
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
            store._conn.execute(
                "DELETE FROM card_files WHERE card_id = ?",
                (_test_fastskip_security__card_id,),
            )
        store.upsert_entry(
            ManifestEntry(
                card_id=_test_fastskip_security__card_id,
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
                    _test_fastskip_security__card_id,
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
                card_id=_test_fastskip_security__card_id,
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
                captured_local="2026-12-01T17:12:30",
                captured_at_utc="2026-12-01T09:12:30Z",
                utc_offset_minutes=480,
                time_source="exif",
                offset_source="exif_offset",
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
                captured_local="2026-12-01T17:12:30",
                captured_at_utc="2026-12-01T09:12:30Z",
                utc_offset_minutes=480,
                time_source="exif",
                offset_source="exif_offset",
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
                captured_local="2026-12-01T17:12:30",
                captured_at_utc="2026-12-01T09:12:30Z",
                utc_offset_minutes=480,
                time_source="exif",
                offset_source="exif_offset",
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
                card_id=_test_fastskip_security__card_id,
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
                card_id=_test_fastskip_security__card_id,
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
        assert first.entries_for_card(_test_fastskip_security__card_id) == {}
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
        assert second.entries_for_card(_test_fastskip_security__card_id) == {}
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
