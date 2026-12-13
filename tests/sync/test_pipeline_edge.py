"""
同步流水线内部阶段测试

直接调用私有阶段方法，覆盖容量异常、滚动校验、清单写入失败等分支。
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.sync.fastskip import FastSkipPlan
from nas_photosync.sync.pipeline import SyncRequest
from tests.sync.factories import (
    make_card,
    make_photo,
    make_pipeline,
)


class TestBuildPlan:
    """分类计划测试"""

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
            "nas_photosync.sync.pipeline.classify_photos",
            return_value=expected,
        ):
            plan = pipeline._build_plan(tmp_path, make_card(), [photo])

        assert plan is expected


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
        assert "Failed to close the manifest" in caplog.text
        pipeline.deps.store_factory.return_value.close.assert_called_once()
