"""快速跳过分类器测试"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

from snapsync.media.scanner import PhotoFile
from snapsync.platforms.cardid import CardIdentity
from snapsync.storage.ledger_store import ProcessedMetadata
from snapsync.storage.manifest import CardRecord, ManifestEntry, ManifestStore
from snapsync.sync.fastskip import (
    FastSkipSettings,
    _check_exif_health,
    _check_mtime_health,
    _parse_ledger_exif,
    classify_photos,
    normalize_relpath,
    photo_mtime_ns,
)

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
    exif_time: str | None = EXIF,
) -> ProcessedMetadata:
    """构造账本元数据"""
    return ProcessedMetadata(
        content_hash=content_hash,
        src_name=src_name,
        size=size,
        exif_time=exif_time,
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


class TestHelpers:
    """辅助函数测试"""

    def test_normalize_relpath(self, tmp_path):
        """相对路径使用 POSIX 风格"""
        mount = tmp_path / "sd"
        photo = make_photo(mount, "DSC_0001.JPG")
        expected = relkey("DCIM/100NZ502/DSC_0001.JPG")
        assert normalize_relpath(photo.path, mount) == expected

    def test_photo_mtime_ns_fallback(self, tmp_path):
        """缺少纳秒字段时从浮点时间回退"""
        photo = PhotoFile(
            path=tmp_path / "a.JPG",
            filename="a.JPG",
            size=1,
            modification_time=1.5,
        )
        assert photo_mtime_ns(photo) == 1_500_000_000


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
            verified_ts=None,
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
            verified_ts=None,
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


class TestHealthHelpers:
    """健康检查辅助函数正常路径"""

    def test_mtime_healthy(self, tmp_path):
        """mtime 分布合理时健康检查通过"""
        photos = [
            make_photo(tmp_path / "sd", f"DSC_{index:04d}.JPG", mtime_ns=1000 + index)
            for index in range(4)
        ]

        ok, reason = _check_mtime_health(photos)

        assert ok is True
        assert reason == "ok"

    def test_exif_top_ratio_at_threshold_is_healthy(self):
        """EXIF 最高占比未超过阈值时健康检查通过"""
        values = [f"2026-12-{day:02d}T17:12:30" for day in range(1, 11)]
        metadata_items = [
            metadata(content_hash=HASH_A, exif_time=value)
            for value in values
            for _ in range(5)
        ]

        ok, reason = _check_exif_health({HASH_A}, metadata_items)

        assert ok is True
        assert reason == "ok"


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
            processed_metadata=[metadata(exif_time=None)],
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

    def test_default_exif_time_disables_l1(self, tmp_path):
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
            processed_metadata=[metadata(exif_time="1999-01-01T00:00:00")],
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
        """L1 读取 EXIF 失败时回退"""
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
            processed_metadata=[metadata(exif_time="invalid")],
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
            verified_ts=None,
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
