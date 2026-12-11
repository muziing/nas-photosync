"""
同步流水线内部阶段测试

直接调用私有阶段方法，覆盖容量异常、滚动校验、清单写入失败等分支。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from snapsync.core.results import SyncResult, SyncStatus
from snapsync.media.scanner import PhotoFile
from snapsync.platforms.cardid import CardIdentity
from snapsync.storage.manifest import CardRecord, ManifestEntry
from snapsync.sync.fastskip import (
    FastSkipPlan,
    VerificationMatch,
)
from snapsync.sync.pipeline import SyncPipeline, SyncRequest


def make_photo(tmp_path: Path, name: str = "a.JPG") -> PhotoFile:
    return PhotoFile(
        path=tmp_path / name,
        filename=name,
        size=100,
        modification_time=1000.0,
        modification_time_ns=1000_000_000_000,
        content_hash=None,
    )


def make_card(card_id: str = "linux-uuid:test-card") -> CardIdentity:
    return CardIdentity(
        card_id=card_id,
        source="linux_uuid",
        reliable=True,
        total_bytes=1024,
    )


def make_entry(relpath: str, content_hash: str) -> ManifestEntry:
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
    deps = MagicMock()
    deps.config.fast_skip_known = "auto"
    deps.config.verify_sample = 50
    deps.config.full_hash_interval_days = 30
    deps.host_id = "host-1"
    pipeline = SyncPipeline(deps)
    pipeline._request = SyncRequest()
    return pipeline


class TestIdentifyCard:
    """卡片识别与克隆卡检测测试"""

    def test_capacity_mismatch_marks_unreliable(self, tmp_path):
        """容量与历史记录不一致时按不可靠卡处理"""
        pipeline = make_pipeline()
        pipeline._manifest = MagicMock()
        pipeline._manifest.get_card.return_value = CardRecord(
            card_id="linux-uuid:test-card",
            identity_source="linux_uuid",
            reliable=True,
            label="SD",
            total_bytes=1000,
            initialized=True,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )

        with patch(
            "snapsync.sync.pipeline.identify_card",
            return_value=make_card(),
        ):
            card = pipeline._identify_card(tmp_path)

        assert card.card_id is None
        assert card.reliable is False

    def test_overdue_full_hash_logs_warning(self, tmp_path, caplog):
        """超过全量哈希间隔时记录提醒"""
        import logging

        pipeline = make_pipeline()
        pipeline._manifest = MagicMock()
        pipeline._manifest.get_card.return_value = CardRecord(
            card_id="linux-uuid:test-card",
            identity_source="linux_uuid",
            reliable=True,
            label="SD",
            total_bytes=1024,
            initialized=True,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
            last_full_hash_ts="2020-01-01T00:00:00Z",
        )

        with patch(
            "snapsync.sync.pipeline.identify_card",
            return_value=make_card(),
        ):
            with caplog.at_level(logging.WARNING):
                card = pipeline._identify_card(tmp_path)

        assert card.card_id == "linux-uuid:test-card"
        assert "距离上次全量哈希" in caplog.text

    def test_without_manifest_returns_card(self, tmp_path):
        """清单不可用时直接返回原始卡片标识"""
        pipeline = make_pipeline()
        pipeline._manifest = None

        with patch(
            "snapsync.sync.pipeline.identify_card",
            return_value=make_card(),
        ):
            assert pipeline._identify_card(tmp_path).card_id == "linux-uuid:test-card"


class TestVerifySamples:
    """滚动校验阶段测试"""

    def _verification(self, photo: PhotoFile, expected: str) -> VerificationMatch:
        return VerificationMatch(
            photo=photo,
            relpath="a.JPG",
            expected_hash=expected,
            entry=make_entry("a.JPG", expected),
        )

    def test_no_verification_returns_plan(self, tmp_path):
        pipeline = make_pipeline()
        plan = FastSkipPlan(trusted=[])

        result, full_hash = pipeline._verify_samples(
            plan,
            make_card(),
            [make_photo(tmp_path)],
        )

        assert result is plan
        assert full_hash is True

    def test_successful_verification_marks_verified(self, tmp_path):
        """校验一致时写入验证时间"""
        pipeline = make_pipeline()
        photo = make_photo(tmp_path)
        expected = "a" * 64
        plan = FastSkipPlan(verification=[self._verification(photo, expected)])
        pipeline._manifest = MagicMock()

        def hash_photo(photos):
            for item in photos:
                item.content_hash = expected
            return photos

        pipeline.deps.scanner.calculate_hashes.side_effect = hash_photo

        result, _ = pipeline._verify_samples(plan, make_card(), [photo])

        assert result is plan
        pipeline._manifest.mark_verified.assert_called_once_with(
            "linux-uuid:test-card",
            "a.JPG",
            expected,
        )

    def test_mismatch_falls_back_to_full_hash(self, tmp_path, caplog):
        """校验不一致时整卡回退全量哈希"""
        import logging

        pipeline = make_pipeline()
        photo = make_photo(tmp_path)
        plan = FastSkipPlan(verification=[self._verification(photo, "a" * 64)])
        pipeline._manifest = MagicMock()

        def hash_photo(photos):
            for item in photos:
                item.content_hash = "b" * 64
            return photos

        pipeline.deps.scanner.calculate_hashes.side_effect = hash_photo

        with caplog.at_level(logging.ERROR):
            result, full_hash = pipeline._verify_samples(plan, make_card(), [photo])

        assert full_hash is True
        assert result.candidates == [photo]
        assert result.reasons.get("verification_mismatch") == 1
        pipeline._manifest.mark_card_unverified.assert_called_once()
        assert "滚动校验发现" in caplog.text

    def test_manifest_errors_do_not_block_sync(self, tmp_path):
        """清单标记失败只记录警告"""
        pipeline = make_pipeline()
        photo = make_photo(tmp_path)
        expected = "a" * 64
        plan = FastSkipPlan(verification=[self._verification(photo, expected)])
        pipeline._manifest = MagicMock()
        pipeline._manifest.mark_verified.side_effect = RuntimeError("write failed")

        def hash_photo(photos):
            for item in photos:
                item.content_hash = expected
            return photos

        pipeline.deps.scanner.calculate_hashes.side_effect = hash_photo

        result, _ = pipeline._verify_samples(plan, make_card(), [photo])

        assert result is plan

    def test_unverified_mark_failure_does_not_block_sync(self, tmp_path):
        """标记未验证失败只记录警告"""
        pipeline = make_pipeline()
        photo = make_photo(tmp_path)
        plan = FastSkipPlan(verification=[self._verification(photo, "a" * 64)])
        pipeline._manifest = MagicMock()
        pipeline._manifest.mark_card_unverified.side_effect = RuntimeError("broken")

        def hash_photo(photos):
            for item in photos:
                item.content_hash = "b" * 64
            return photos

        pipeline.deps.scanner.calculate_hashes.side_effect = hash_photo

        result, _ = pipeline._verify_samples(plan, make_card(), [photo])

        assert result.reasons.get("verification_mismatch") == 1

    def test_successful_verification_without_manifest(self, tmp_path):
        """清单不可用时校验成功也不写验证状态"""
        pipeline = make_pipeline()
        photo = make_photo(tmp_path)
        expected = "a" * 64
        plan = FastSkipPlan(verification=[self._verification(photo, expected)])
        pipeline._manifest = None

        def hash_photo(photos):
            for item in photos:
                item.content_hash = expected
            return photos

        pipeline.deps.scanner.calculate_hashes.side_effect = hash_photo

        result, _ = pipeline._verify_samples(plan, make_card(), [photo])

        assert result is plan

    def test_successful_verification_skips_empty_hash(self, tmp_path):
        """校验结果没有哈希时跳过清单写入"""
        pipeline = make_pipeline()
        photo = make_photo(tmp_path)
        photo.content_hash = ""
        plan = FastSkipPlan(
            verification=[
                VerificationMatch(
                    photo=photo,
                    relpath="a.JPG",
                    expected_hash="",
                    entry=make_entry("a.JPG", ""),
                )
            ]
        )
        pipeline._manifest = MagicMock()

        pipeline.deps.scanner.calculate_hashes.return_value = [photo]

        result, _ = pipeline._verify_samples(plan, make_card(), [photo])

        assert result is plan
        pipeline._manifest.mark_verified.assert_not_called()

    def test_mismatch_without_manifest_skips_mark(self, tmp_path):
        """清单不可用时不标记未验证"""
        pipeline = make_pipeline()
        photo = make_photo(tmp_path)
        plan = FastSkipPlan(verification=[self._verification(photo, "a" * 64)])
        pipeline._manifest = None

        def hash_photo(photos):
            for item in photos:
                item.content_hash = "b" * 64
            return photos

        pipeline.deps.scanner.calculate_hashes.side_effect = hash_photo

        result, _ = pipeline._verify_samples(plan, make_card(), [photo])

        assert result.reasons.get("verification_mismatch") == 1


class TestBuildPlanAndHash:
    """分类计划与候选哈希阶段测试"""

    def test_build_plan_without_manifest(self, tmp_path):
        """清单不可用时全部作为候选"""
        pipeline = make_pipeline()
        pipeline._manifest = None
        photo = make_photo(tmp_path)
        pipeline._request = SyncRequest(verify_sample=-5)

        plan = pipeline._build_plan(tmp_path, make_card(), [photo])

        assert plan.candidates == [photo]
        assert plan.reasons.get("manifest_unavailable") == 1

    def test_build_plan_with_reasonless_result(self, tmp_path):
        """分类结果没有原因统计时不写 debug 日志"""
        pipeline = make_pipeline()
        pipeline._manifest = MagicMock()
        photo = make_photo(tmp_path)
        expected = FastSkipPlan(candidates=[photo])

        with patch(
            "snapsync.sync.pipeline.classify_photos",
            return_value=expected,
        ):
            plan = pipeline._build_plan(tmp_path, make_card(), [photo])

        assert plan is expected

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
            "snapsync.sync.pipeline._update_manifest_after_scan",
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


class TestResolveMount:
    """候选卷解析分支测试"""

    def test_multiple_candidates_picks_first_camera(self, tmp_path):
        """多个候选卷时选择第一张相机卡"""
        pipeline = make_pipeline()
        first = tmp_path / "first"
        second = tmp_path / "second"
        pipeline.deps.detector.detect_camera_sd_card.side_effect = [False, True]

        with patch(
            "snapsync.sync.pipeline.list_candidate_mounts",
            return_value=[first, second],
        ):
            mount, result = pipeline._resolve_mount()

        assert mount == second
        assert result is None
        assert pipeline.deps.detector.detect_camera_sd_card.call_count == 2

    def test_no_candidates_in_udev_mode_is_silent(self):
        """udev 模式下没有候选卷时不响铃"""
        pipeline = make_pipeline()
        pipeline._request = SyncRequest(udev_mode=True)

        with patch("snapsync.sync.pipeline.list_candidate_mounts", return_value=[]):
            mount, result = pipeline._resolve_mount()

        assert mount is None
        assert result is not None
        assert result.status is SyncStatus.NOT_CAMERA_CARD
        assert result.benign is True
        pipeline.deps.feedback.play_failure.assert_not_called()

    def test_candidates_without_camera_in_udev_mode_is_silent(self, tmp_path):
        """udev 模式下候选卷都不是相机卡时不响铃"""
        pipeline = make_pipeline()
        pipeline._request = SyncRequest(udev_mode=True)
        pipeline.deps.detector.detect_camera_sd_card.return_value = False

        with patch(
            "snapsync.sync.pipeline.list_candidate_mounts",
            return_value=[tmp_path / "usb"],
        ):
            mount, result = pipeline._resolve_mount()

        assert mount is None
        assert result is not None
        assert result.benign is True
        pipeline.deps.feedback.play_failure.assert_not_called()


class TestRunCleanup:
    """run 清理阶段异常测试"""

    def test_dry_run_udev_is_silent(self, tmp_path):
        """udev dry-run 不播放成功提示音"""
        pipeline = make_pipeline()
        request = SyncRequest(dry_run=True, udev_mode=True)
        pipeline._request = request
        pipeline._resolve_mount = MagicMock(return_value=(tmp_path, None))
        pipeline.deps.scanner.scan_directory.return_value = [make_photo(tmp_path)]
        pipeline._prepare_ledger = MagicMock(return_value=None)
        pipeline._identify_card = MagicMock(return_value=make_card())
        pipeline._build_plan = MagicMock(return_value=FastSkipPlan())

        result = pipeline._run(request)

        assert result.status is SyncStatus.SUCCESS
        assert result.message.startswith("dry-run:")
        pipeline.deps.feedback.play_success.assert_not_called()

    def test_manifest_close_failure_is_logged(self, caplog):
        """清单关闭失败不掩盖主结果"""
        import logging

        pipeline = make_pipeline()
        pipeline.deps.config.fast_skip_known = "auto"
        pipeline.deps.store_factory.return_value = MagicMock()
        manifest = MagicMock()
        manifest.close.side_effect = RuntimeError("close failed")
        pipeline.deps.manifest_factory.return_value = manifest
        pipeline.deps.ledger_factory.return_value = MagicMock()
        expected = SyncResult(status=SyncStatus.SUCCESS)

        with patch.object(pipeline, "_run", return_value=expected):
            with caplog.at_level(logging.WARNING):
                result = pipeline.run(SyncRequest())

        assert result is expected
        assert "关闭清单失败" in caplog.text
        pipeline.deps.store_factory.return_value.close.assert_called_once()
