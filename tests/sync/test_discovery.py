"""
挂载点解析与卡片识别测试

覆盖候选卷选择、udev 静默、容量异常与全量哈希提醒。
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from nas_photosync.core.results import SyncStatus
from nas_photosync.storage.manifest import CardRecord
from nas_photosync.sync.pipeline import SyncRequest
from tests.sync.factories import make_card, make_pipeline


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
            "nas_photosync.sync.discovery.identify_card",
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
            "nas_photosync.sync.discovery.identify_card",
            return_value=make_card(),
        ):
            with caplog.at_level(logging.WARNING):
                card = pipeline._identify_card(tmp_path)

        assert card.card_id == "linux-uuid:test-card"
        assert "It has been more than" in caplog.text

    def test_without_manifest_returns_card(self, tmp_path):
        """清单不可用时直接返回原始卡片标识"""
        pipeline = make_pipeline()
        pipeline._manifest = None

        with patch(
            "nas_photosync.sync.discovery.identify_card",
            return_value=make_card(),
        ):
            assert pipeline._identify_card(tmp_path).card_id == "linux-uuid:test-card"


class TestResolveMount:
    """候选卷解析分支测试"""

    def test_multiple_candidates_picks_first_camera(self, tmp_path):
        """多个候选卷时选择第一张相机卡"""
        pipeline = make_pipeline()
        first = tmp_path / "first"
        second = tmp_path / "second"
        pipeline.deps.detector.detect_camera_sd_card.side_effect = [False, True]

        with patch(
            "nas_photosync.sync.discovery.list_candidate_mounts",
            return_value=[first, second],
        ):
            mount, result = pipeline._resolve_mount()

        assert mount == second
        assert result is None
        assert pipeline.deps.detector.detect_camera_sd_card.call_count == 2

    def test_multiple_camera_cards_warn_and_pick_first(self, tmp_path, caplog):
        """同时存在多张相机卡时告警，仍处理路径排序第一张"""
        import logging

        pipeline = make_pipeline()
        first = tmp_path / "first"
        second = tmp_path / "second"
        pipeline.deps.detector.detect_camera_sd_card.return_value = True

        with (
            patch(
                "nas_photosync.sync.discovery.list_candidate_mounts",
                return_value=[first, second],
            ),
            caplog.at_level(logging.WARNING),
        ):
            mount, result = pipeline._resolve_mount()

        assert mount == first
        assert result is None
        assert "Multiple camera cards detected" in caplog.text
        assert pipeline.deps.detector.detect_camera_sd_card.call_count == 2

    def test_no_candidates_in_udev_mode_is_silent(self):
        """udev 模式下没有候选卷时不响铃"""
        pipeline = make_pipeline()
        pipeline._request = SyncRequest(udev_mode=True)

        with patch(
            "nas_photosync.sync.discovery.list_candidate_mounts", return_value=[]
        ):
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
            "nas_photosync.sync.discovery.list_candidate_mounts",
            return_value=[tmp_path / "usb"],
        ):
            mount, result = pipeline._resolve_mount()

        assert mount is None
        assert result is not None
        assert result.benign is True
        pipeline.deps.feedback.play_failure.assert_not_called()


def test_configured_mount_point_is_used(tmp_path):
    """配置中的显式挂载点优先于自动发现"""
    pipeline = make_pipeline()
    configured = tmp_path / "configured"
    pipeline.deps.config.source_mount_point = str(configured)
    pipeline.deps.config.source_scan_roots = []
    pipeline.deps.config.source_discovery = "auto"
    pipeline.deps.detector.detect_camera_sd_card.return_value = True

    mount, result = pipeline._resolve_mount()

    assert result is None
    assert mount == configured
