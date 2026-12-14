"""
SD卡检测模块测试

识别核心位于 nas_photosync.source.cardcheck，本文件同时覆盖对外 API
SDCardDetector.detect_camera_sd_card 和挂载/卸载逻辑。
"""

import logging
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.source.cardcheck as cardcheck
import nas_photosync.source.detector as detector_module
from nas_photosync.source.cardcheck import ExifInfo, clear_cache
from nas_photosync.source.detector import SDCardDetector


@pytest.fixture(autouse=True)
def _clear_card_cache():
    """每个测试使用干净识别缓存"""
    clear_cache()
    yield
    clear_cache()


@pytest.fixture
def complete_exif(monkeypatch):
    """让伪照片具备完整 EXIF"""

    def fake_read(_path):
        return ExifInfo(
            make="NIKON CORPORATION",
            model="NIKON Z50_2",
            datetime_original=__import__("datetime").datetime(2026, 12, 5, 15, 58),
        )

    monkeypatch.setattr(cardcheck, "read_exif_info", fake_read)


@pytest.fixture
def detector():
    """创建检测器实例"""
    return SDCardDetector()


def _make_card(root: Path, relative: str = "DCIM/100NZ502") -> Path:
    """创建相机卡目录并返回 DCIM 子目录"""
    dcim = root / relative
    dcim.mkdir(parents=True, exist_ok=True)
    return dcim


class TestCameraCardRecognition:
    """DCF/JPG/RAW/EXIF 识别测试"""

    def test_valid_jpg_card_strict(self, detector, tmp_path, complete_exif):
        dcim = _make_card(tmp_path)
        (dcim / "DSC_0001.JPG").write_bytes(b"fake-jpeg")

        assert detector.detect_camera_sd_card(tmp_path, policy="strict") is True

    def test_balanced_accepts_media_without_exif(self, detector, tmp_path, monkeypatch):
        dcim = _make_card(tmp_path)
        (dcim / "IMG_0001.JPG").write_bytes(b"fake-jpeg")
        monkeypatch.setattr(cardcheck, "read_exif_info", lambda _path: None)

        assert detector.detect_camera_sd_card(tmp_path, policy="balanced") is True
        assert detector.detect_camera_sd_card(tmp_path, policy="strict") is False

    def test_detection_logging_can_be_quiet(
        self, detector, tmp_path, monkeypatch, caplog
    ):
        """轮询场景传 log=False 时命中记录降为 DEBUG，避免每秒刷屏"""
        dcim = _make_card(tmp_path)
        (dcim / "IMG_0001.JPG").write_bytes(b"fake-jpeg")
        monkeypatch.setattr(cardcheck, "read_exif_info", lambda _path: None)

        with caplog.at_level(logging.DEBUG):
            assert detector.detect_camera_sd_card(tmp_path, log=False) is True
            assert detector.detect_camera_sd_card(tmp_path, log=True) is True

        info_records = [
            record
            for record in caplog.records
            if record.levelno == logging.INFO
            and "Camera SD card detected" in record.getMessage()
        ]
        debug_records = [
            record
            for record in caplog.records
            if record.levelno == logging.DEBUG
            and "still present" in record.getMessage()
        ]
        assert len(info_records) == 1
        assert len(debug_records) == 1

    def test_empty_dcim_rejected_by_balanced(self, detector, tmp_path):
        (tmp_path / "DCIM").mkdir()

        assert detector.detect_camera_sd_card(tmp_path, policy="balanced") is False

    def test_empty_dcf_card_balanced_only(self, detector, tmp_path):
        _make_card(tmp_path)

        assert detector.detect_camera_sd_card(tmp_path, policy="balanced") is True
        assert detector.detect_camera_sd_card(tmp_path, policy="strict") is False

    def test_manual_accepts_dcim_only(self, detector, tmp_path):
        (tmp_path / "DCIM").mkdir()

        assert detector.detect_camera_sd_card(tmp_path, policy="manual") is True

    def test_no_dcim_rejected(self, detector, tmp_path):
        (tmp_path / "Photos").mkdir()
        (tmp_path / "Photos" / "IMG_0001.JPG").write_bytes(b"x")

        assert detector.detect_camera_sd_card(tmp_path, policy="balanced") is False

    def test_dcim_without_dcf_dir_rejected(self, detector, tmp_path):
        (tmp_path / "DCIM" / "Photos").mkdir(parents=True)
        (tmp_path / "DCIM" / "Photos" / "IMG_0001.JPG").write_bytes(b"x")

        assert detector.detect_camera_sd_card(tmp_path, policy="balanced") is False

    def test_non_media_file_rejected(self, detector, tmp_path):
        dcim = _make_card(tmp_path)
        (dcim / "notes.txt").write_text("not a photo", encoding="utf-8")

        assert detector.detect_camera_sd_card(tmp_path, policy="balanced") is False

    def test_case_insensitive_structure(self, detector, tmp_path, complete_exif):
        dcim = tmp_path / "dcim" / "100nz502"
        dcim.mkdir(parents=True)
        (dcim / "dsc_0001.jpg").write_bytes(b"x")

        assert detector.detect_camera_sd_card(tmp_path, policy="strict") is True

    def test_raw_fallback(self, detector, tmp_path, monkeypatch):
        dcim = _make_card(tmp_path)
        (dcim / "DSC_0001.NEF").write_bytes(b"II*\x00" + b"0" * 64)
        monkeypatch.setattr(cardcheck, "read_exif_info", lambda _path: None)

        assert detector.detect_camera_sd_card(tmp_path, policy="strict") is True

    def test_raw_fallback_requires_valid_header(self, detector, tmp_path, monkeypatch):
        dcim = _make_card(tmp_path)
        (dcim / "DSC_0001.NEF").write_bytes(b"not-a-raw")
        monkeypatch.setattr(cardcheck, "read_exif_info", lambda _path: None)

        assert detector.detect_camera_sd_card(tmp_path, policy="strict") is False

    def test_empty_dcf_with_auxiliary_file_accepted(self, detector, tmp_path):
        dcim = _make_card(tmp_path)
        (dcim / "NC_FLLST.DAT").write_bytes(b"camera-aux")

        assert detector.detect_camera_sd_card(tmp_path, policy="balanced") is True

    def test_strict_requires_datetime_original(self, detector, tmp_path, monkeypatch):
        dcim = _make_card(tmp_path)
        (dcim / "DSC_0001.JPG").write_bytes(b"x")
        monkeypatch.setattr(
            cardcheck,
            "read_exif_info",
            lambda _path: ExifInfo(make="NIKON", model="Z50", datetime_original=None),
        )

        assert detector.detect_camera_sd_card(tmp_path, policy="strict") is False

    def test_jpg_without_exif_does_not_fallback(self, detector, tmp_path, monkeypatch):
        dcim = _make_card(tmp_path)
        (dcim / "DSC_0001.JPG").write_bytes(b"x")
        monkeypatch.setattr(cardcheck, "read_exif_info", lambda _path: None)

        assert detector.detect_camera_sd_card(tmp_path, policy="strict") is False

    def test_default_policy_is_balanced(self, detector, tmp_path):
        _make_card(tmp_path)

        assert detector.detect_camera_sd_card(tmp_path) is True

    def test_nonexistent_mount(self, detector, tmp_path):
        assert detector.detect_camera_sd_card(tmp_path / "missing") is False

    def test_inspect_returns_verdict(self, detector, tmp_path, complete_exif):
        dcim = _make_card(tmp_path)
        (dcim / "DSC_0001.JPG").write_bytes(b"x")

        verdict = detector.inspect(tmp_path, policy="strict")
        assert verdict.is_camera is True
        assert verdict.dcf_dirs == ("100NZ502",)
        assert verdict.media_total == 1


class TestMountOperations:
    """挂载、卸载与挂载点查找测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        monkeypatch.setattr(detector_module, "IS_WINDOWS", False)

    def test_mount_success(self, detector, tmp_path):
        mount_point = tmp_path / "sd_card"
        mock_result = MagicMock(returncode=0)

        with patch("subprocess.run", return_value=mock_result) as mock_run:
            assert detector.mount_sd_card("/dev/sda1", mount_point) is True
            assert "mount" in mock_run.call_args[0][0]

    def test_mount_failure(self, detector, tmp_path):
        import subprocess

        with patch(
            "subprocess.run",
            side_effect=subprocess.CalledProcessError(
                1, "mount", stderr=b"mount failed"
            ),
        ):
            assert detector.mount_sd_card("/dev/sda1", tmp_path / "sd") is False

    def test_unmount_udisks_uses_block_device(self, detector, tmp_path):
        mock_result = MagicMock(returncode=0)
        with (
            patch.object(detector, "_find_mount_source", return_value="/dev/sda1"),
            patch("subprocess.run", return_value=mock_result) as mock_run,
        ):
            assert detector.unmount_sd_card(tmp_path) is True
            assert mock_run.call_args[0][0] == [
                "udisksctl",
                "unmount",
                "-b",
                "/dev/sda1",
            ]

    def test_unmount_falls_back_to_sudo(self, detector, tmp_path):
        def side_effect(command, **_kwargs):
            if command[0] == "udisksctl":
                raise FileNotFoundError("udisksctl")
            return MagicMock(returncode=0)

        with (
            patch.object(detector, "_find_mount_source", return_value="/dev/sda1"),
            patch("subprocess.run", side_effect=side_effect) as mock_run,
        ):
            assert detector.unmount_sd_card(tmp_path) is True
            assert mock_run.call_args_list[-1][0][0][0] == "sudo"

    def test_unmount_without_sudo(self, detector, tmp_path):
        with (
            patch.object(detector, "_find_mount_source", return_value="/dev/sda1"),
            patch("subprocess.run", side_effect=FileNotFoundError),
        ):
            assert detector.unmount_sd_card(tmp_path, allow_sudo=False) is False

    def test_unmount_without_block_device_skips_udisks(self, detector, tmp_path):
        with (
            patch.object(detector, "_find_mount_source", return_value=None),
            patch("subprocess.run") as mock_run,
        ):
            assert detector.unmount_sd_card(tmp_path, allow_sudo=False) is False
            mock_run.assert_not_called()

    def test_find_mount_point(self, detector):
        mock_result = MagicMock(stdout="/media/user/CARD\n", returncode=0)
        with patch("subprocess.run", return_value=mock_result):
            assert detector.find_mount_point("sda1") == Path("/media/user/CARD")

    def test_find_mount_point_missing(self, detector):
        mock_result = MagicMock(stdout="\n", returncode=0)
        with patch("subprocess.run", return_value=mock_result):
            assert detector.find_mount_point("sda1") is None


class TestWindowsBranches:
    """Windows 分支测试"""

    def test_unmount_unsupported(self, detector, tmp_path, monkeypatch):
        monkeypatch.setattr(detector_module, "IS_WINDOWS", True)
        with patch("subprocess.run") as mock_run:
            assert detector.unmount_sd_card(tmp_path) is False
            mock_run.assert_not_called()

    def test_mount_unsupported(self, detector, tmp_path, monkeypatch):
        monkeypatch.setattr(detector_module, "IS_WINDOWS", True)
        with patch("subprocess.run") as mock_run:
            assert detector.mount_sd_card("E:", tmp_path) is False
            mock_run.assert_not_called()
