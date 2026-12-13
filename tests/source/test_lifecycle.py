"""
设备生命周期辅助测试
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import nas_photosync.source.lifecycle as lifecycle


class TestFindMountPointWithRetry:
    """挂载点重试查找测试"""

    def test_returns_immediately_when_found(self):
        """首次查找到挂载点时立即返回"""
        detector = MagicMock()
        detector.find_mount_point.return_value = Path("/media/card")

        result = lifecycle._find_mount_point_with_retry(
            detector,
            "sda1",
            timeout=10.0,
        )

        assert result == Path("/media/card")
        detector.find_mount_point.assert_called_once_with("sda1")

    def test_returns_none_without_timeout(self):
        """timeout=0 时只查询一次"""
        detector = MagicMock()
        detector.find_mount_point.return_value = None

        with patch.object(lifecycle.time, "sleep") as sleep:
            result = lifecycle._find_mount_point_with_retry(
                detector,
                "sda1",
                timeout=0.0,
            )

        assert result is None
        detector.find_mount_point.assert_called_once_with("sda1")
        sleep.assert_not_called()

    def test_retries_until_deadline(self):
        """等待超时后返回 None"""
        detector = MagicMock()
        detector.find_mount_point.return_value = None

        with (
            patch.object(lifecycle.time, "monotonic", side_effect=[0.0, 0.5, 1.0]),
            patch.object(lifecycle.time, "sleep") as sleep,
        ):
            result = lifecycle._find_mount_point_with_retry(
                detector,
                "sda1",
                timeout=1.0,
            )

        assert result is None
        assert detector.find_mount_point.call_count == 2
        sleep.assert_called_once_with(0.5)


class TestMaybeEjectCard:
    """卸载策略返回值测试"""

    def test_never_returns_false(self, tmp_path):
        """never 策略不执行卸载"""
        detector = MagicMock()

        assert lifecycle._maybe_eject_card("never", detector, tmp_path) is False
        detector.unmount_sd_card.assert_not_called()

    def test_success_returns_true(self, tmp_path):
        """卸载成功返回 True"""
        detector = MagicMock()
        detector.unmount_sd_card.return_value = True

        assert lifecycle._maybe_eject_card("auto", detector, tmp_path) is True

    def test_failure_returns_false(self, tmp_path):
        """卸载失败返回 False"""
        detector = MagicMock()
        detector.unmount_sd_card.return_value = False

        assert lifecycle._maybe_eject_card("auto", detector, tmp_path) is False
