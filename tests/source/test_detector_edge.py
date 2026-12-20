"""
检测器边缘情况测试
"""

from __future__ import annotations

import json
import logging
import subprocess
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.source.detector as detector_module
from nas_photosync.source.detector import SDCardDetector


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


class TestDetectorCommandBranches:
    """挂载/卸载/查找命令的异常分支"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        monkeypatch.setattr(detector_module, "IS_WINDOWS", False)

    def test_mount_missing_command_returns_false(self, tmp_path):
        """sudo 不存在时返回 False"""
        with patch("subprocess.run", side_effect=FileNotFoundError("sudo")):
            assert SDCardDetector().mount_sd_card("/dev/sda1", tmp_path / "sd") is False

    def test_find_mount_source_success(self):
        """findmnt --mountpoint 返回匹配 TARGET 且 lsblk 为候选设备时成功"""
        calls: list[list[str]] = []

        def fake_run(command, **_kwargs):
            """按命令返回 findmnt 与 lsblk 输出"""
            calls.append(list(command))
            if command[0] == "findmnt":
                return MagicMock(stdout="/dev/sda1 /media/card\n", returncode=0)
            if command[0] == "lsblk":
                return MagicMock(
                    stdout=json.dumps(
                        {
                            "blockdevices": [
                                {"tran": "usb", "rm": False, "hotplug": False}
                            ]
                        }
                    ),
                    returncode=0,
                )
            raise AssertionError(f"unexpected command: {command}")

        with patch("subprocess.run", side_effect=fake_run):
            assert (
                SDCardDetector()._find_mount_source(detector_module.Path("/media/card"))
                == "/dev/sda1"
            )
        assert calls[0] == [
            "findmnt",
            "--noheadings",
            "--output",
            "SOURCE,TARGET",
            "--mountpoint",
            "/media/card",
        ]
        assert calls[1][:5] == [
            "lsblk",
            "--json",
            "--nodeps",
            "--output",
            "TRAN,RM,HOTPLUG",
        ]

    def test_find_mount_source_rejects_non_device(self):
        """返回非 /dev 路径时视为无法确定"""
        result = MagicMock(stdout="overlay /media/card\n", returncode=0)
        with patch("subprocess.run", return_value=result):
            assert (
                SDCardDetector()._find_mount_source(detector_module.Path("/media/card"))
                is None
            )

    def test_find_mount_source_empty_output(self):
        """findmnt 输出为空时返回 None"""
        result = MagicMock(stdout="\n", returncode=0)
        with patch("subprocess.run", return_value=result):
            assert (
                SDCardDetector()._find_mount_source(detector_module.Path("/media/card"))
                is None
            )

    def test_find_mount_source_command_error(self):
        """findmnt 失败时返回 None"""
        with patch(
            "subprocess.run",
            side_effect=subprocess.CalledProcessError(1, "findmnt"),
        ):
            assert (
                SDCardDetector()._find_mount_source(detector_module.Path("/media/card"))
                is None
            )

    def test_unmount_udisks_failure_falls_back_to_sudo(self, tmp_path):
        """udisksctl 失败后回退 sudo 并成功"""

        def run(command, **_kwargs):
            if command[0] == "udisksctl":
                raise subprocess.CalledProcessError(1, "udisksctl", stderr=b"busy")
            return MagicMock(returncode=0)

        detector = SDCardDetector()
        with (
            patch.object(detector, "_find_mount_source", return_value="/dev/sda1"),
            patch("subprocess.run", side_effect=run),
        ):
            assert detector.unmount_sd_card(tmp_path) is True

    def test_unmount_sudo_failure_returns_false(self, tmp_path):
        """udisksctl 失败且 sudo umount 非零退出时返回 False"""
        detector = SDCardDetector()

        def fake_run(command, **_kwargs):
            """udisksctl 不可用，sudo umount 失败"""
            if command[0] == "udisksctl":
                raise FileNotFoundError("udisksctl")
            raise subprocess.CalledProcessError(1, "umount", stderr=b"target busy")

        with (
            patch.object(detector, "_find_mount_source", return_value="/dev/sda1"),
            patch("subprocess.run", side_effect=fake_run),
        ):
            assert detector.unmount_sd_card(tmp_path) is False

    def test_unmount_sudo_missing_returns_false(self, tmp_path):
        """udisksctl 与 sudo 都不存在时返回 False"""
        detector = SDCardDetector()

        def fake_run(command, **_kwargs):
            """两次命令调用都报告命令缺失"""
            if command[0] == "udisksctl":
                raise FileNotFoundError("udisksctl")
            raise FileNotFoundError("sudo")

        with (
            patch.object(detector, "_find_mount_source", return_value="/dev/sda1"),
            patch("subprocess.run", side_effect=fake_run),
        ):
            assert detector.unmount_sd_card(tmp_path) is False

    def test_find_mount_point_command_failure(self, caplog):
        """findmnt 失败时返回 None，只记录 debug 避免重试刷屏"""
        with patch(
            "subprocess.run",
            side_effect=subprocess.CalledProcessError(1, "findmnt"),
        ):
            with caplog.at_level(logging.DEBUG):
                assert SDCardDetector().find_mount_point("sda1") is None

        assert all(record.levelno < logging.WARNING for record in caplog.records)

    def test_find_mount_point_empty_stdout_is_debug(self, caplog):
        """设备未挂载时只记录 debug"""
        result = MagicMock(stdout="\n", returncode=0)
        with patch("subprocess.run", return_value=result):
            with caplog.at_level(logging.DEBUG):
                assert SDCardDetector().find_mount_point("sda1") is None

        assert all(record.levelno < logging.WARNING for record in caplog.records)

    def test_find_mount_point_missing_command_logs_once(self, caplog):
        """findmnt 不存在时只报一次错误"""
        detector = SDCardDetector()
        with patch("subprocess.run", side_effect=FileNotFoundError("findmnt")):
            with caplog.at_level(logging.DEBUG):
                assert detector.find_mount_point("sda1") is None
                assert detector.find_mount_point("sda1") is None

        errors = [
            record for record in caplog.records if record.levelno >= logging.ERROR
        ]
        assert len(errors) == 1
        assert "command unavailable" in errors[0].message

    def test_find_mount_point_windows_unsupported(self, monkeypatch):
        """Windows 不支持 findmnt"""
        monkeypatch.setattr(detector_module, "IS_WINDOWS", True)
        with patch("subprocess.run") as run:
            assert SDCardDetector().find_mount_point("E:") is None
        run.assert_not_called()
