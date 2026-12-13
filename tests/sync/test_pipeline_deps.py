"""
同步流水线依赖注入测试

直接构造 :class:`SyncDeps`，不 patch 流水线模块中的类。
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from nas_photosync.app.config import Config
from nas_photosync.core.results import SyncStatus
from nas_photosync.sync.pipeline import SyncDeps, SyncPipeline, SyncRequest


def make_deps(tmp_path) -> SyncDeps:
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
    )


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
