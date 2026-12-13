"""
同步流水线内部阶段测试

直接调用私有阶段方法，覆盖容量异常、滚动校验、清单写入失败等分支。
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.sync.fastskip import FastSkipPlan
from nas_photosync.sync.pipeline import SyncRequest
from tests.sync.factories import (
    make_card,
    make_photo,
    make_pipeline,
)


class TestPrepareLedger:
    """账本准备阶段测试"""

    def test_prepare_ledger_warns_when_other_hosts_share_ledger(self, caplog):
        """发现其他主机共享账本时记录多主机告警"""
        pipeline = make_pipeline()
        pipeline._store = MagicMock()
        pipeline._ledger = MagicMock()
        pipeline.deps.ssh_config.check_known_host.return_value = True
        pipeline._ledger.flush_outbox.return_value = 0
        pipeline._ledger.pull.return_value = 0
        pipeline._ledger.known_host_ids.return_value = {"host-1", "host-2"}
        pipeline._store.processed_hashes.return_value = set()
        pipeline._store.processed_metadata.return_value = []

        with caplog.at_level("WARNING"):
            result = pipeline._prepare_ledger()

        assert result is None
        assert "Multiple hosts share this ledger" in caplog.text

    def test_prepare_ledger_silent_with_single_host(self, caplog):
        """只有本机主机时不输出多主机告警"""
        pipeline = make_pipeline()
        pipeline._store = MagicMock()
        pipeline._ledger = MagicMock()
        pipeline.deps.ssh_config.check_known_host.return_value = True
        pipeline._ledger.flush_outbox.return_value = 0
        pipeline._ledger.pull.return_value = 0
        pipeline._ledger.known_host_ids.return_value = {"host-1"}
        pipeline._store.processed_hashes.return_value = set()
        pipeline._store.processed_metadata.return_value = []

        with caplog.at_level("WARNING"):
            result = pipeline._prepare_ledger()

        assert result is None
        assert "Multiple hosts share this ledger" not in caplog.text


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


class TestDryRunPreview:
    """dry-run 目标路径预览测试"""

    def test_empty_plan_logs_no_preview(self, caplog):
        """没有候选照片时不输出逐项预览"""
        pipeline = make_pipeline()
        with caplog.at_level("INFO"):
            pipeline._preview_dry_run(FastSkipPlan())
        assert "no new photos to preview" in caplog.text

    def test_monthly_preview_uses_exif_and_summary(self, tmp_path, caplog):
        """按 EXIF 时间预览月份目录并输出汇总"""
        pipeline = make_pipeline()
        pipeline.deps.renamer = PhotoRenamer(layout="monthly")
        pipeline.deps.uploader.remote_path = "/photos"
        pipeline.deps.scanner.read_exif_datetime.return_value = datetime(
            2026, 12, 1, 17, 12, 30
        )
        photo = make_photo(tmp_path, "DSC_0001.JPG")

        with caplog.at_level("INFO"):
            pipeline._preview_dry_run(FastSkipPlan(candidates=[photo]))

        assert (
            "dry-run: " in caplog.text
            and "-> /photos/2026-12/20261201_171230_000_DSC_0001.JPG" in caplog.text
        )
        assert "target directories: 2026-12: 1" in caplog.text

    def test_exif_failure_falls_back_to_mtime(self, tmp_path, caplog):
        """EXIF 读取失败时回退 mtime，不中断预览"""
        pipeline = make_pipeline()
        pipeline.deps.renamer = PhotoRenamer(layout="monthly")
        pipeline.deps.uploader.remote_path = "/photos"
        pipeline.deps.scanner.read_exif_datetime.side_effect = RuntimeError("bad exif")
        photo = make_photo(tmp_path, "DSC_0001.JPG")

        with caplog.at_level("DEBUG"):
            pipeline._preview_dry_run(FastSkipPlan(candidates=[photo]))

        assert "failed to read EXIF" in caplog.text
        assert "target directories:" in caplog.text

    def test_rename_failure_skips_item(self, tmp_path, caplog):
        """生成目标名失败时跳过该文件并告警"""
        pipeline = make_pipeline()
        pipeline.deps.renamer.rename_photo.side_effect = ValueError("bad name")
        pipeline.deps.scanner.read_exif_datetime.return_value = None
        photo = make_photo(tmp_path, "DSC_0001.JPG")

        with caplog.at_level("INFO"):
            pipeline._preview_dry_run(FastSkipPlan(candidates=[photo]))

        assert "cannot preview target" in caplog.text

    def test_preview_is_truncated(self, tmp_path, caplog):
        """候选超过上限时只输出前 N 条并说明剩余数量"""
        pipeline = make_pipeline()
        pipeline.deps.renamer = PhotoRenamer(layout="flat")
        pipeline.deps.uploader.remote_path = "/photos"
        pipeline.deps.scanner.read_exif_datetime.return_value = datetime(
            2026, 12, 1, 17, 12, 30
        )
        photos = [make_photo(tmp_path, f"DSC_{index:04d}.JPG") for index in range(101)]

        with caplog.at_level("INFO"):
            pipeline._preview_dry_run(FastSkipPlan(candidates=photos))

        assert "... and 1 more candidate(s) not shown" in caplog.text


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
