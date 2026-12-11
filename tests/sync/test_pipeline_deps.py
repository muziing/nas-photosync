"""
同步流水线依赖注入测试

直接构造 :class:`SyncDeps`，不 patch 流水线模块中的类。
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from snapsync.app.config import Config
from snapsync.core.results import SyncStatus
from snapsync.sync.pipeline import SyncDeps, SyncPipeline, SyncRequest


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
        ssh_config=MagicMock(),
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

        with patch("snapsync.sync.pipeline.list_candidate_mounts", return_value=[]):
            result = pipeline.run(SyncRequest())

        assert result.status is SyncStatus.NOT_CAMERA_CARD
        deps.feedback.play_failure.assert_called_once()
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
