"""
同步流水线内部阶段测试

直接调用私有阶段方法，覆盖容量异常、滚动校验、清单写入失败等分支。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.source.cardid import CardIdentity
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
        pipeline.deps.backend.check_known_host.return_value = True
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
        pipeline.deps.backend.check_known_host.return_value = True
        pipeline._ledger.flush_outbox.return_value = 0
        pipeline._ledger.pull.return_value = 0
        pipeline._ledger.known_host_ids.return_value = {"host-1"}
        pipeline._store.processed_hashes.return_value = set()
        pipeline._store.processed_metadata.return_value = []

        with caplog.at_level("WARNING"):
            result = pipeline._prepare_ledger()

        assert result is None
        assert "Multiple hosts share this ledger" not in caplog.text

    def test_host_key_missing_keeps_detected_mount_point(self):
        """上传前失败时 JSON 仍应报告已识别的挂载点"""
        pipeline = make_pipeline()
        pipeline._store = MagicMock()
        pipeline._ledger = MagicMock()
        pipeline._detected_mount = Path("/media/card")
        pipeline.deps.backend.check_known_host.return_value = False

        result = pipeline._prepare_ledger()

        assert result is not None
        assert result.status is SyncStatus.HOST_KEY_MISSING
        assert result.mount_point == Path("/media/card")

    def test_nas_unreachable_keeps_detected_mount_point(self):
        """账本拉取失败时保留已识别挂载点"""
        pipeline = make_pipeline()
        pipeline._store = MagicMock()
        pipeline._ledger = MagicMock()
        pipeline._detected_mount = Path("/media/card")
        pipeline.deps.backend.check_known_host.return_value = True
        pipeline._ledger.flush_outbox.return_value = 0
        pipeline._ledger.pull.side_effect = RuntimeError("offline")

        result = pipeline._prepare_ledger()

        assert result is not None
        assert result.status is SyncStatus.NAS_UNREACHABLE
        assert result.mount_point == Path("/media/card")


class TestPreflightTarget:
    """NAS 目标可写性预检测试"""

    def test_unwritable_target_fails(self):
        """明确不可写时返回失败并播放失败音"""
        pipeline = make_pipeline()
        pipeline._detected_mount = Path("/media/card")
        pipeline.deps.uploader.check_target_writable.return_value = "unwritable"

        result = pipeline._preflight_target()

        assert result is not None
        assert result.status is SyncStatus.TARGET_UNWRITABLE
        assert result.exit_code == 1
        assert result.benign is False
        assert result.mount_point == Path("/media/card")
        pipeline.deps.feedback.play_failure.assert_called_once()

    def test_atomic_requirement_unsupported_fails(self):
        """后端缺少强制要求的原子不覆盖能力时在预检阶段拒绝上传"""
        pipeline = make_pipeline()
        pipeline._detected_mount = Path("/media/card")
        pipeline.deps.uploader.check_atomic_requirement.return_value = False

        result = pipeline._preflight_target()

        assert result is not None
        assert result.status is SyncStatus.TARGET_UNSUPPORTED
        assert result.exit_code == 1
        assert result.benign is False
        assert "atomic no-overwrite" in result.message
        assert "transfer.require_atomic_rename" in result.detail
        assert result.mount_point == Path("/media/card")
        pipeline.deps.uploader.check_target_writable.assert_not_called()
        pipeline.deps.feedback.play_failure.assert_called_once()

    def test_writable_target_continues(self):
        """可写时继续同步"""
        pipeline = make_pipeline()
        pipeline.deps.uploader.check_atomic_requirement.return_value = True
        pipeline.deps.uploader.check_target_writable.return_value = "writable"

        assert pipeline._preflight_target() is None
        pipeline.deps.feedback.play_failure.assert_not_called()

    def test_unknown_target_logs_warning(self, caplog):
        """无法判断时只告警并继续"""
        pipeline = make_pipeline()
        pipeline.deps.uploader.check_target_writable.return_value = "unknown"

        with caplog.at_level("WARNING"):
            assert pipeline._preflight_target() is None

        assert "Could not determine whether the NAS target is writable" in caplog.text


class TestCardIdentity:
    """卡片身份比较测试"""

    def test_same_card_id(self):
        """稳定卡标识一致时视为未变化"""
        pipeline = make_pipeline()
        assert pipeline._same_card_identity(make_card(), make_card()) is True

    def test_different_card_id(self):
        """稳定卡标识不同时视为变化"""
        pipeline = make_pipeline()
        assert (
            pipeline._same_card_identity(make_card("card-a"), make_card("card-b"))
            is False
        )

    def test_lost_card_id_is_treated_as_changed(self):
        """之前有稳定卡标识、之后读不到时按变化处理"""
        pipeline = make_pipeline()
        current = CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            label="SD",
            total_bytes=100,
        )
        assert pipeline._same_card_identity(make_card("card-a"), current) is False

    def test_fallback_to_capacity_and_label(self):
        """卡标识不可用时比较容量和卷标"""
        pipeline = make_pipeline()
        first = CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            label="SD",
            total_bytes=100,
        )
        same = CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            label="SD",
            total_bytes=100,
        )
        changed = CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            label="SD",
            total_bytes=200,
        )
        assert pipeline._same_card_identity(first, same) is True
        assert pipeline._same_card_identity(first, changed) is False

    def test_check_before_upload_rejects_changed_card(self):
        """上传前发现换卡时返回 SOURCE_CHANGED"""
        pipeline = make_pipeline()
        pipeline._detected_mount = None
        with patch.object(
            pipeline,
            "_identify_card",
            return_value=make_card("card-b"),
        ):
            result = pipeline._check_card_before_upload(
                Path("/media/sd"), make_card("card-a")
            )

        assert result is not None
        assert result.status is SyncStatus.SOURCE_CHANGED
        assert result.exit_code == 1
        pipeline.deps.feedback.play_failure.assert_called_once()

    def test_direct_upload_stops_when_card_changed_after_hash(self):
        """直传模式在哈希后、上传前发现换卡时不执行上传"""
        pipeline = make_pipeline()
        pipeline._store = MagicMock()
        pipeline._ledger = MagicMock()
        photo = make_photo(Path("/tmp"), "a.JPG")
        early = SyncResult(status=SyncStatus.SOURCE_CHANGED, message="changed")

        with (
            patch.object(pipeline, "_hash_candidates", return_value=([photo], None)),
            patch.object(pipeline, "_check_card_before_upload", return_value=early),
            patch.object(pipeline, "_upload") as upload,
        ):
            result = pipeline._direct_upload(
                Path("/media/sd"),
                make_card(),
                FastSkipPlan(),
                [photo],
                False,
            )

        assert result is early
        upload.assert_not_called()

    def test_check_before_upload_accepts_same_card(self):
        """上传前卡片未变化时继续"""
        pipeline = make_pipeline()
        with patch.object(
            pipeline,
            "_identify_card",
            return_value=make_card(),
        ):
            assert (
                pipeline._check_card_before_upload(Path("/media/sd"), make_card())
                is None
            )

    def test_unknown_identity_is_treated_as_same(self):
        """容量和标识都不可用时不做误报"""
        pipeline = make_pipeline()
        first = CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            label=None,
            total_bytes=None,
        )
        second = CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            label=None,
            total_bytes=None,
        )
        assert pipeline._same_card_identity(first, second) is True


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
            "nas_photosync.sync.planning.classify_photos",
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
