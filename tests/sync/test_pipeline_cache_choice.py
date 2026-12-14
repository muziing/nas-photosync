"""流水线在视频超出缓存时的直传回退判断"""

from __future__ import annotations

from pathlib import Path

from tests.sync.factories import make_photo, make_pipeline


def _set_performance(pipeline, cache_dir: Path, **overrides) -> None:
    """写入真实的 performance 配置字典"""
    performance = {
        "use_local_cache": True,
        "cache_dir": str(cache_dir),
        "max_cache_size_gb": 20.0,
        "cache_min_free_gb": 0.0,
    }
    performance.update(overrides)
    pipeline.deps.config.performance = performance


def test_empty_candidates_and_non_dict_performance(tmp_path):
    """没有候选或配置不可用时保持 staging"""
    pipeline = make_pipeline()
    assert pipeline._cache_can_hold_candidates([]) is True
    pipeline.deps.config.performance = "not-a-dict"
    assert pipeline._cache_can_hold_candidates([make_photo(tmp_path)]) is True


def test_largest_file_exceeding_cache_falls_back(tmp_path):
    """单文件超过有效缓存上限时返回 False"""
    pipeline = make_pipeline()
    _set_performance(
        pipeline,
        tmp_path / "cache",
        max_cache_size_gb=1e-9,
    )
    photo = make_photo(tmp_path)
    photo.size = 10 * 1024**2
    assert pipeline._cache_can_hold_candidates([photo]) is False


def test_reserved_space_exhausts_cache(tmp_path):
    """可用空间减去保留空间不大于 0 时返回 False"""
    pipeline = make_pipeline()
    _set_performance(
        pipeline,
        tmp_path / "cache",
        cache_min_free_gb=10**9,
    )
    assert pipeline._cache_can_hold_candidates([make_photo(tmp_path)]) is False


def test_cache_dir_error_falls_back(tmp_path):
    """缓存目录不可用时自动直传"""
    pipeline = make_pipeline()
    blocker = tmp_path / "blocker"
    blocker.write_text("file", encoding="utf-8")
    _set_performance(pipeline, blocker / "cache")
    assert pipeline._cache_can_hold_candidates([make_photo(tmp_path)]) is False


def test_invalid_numeric_config_uses_defaults(tmp_path):
    """非法缓存数值回退默认，不阻断同步"""
    pipeline = make_pipeline()
    _set_performance(
        pipeline,
        tmp_path / "cache",
        max_cache_size_gb="bad",
        cache_min_free_gb="bad",
    )
    assert pipeline._cache_can_hold_candidates([make_photo(tmp_path)]) is True


def test_run_falls_back_to_direct_when_video_exceeds_cache(tmp_path, monkeypatch):
    """流水线在候选超过缓存时直接走直传分支"""
    from unittest.mock import MagicMock

    from nas_photosync.core.results import SyncResult, SyncStatus
    from nas_photosync.sync.fastskip_models import FastSkipPlan
    from tests.sync.factories import make_card

    pipeline = make_pipeline()
    _set_performance(
        pipeline,
        tmp_path / "cache",
        max_cache_size_gb=1e-9,
    )
    photo = make_photo(tmp_path, "video.mp4")
    photo.size = 10 * 1024**2
    plan = FastSkipPlan.candidates_only([photo], reason="test")
    pipeline._resolve_mount = lambda: (tmp_path, None)
    pipeline.deps.scanner.scan_directory.return_value = [photo]
    pipeline._prepare_ledger = lambda: None
    pipeline._preflight_target = lambda: None
    pipeline._identify_card = lambda _mount: make_card()
    pipeline._build_plan = lambda *_args: plan
    pipeline._verify_samples = lambda *_args: (plan, False)
    pipeline._stage_and_upload = MagicMock()
    pipeline._direct_upload = MagicMock(
        return_value=SyncResult(status=SyncStatus.SUCCESS)
    )
    pipeline._same_card_identity = lambda *_args: True

    result = pipeline._run(pipeline._request)

    assert result.status is SyncStatus.SUCCESS
    pipeline._stage_and_upload.assert_not_called()
    pipeline._direct_upload.assert_called_once()
