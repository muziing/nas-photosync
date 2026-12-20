"""
同步流水线依赖注入测试

直接构造 :class:`SyncDeps`，不 patch 流水线模块中的类。
"""

from __future__ import annotations

import logging
from pathlib import Path
from unittest.mock import MagicMock, patch

from nas_photosync.app.config import Config
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.sync.fastskip import FastSkipPlan
from nas_photosync.sync.pipeline import SyncDeps, SyncPipeline, SyncRequest
from tests.sync.factories import make_card, make_photo


def make_deps(tmp_path, *, lifecycle_hooks=None) -> SyncDeps:
    """构造一组全部为替身的同步依赖"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    return SyncDeps(
        config=config,
        detector=MagicMock(),
        scanner=MagicMock(),
        uploader=MagicMock(),
        feedback=MagicMock(),
        renamer=MagicMock(),
        resolver=MagicMock(),
        backend=MagicMock(),
        paths=MagicMock(),
        host_id="test-host",
        store_factory=MagicMock(),
        ledger_factory=MagicMock(),
        manifest_factory=MagicMock(return_value=None),
        lifecycle_hooks=lifecycle_hooks,
    )


class RecordingLifecycleSink:
    """记录生命周期事件调用的测试替身"""

    def __init__(self, log: list[str] | None = None) -> None:
        """保存调用日志与事件记录"""
        self.log = log if log is not None else []
        self.started: list[dict[str, object]] = []
        self.ejected: list[dict[str, object]] = []

    def emit_started(self, *, mount_point: Path, device: str | None) -> None:
        """记录 started 事件"""
        self.started.append({"mount_point": mount_point, "device": device})
        self.log.append("started")

    def emit_ejected(self, *, mount_point: Path, device: str | None) -> None:
        """记录 ejected 事件"""
        self.ejected.append({"mount_point": mount_point, "device": device})
        self.log.append("ejected")


class TestSyncPipelineDeps:
    """通过注入依赖测试流水线分支"""

    def test_no_candidate_mount_returns_not_camera(self, tmp_path):
        """没有候选卷时返回非相机卡并播放失败音"""
        deps = make_deps(tmp_path)
        pipeline = SyncPipeline(deps)

        with patch(
            "nas_photosync.sync.discovery.list_candidate_mounts", return_value=[]
        ):
            result = pipeline.run(SyncRequest())

        assert result.status is SyncStatus.NOT_CAMERA_CARD
        deps.feedback.play_failure.assert_called_once()
        deps.feedback.notify_started.assert_not_called()
        deps.store_factory.return_value.close.assert_called_once()

    def test_explicit_mount_rejected_by_detector(self, tmp_path):
        """显式挂载点被检测器拒绝时返回非相机卡"""
        deps = make_deps(tmp_path)
        deps.detector.detect_camera_sd_card.return_value = False
        pipeline = SyncPipeline(deps)

        result = pipeline.run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.NOT_CAMERA_CARD
        assert result.mount_point == tmp_path
        deps.feedback.play_failure.assert_called_once()

    def test_udev_mode_suppresses_failure_sound(self, tmp_path):
        """udev 模式下非相机卡是良性跳过且不响铃"""
        deps = make_deps(tmp_path)
        deps.detector.detect_camera_sd_card.return_value = False
        pipeline = SyncPipeline(deps)

        result = pipeline.run(SyncRequest(mount_point=tmp_path, udev_mode=True))

        assert result.status is SyncStatus.NOT_CAMERA_CARD
        assert result.benign is True
        deps.feedback.play_failure.assert_not_called()

    def test_started_and_ejected_notifications(self, tmp_path):
        """识别到相机卡后发送开始通知，卸载成功后发送卸载通知"""
        deps = make_deps(tmp_path)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []
        pipeline = SyncPipeline(deps)

        result = pipeline.run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.NO_PHOTOS
        deps.feedback.notify_started.assert_called_once_with(tmp_path)
        deps.feedback.notify_ejected.assert_called_once_with(tmp_path)

    def test_eject_notification_skipped_when_unmount_fails(self, tmp_path):
        """卸载失败时不发送卸载通知"""
        deps = make_deps(tmp_path)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []
        deps.detector.unmount_sd_card.return_value = False
        pipeline = SyncPipeline(deps)

        pipeline.run(SyncRequest(mount_point=tmp_path))

        deps.feedback.notify_ejected.assert_not_called()

    def test_dry_run_sends_started_but_not_ejected(self, tmp_path):
        """dry-run 发送开始通知，但不卸载也不发卸载通知"""
        deps = make_deps(tmp_path)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []
        pipeline = SyncPipeline(deps)

        pipeline.run(SyncRequest(mount_point=tmp_path, dry_run=True))

        deps.feedback.notify_started.assert_called_once_with(tmp_path)
        deps.feedback.notify_ejected.assert_not_called()
        deps.detector.unmount_sd_card.assert_not_called()

    def test_never_policy_sends_started_but_not_ejected(self, tmp_path):
        """never 策略下不卸载，也不发送卸载通知"""
        deps = make_deps(tmp_path)
        deps.config._config["source"]["eject"] = "never"
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []
        pipeline = SyncPipeline(deps)

        pipeline.run(SyncRequest(mount_point=tmp_path))

        deps.feedback.notify_started.assert_called_once_with(tmp_path)
        deps.feedback.notify_ejected.assert_not_called()
        deps.detector.unmount_sd_card.assert_not_called()

    def test_card_id_off_skips_platform_identity(self, tmp_path):
        """source.card_id: off 时不调用平台卡片标识"""
        deps = make_deps(tmp_path)
        deps.config._config["source"]["card_id"] = "off"
        pipeline = SyncPipeline(deps)

        card = pipeline._identify_card(tmp_path)

        assert card.card_id is None
        assert card.source == "disabled"


class TestLifecycleEvents:
    """started / ejected 生命周期事件触发矩阵"""

    def test_non_camera_card_triggers_no_lifecycle_events(self, tmp_path):
        """非相机卡不触发 started/ejected"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.detect_camera_sd_card.return_value = False

        result = SyncPipeline(deps).run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.NOT_CAMERA_CARD
        assert result.ejected is False
        assert sink.started == []
        assert sink.ejected == []

    def test_mount_not_found_triggers_no_lifecycle_events(self, tmp_path):
        """设备名找不到挂载点时不触发生命周期事件"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.find_mount_point.return_value = None

        result = SyncPipeline(deps).run(SyncRequest(device_name="sda1"))

        assert result.status is SyncStatus.MOUNT_NOT_FOUND
        assert result.ejected is False
        assert sink.started == []
        assert sink.ejected == []

    def test_dry_run_triggers_no_lifecycle_events(self, tmp_path):
        """dry-run 只产生结果事件，不触发 started/ejected 也不卸载"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []

        result = SyncPipeline(deps).run(SyncRequest(mount_point=tmp_path, dry_run=True))

        assert result.status is SyncStatus.NO_PHOTOS
        assert result.ejected is False
        assert sink.started == []
        assert sink.ejected == []
        deps.feedback.notify_started.assert_called_once_with(tmp_path)
        deps.feedback.notify_ejected.assert_not_called()
        deps.detector.unmount_sd_card.assert_not_called()

    def test_empty_card_emits_started_before_scan_and_marks_ejected(self, tmp_path):
        """空卡在扫描前触发 started，卸载成功后标记 ejected"""
        log: list[str] = []
        sink = RecordingLifecycleSink(log)
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.side_effect = lambda _mount: (
            log.append("scan") or []
        )
        deps.feedback.notify_started.side_effect = lambda _mount: log.append(
            "notify_started"
        )

        result = SyncPipeline(deps).run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.NO_PHOTOS
        assert result.ejected is True
        assert sink.started == [{"mount_point": tmp_path, "device": None}]
        assert sink.ejected == []
        assert log == ["started", "notify_started", "scan"]
        deps.feedback.notify_ejected.assert_called_once_with(tmp_path)

    def test_started_hook_receives_explicit_device_name(self, tmp_path):
        """请求显式提供设备名时 started 载荷携带该设备名"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.find_mount_point.return_value = tmp_path
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []

        result = SyncPipeline(deps).run(SyncRequest(device_name="sda1"))

        assert result.status is SyncStatus.NO_PHOTOS
        assert sink.started == [{"mount_point": tmp_path, "device": "sda1"}]
        assert result.ejected is True

    def test_normal_sync_marks_ejected(self, tmp_path):
        """正常同步路径同样触发 started 并在卸载成功后标记 ejected"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.config._config["transfer"]["strategy"] = "direct"
        deps.detector.detect_camera_sd_card.return_value = True
        photo = make_photo(tmp_path)
        deps.scanner.scan_directory.return_value = [photo]
        pipeline = SyncPipeline(deps)
        pipeline._prepare_ledger = MagicMock(return_value=None)
        pipeline._preflight_target = MagicMock(return_value=None)
        pipeline._identify_card = MagicMock(return_value=make_card())
        pipeline._build_plan = MagicMock(return_value=FastSkipPlan())
        pipeline._verify_samples = MagicMock(return_value=(FastSkipPlan(), False))
        pipeline._direct_upload = MagicMock(
            return_value=SyncResult(
                status=SyncStatus.SUCCESS,
                uploaded=1,
                mount_point=tmp_path,
            )
        )

        result = pipeline.run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.SUCCESS
        assert result.uploaded == 1
        assert result.ejected is True
        assert len(sink.started) == 1
        deps.feedback.notify_ejected.assert_called_once_with(tmp_path)

    def test_failure_after_unmount_success_marks_ejected(self, tmp_path):
        """传递阶段异常转为 ERROR 后仍可在卸载成功时标记 ejected"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.side_effect = RuntimeError("scan broke")

        result = SyncPipeline(deps).run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.ERROR
        assert result.ejected is True
        assert len(sink.started) == 1
        deps.feedback.notify_ejected.assert_called_once_with(tmp_path)

    def test_unmount_failure_does_not_mark_ejected(self, tmp_path):
        """卸载失败时不标记 ejected，也不发送卸载通知"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []
        deps.detector.unmount_sd_card.return_value = False

        result = SyncPipeline(deps).run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.NO_PHOTOS
        assert result.ejected is False
        assert len(sink.started) == 1
        deps.feedback.notify_ejected.assert_not_called()

    def test_eject_never_does_not_mark_ejected(self, tmp_path):
        """source.eject: never 不卸载、不标记 ejected"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.config._config["source"]["eject"] = "never"
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []

        result = SyncPipeline(deps).run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.NO_PHOTOS
        assert result.ejected is False
        assert len(sink.started) == 1
        deps.detector.unmount_sd_card.assert_not_called()
        deps.feedback.notify_ejected.assert_not_called()

    def test_started_hook_exception_is_isolated(self, tmp_path, caplog):
        """started 钩子异常只记录 warning，不影响同步结果与卸载"""
        sink = MagicMock()
        sink.emit_started.side_effect = RuntimeError("hook boom")
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []

        with caplog.at_level(logging.WARNING):
            result = SyncPipeline(deps).run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.NO_PHOTOS
        assert result.ejected is True
        deps.feedback.notify_started.assert_called_once_with(tmp_path)
        assert "Failed to emit started hook event: hook boom" in caplog.text
