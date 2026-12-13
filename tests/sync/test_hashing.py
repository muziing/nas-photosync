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

    def test_hash_failure_returns_upload_failed(self, tmp_path):
        """候选照片无法读取时不能当作没有新照片"""
        pipeline = make_pipeline()
        pipeline._detected_mount = tmp_path
        photo = make_photo(tmp_path)
        photo.content_hash = None
        pipeline._store = MagicMock()
        pipeline._ledger = MagicMock()
        pipeline._processed = set()
        pipeline.deps.scanner.calculate_hashes.return_value = [photo]

        with patch(
            "nas_photosync.sync.hashing.identify_card",
            return_value=make_card(),
        ):
            new_photos, result = pipeline._hash_candidates(
                tmp_path,
                make_card(),
                FastSkipPlan(candidates=[photo]),
                [photo],
                True,
            )

        assert new_photos == []
        assert result is not None
        assert result.status is SyncStatus.UPLOAD_FAILED
        assert result.failed == 1
        assert result.mount_point == tmp_path
        pipeline.deps.feedback.play_failure.assert_called_once()

    def test_hash_failure_after_card_removed_reports_source_changed(self, tmp_path):
        """哈希失败且卡片身份丢失时返回 source_changed"""
        from nas_photosync.platforms.cardid import CardIdentity

        pipeline = make_pipeline()
        pipeline._detected_mount = tmp_path
        photo = make_photo(tmp_path)
        photo.content_hash = None
        pipeline._store = MagicMock()
        pipeline._ledger = MagicMock()
        pipeline._processed = set()
        pipeline.deps.scanner.calculate_hashes.return_value = [photo]

        removed = CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            total_bytes=None,
        )
        with patch(
            "nas_photosync.sync.hashing.identify_card",
            return_value=removed,
        ):
            new_photos, result = pipeline._hash_candidates(
                tmp_path,
                make_card(),
                FastSkipPlan(candidates=[photo]),
                [photo],
                True,
            )

        assert new_photos == []
        assert result is not None
        assert result.status is SyncStatus.SOURCE_CHANGED
        assert result.exit_code == 1
