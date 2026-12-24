"""
同步计划共享逻辑测试

覆盖降级原因优先级、清单缺失回退与滚动校验参数传递。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from nas_photosync.source.cardid import CardIdentity
from nas_photosync.sync.fastskip import FastSkipPlan
from nas_photosync.sync.planning import build_fast_skip_plan


def _config() -> SimpleNamespace:
    """构造最小快速跳过配置视图"""
    return SimpleNamespace(fast_skip_known="auto", verified_ttl_days=30)


def _card() -> CardIdentity:
    """构造卡片身份"""
    return CardIdentity(card_id="card-1", source="linux_uuid", reliable=True)


def test_degraded_reason_takes_priority_over_missing_manifest(tmp_path: Path) -> None:
    """显式降级原因优先于清单缺失并跳过分类器"""
    photos = [MagicMock()]
    with patch("nas_photosync.sync.planning.classify_photos") as classify:
        plan = build_fast_skip_plan(
            photos=photos,
            mount_point=tmp_path,
            card=_card(),
            manifest=None,
            processed_metadata=[],
            processed_hashes=set(),
            config=_config(),
            full_hash=False,
            verify_sample=10,
            degraded_reason="ledger_cache_permissions_untrusted",
            exif_reader=lambda _path: None,
        )
    classify.assert_not_called()
    assert plan.candidates == photos
    assert plan.reasons == {"ledger_cache_permissions_untrusted": 1}


def test_missing_manifest_returns_candidates_only(tmp_path: Path) -> None:
    """清单不可用时全部照片作为候选"""
    photos = [MagicMock()]
    plan = build_fast_skip_plan(
        photos=photos,
        mount_point=tmp_path,
        card=_card(),
        manifest=None,
        processed_metadata=[],
        processed_hashes=set(),
        config=_config(),
        full_hash=False,
        exif_reader=lambda _path: None,
    )
    assert isinstance(plan, FastSkipPlan)
    assert plan.candidates == photos
    assert plan.reasons == {"manifest_unavailable": 1}


def test_verify_sample_and_full_hash_reach_classifier(tmp_path: Path) -> None:
    """正常路径将 verify_sample 与 full_hash 传入快速跳过设置"""
    photos = [MagicMock()]
    manifest = MagicMock()
    expected = FastSkipPlan(candidates=photos)
    with patch(
        "nas_photosync.sync.planning.classify_photos",
        return_value=expected,
    ) as classify:
        plan = build_fast_skip_plan(
            photos=photos,
            mount_point=tmp_path,
            card=_card(),
            manifest=manifest,
            processed_metadata=[],
            processed_hashes=set(),
            config=_config(),
            full_hash=True,
            verify_sample=12,
            exif_reader=lambda _path: None,
        )
    assert plan is expected
    settings = classify.call_args.kwargs["settings"]
    assert settings.full_hash is True
    assert settings.verify_sample == 12
    assert settings.verified_ttl_days == 30


def test_resolve_preview_targets_without_resolver_reads_single_exif(tmp_path) -> None:
    """未提供解析器时按单文件 EXIF 或 mtime 命名"""
    from datetime import datetime

    from nas_photosync.core.photo import PhotoFile
    from nas_photosync.media.renamer import PhotoRenamer
    from nas_photosync.sync.planning import resolve_preview_targets

    photo = PhotoFile(
        path=tmp_path / "a.JPG",
        filename="a.JPG",
        size=1,
        modification_time=1.0,
    )
    scanner = MagicMock()
    scanner.read_exif_datetime.return_value = datetime(2026, 12, 1, 12, 0, 0)
    renamer = PhotoRenamer()
    resolved = resolve_preview_targets(
        [photo],
        scanner=scanner,
        renamer=renamer,
        log_prefix="test",
    )
    assert resolved[0][1] == "20261201_120000_000_a.JPG"
