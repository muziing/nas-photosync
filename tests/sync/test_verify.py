"""
滚动校验阶段测试

覆盖校验一致、校验不一致整卡回退、清单写入失败与无清单场景。
"""

from __future__ import annotations

from unittest.mock import MagicMock

from nas_photosync.media.scanner import PhotoFile
from nas_photosync.sync.fastskip import FastSkipPlan, VerificationMatch
from tests.sync.factories import make_card, make_entry, make_photo, make_pipeline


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
        assert "Spot check found" in caplog.text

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
