"""
候选照片哈希阶段测试

覆盖清单更新失败不阻塞上传、udev 无新照片静默等分支。
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from nas_photosync.core.results import SyncStatus
from nas_photosync.sync.fastskip import FastSkipPlan
from nas_photosync.sync.pipeline import SyncRequest
from tests.sync.factories import make_card, make_photo, make_pipeline


class TestHashCandidates:
    """候选哈希阶段测试"""

    def test_hash_candidates_manifest_failure_is_ignored(self, tmp_path):
        """清单更新失败不影响后续上传"""
        pipeline = make_pipeline()
        photo = make_photo(tmp_path)
        photo.content_hash = "a" * 64
        pipeline._store = MagicMock()
        pipeline._ledger = MagicMock()
        pipeline._processed = set()
        pipeline.deps.scanner.calculate_hashes.return_value = [photo]

        with patch(
            "nas_photosync.sync.hashing._update_manifest_after_scan",
            side_effect=RuntimeError("manifest broken"),
        ):
            new_photos, result = pipeline._hash_candidates(
                tmp_path,
                make_card(),
                FastSkipPlan(candidates=[photo]),
                [photo],
                True,
            )

        assert result is None
        assert new_photos == [photo]

    def test_hash_candidates_no_new_photos_in_udev_mode(self, tmp_path):
        """udev 模式下没有新照片时不响铃"""
        pipeline = make_pipeline()
        pipeline._request = SyncRequest(udev_mode=True)
        photo = make_photo(tmp_path)
        photo.content_hash = "a" * 64
        pipeline._store = MagicMock()
        pipeline._ledger = MagicMock()
        pipeline._processed = {"a" * 64}
        pipeline.deps.scanner.calculate_hashes.return_value = [photo]

        new_photos, result = pipeline._hash_candidates(
            tmp_path,
            make_card(),
            FastSkipPlan(candidates=[photo]),
            [photo],
            True,
        )

        assert new_photos == []
        assert result is not None
        assert result.status is SyncStatus.SUCCESS
        pipeline.deps.feedback.play_success.assert_not_called()
