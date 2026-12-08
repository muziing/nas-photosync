"""
检测器边缘情况测试
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

import snapsync.device.detector as detector_module
from snapsync.device.detector import SDCardDetector


class TestDetectorEdgeCases:
    """检测器边缘情况测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """在任意平台上显式测试 POSIX mount 分支"""
        monkeypatch.setattr(detector_module, "IS_WINDOWS", False)

    def test_mount_with_existing_mount_point(self, tmp_path):
        """测试挂载到已存在的目录"""
        detector = SDCardDetector()
        mount_point = tmp_path / "existing"
        mount_point.mkdir()

        mock_result = MagicMock()
        mock_result.returncode = 0

        with patch("subprocess.run", return_value=mock_result):
            result = detector.mount_sd_card("/dev/sda1", mount_point)
            assert result is True

    def test_detect_with_empty_dcim_directory(self, tmp_path):
        """测试DCIM目录为空"""
        detector = SDCardDetector()

        # 创建空的DCIM目录
        dcim_dir = tmp_path / "DCIM"
        dcim_dir.mkdir()

        result = detector.detect_camera_sd_card(tmp_path)
        assert result is False
