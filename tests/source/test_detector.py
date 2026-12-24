"""SD卡检测模块测试

识别核心位于 nas_photosync.source.cardcheck，本文件同时覆盖对外 API
SDCardDetector.detect_camera_sd_card 和挂载/卸载逻辑。"""

from __future__ import annotations

import json
import logging
import subprocess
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

    def test_find_mount_point(self, detector, tmp_path):
        mount_point = tmp_path / "CARD"
        mock_result = MagicMock(stdout=f"{mount_point}\n", returncode=0)
        with patch("subprocess.run", return_value=mock_result):
            assert detector.find_mount_point("sda1") == mount_point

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


class TestContainerMediaRecognition:
    """HEIF/视频文件头证据与 include_videos 行为"""

    def test_heif_only_card_strict_by_header(
        self,
        detector,
        tmp_path,
        make_heif,
    ):
        """HEIF-only 卡可凭有效 ftyp 通过 strict"""
        dcim = _make_card(tmp_path)
        make_heif(dcim / "IMG_0001.HEIC")
        verdict = detector.inspect(tmp_path, policy="strict")
        assert verdict.is_camera is True
        assert verdict.reason == "dcf_heif_header"
        assert verdict.heif_count == 1
        assert verdict.media_total == 1

    def test_invalid_heif_header_rejected_by_strict(
        self,
        detector,
        tmp_path,
    ):
        """扩展名是 HEIF 但文件头无效时不作为 strict 证据"""
        dcim = _make_card(tmp_path)
        (dcim / "IMG_0001.HEIC").write_bytes(b"not-heif")
        assert detector.detect_camera_sd_card(tmp_path, policy="strict") is False

    def test_video_only_card_strict_by_header(
        self,
        detector,
        tmp_path,
        make_mp4,
    ):
        """DCIM 内纯视频卡可凭视频文件头通过 strict"""
        from datetime import UTC, datetime

        dcim = _make_card(tmp_path)
        make_mp4(
            dcim / "C0001.MP4",
            datetime(2026, 12, 1, tzinfo=UTC),
        )
        verdict = detector.inspect(tmp_path, policy="strict")
        assert verdict.is_camera is True
        assert verdict.reason == "dcf_video_header"
        assert verdict.video_count == 1

    def test_include_videos_false_treats_video_card_as_empty(
        self,
        detector,
        tmp_path,
        make_mp4,
    ):
        """关闭视频后纯视频 DCF 按空相机卡处理，strict 仍拒绝"""
        from datetime import UTC, datetime

        dcim = _make_card(tmp_path)
        make_mp4(
            dcim / "C0001.MP4",
            datetime(2026, 12, 1, tzinfo=UTC),
        )
        verdict = detector.inspect(
            tmp_path,
            policy="balanced",
            include_videos=False,
        )
        assert verdict.is_camera is True
        assert verdict.reason == "videos_disabled"
        assert verdict.media_total == 0
        assert verdict.video_count == 1
        assert (
            detector.detect_camera_sd_card(
                tmp_path,
                policy="strict",
                include_videos=False,
            )
            is False
        )

    def test_mixed_jpg_without_exif_and_heif_header(
        self,
        detector,
        tmp_path,
        monkeypatch,
        make_heif,
    ):
        """JPG 无 EXIF 时，同目录有效 HEIF 仍可提供 strict 证据"""
        dcim = _make_card(tmp_path)
        (dcim / "DSC_0001.JPG").write_bytes(b"jpg")
        make_heif(dcim / "IMG_0002.HEIC")
        monkeypatch.setattr(cardcheck, "read_exif_info", lambda _path: None)
        assert detector.detect_camera_sd_card(tmp_path, policy="strict") is True

    def test_sidecar_count_is_reported(self, detector, tmp_path):
        """侧车文件不影响识别，但用于诊断统计"""
        dcim = _make_card(tmp_path)
        (dcim / "DSC_0001.JPG").write_bytes(b"jpg")
        (dcim / "DSC_0001.LRV").write_bytes(b"proxy")
        verdict = detector.inspect(tmp_path, policy="balanced")
        assert verdict.is_camera is True
        assert verdict.sidecar_count == 1


class TestMountArgumentHardening:
    """挂载/卸载参数与挂载点校验"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        monkeypatch.setattr(detector_module, "IS_WINDOWS", False)

    def test_mount_uses_double_dash_and_quoted_operand(self, detector, tmp_path):
        """含 & 与引号的挂载点作为单个 argv 操作数传给 mount --"""
        mount_point = tmp_path / "cam & 'card"
        with patch("subprocess.run", return_value=MagicMock(returncode=0)) as run:
            assert detector.mount_sd_card("/dev/sda1", mount_point) is True
        assert run.call_args.args[0] == [
            "sudo",
            "mount",
            "--",
            "/dev/sda1",
            str(mount_point),
        ]

    @pytest.mark.parametrize(
        ("device", "mount_point"),
        [
            ("-dev", Path("/tmp/sd")),
            ("/dev/sda1;rm", Path("/tmp/sd")),
            ("/dev/sda\n1", Path("/tmp/sd")),
            ("/dev/sda\x00", Path("/tmp/sd")),
            ("/dev/sda1", Path("relative/sd")),
            ("/dev/sda1", Path("-sd")),
            ("/dev/sda1", Path("/tmp/bad\nmount")),
        ],
    )
    def test_mount_rejects_unsafe_device_or_mount_point(
        self, detector, tmp_path, device, mount_point
    ):
        """- 开头、非绝对、控制字符或非法设备路径在调用前拒绝"""
        _ = tmp_path
        with patch("subprocess.run") as run:
            assert detector.mount_sd_card(device, mount_point) is False
        run.assert_not_called()

    def test_unmount_uses_double_dash_for_sudo_fallback(self, detector, tmp_path):
        """sudo umount 使用 -- 与含特殊字符的单个挂载点参数"""
        mount_point = tmp_path / "cam & 'card"
        calls: list[list[str]] = []

        def fake_run(command, **_kwargs):
            calls.append(list(command))
            if command[0] == "udisksctl":
                raise FileNotFoundError("udisksctl")
            return MagicMock(returncode=0)

        with (
            patch.object(detector, "_find_mount_source", return_value="/dev/sda1"),
            patch("subprocess.run", side_effect=fake_run),
        ):
            assert detector.unmount_sd_card(mount_point) is True
        assert calls[-1] == ["sudo", "umount", "--", str(mount_point)]

    @pytest.mark.parametrize(
        "mount_point",
        [
            Path("relative/sd"),
            Path("-sd"),
            Path("/tmp/bad\nmount"),
            Path("/tmp/a\x00b"),
        ],
    )
    def test_unmount_rejects_unsafe_mount_point(self, detector, tmp_path, mount_point):
        """非法挂载点在 udisksctl/sudo 之前拒绝"""
        _ = tmp_path
        with patch("subprocess.run") as run:
            assert detector.unmount_sd_card(mount_point) is False
        run.assert_not_called()

    def test_unmount_requires_block_device_even_with_sudo(self, detector, tmp_path):
        """无法从 findmnt 确认 /dev 块设备时不回退 sudo umount"""
        with (
            patch.object(detector, "_find_mount_source", return_value=None),
            patch("subprocess.run") as run,
        ):
            assert detector.unmount_sd_card(tmp_path, allow_sudo=True) is False
        run.assert_not_called()

    def test_find_mount_point_uses_double_dash(self, detector, tmp_path):
        """findmnt 查询设备挂载点前加 --"""
        mount_point = tmp_path / "CARD"
        result = MagicMock(stdout=f"{mount_point}\n", returncode=0)
        with patch("subprocess.run", return_value=result) as run:
            assert detector.find_mount_point("sda1") == mount_point
        assert run.call_args.args[0] == [
            "findmnt",
            "-n",
            "-o",
            "TARGET",
            "--",
            "/dev/sda1",
        ]

    @pytest.mark.parametrize("device_name", ["", "-sda", "sda/1", "sda\n1"])
    def test_find_mount_point_rejects_invalid_device_name(self, detector, device_name):
        """非法设备名不调用 findmnt"""
        with patch("subprocess.run") as run:
            assert detector.find_mount_point(device_name) is None
        run.assert_not_called()

    def test_find_mount_point_rejects_unsafe_output(self, detector):
        """findmnt 返回相对/控制字符路径时拒绝"""
        for stdout in ("relative/CARD\n", "/media/bad\nname\n", "-CARD\n"):
            result = MagicMock(stdout=stdout, returncode=0)
            with patch("subprocess.run", return_value=result):
                assert detector.find_mount_point("sda1") is None

    def test_find_mount_source_rejects_unsafe_device_output(self, detector):
        """findmnt SOURCE 输出含控制字符或非法字符时返回 None"""
        for stdout in ("/dev/sda1\n/dev/sdb1\n", "relative/dev\n", "/dev/sda 1\n"):
            result = MagicMock(stdout=stdout, returncode=0)
            with patch("subprocess.run", return_value=result):
                assert detector._find_mount_source(Path("/media/card")) is None

    def test_find_mount_source_rejects_unsafe_mount_point(self, detector):
        """_find_mount_source 也校验挂载点路径"""
        with patch("subprocess.run") as run:
            assert detector._find_mount_source(Path("relative")) is None
        run.assert_not_called()


class TestUnmountCandidateValidation:
    """卸载前精确挂载点与候选设备校验"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        monkeypatch.setattr(detector_module, "IS_WINDOWS", False)

    @staticmethod
    def _fake_findmnt_lsblk(
        mount_point: str,
        *,
        target: str | None = None,
        row: dict | None = None,
        calls: list[list[str]] | None = None,
    ):
        """构造按命令返回 findmnt/lsblk 输出的 side_effect"""

        def fake_run(command, **_kwargs):
            """记录命令并返回模拟输出"""
            if calls is not None:
                calls.append(list(command))
            if command[0] == "findmnt":
                assert command[:4] == [
                    "findmnt",
                    "--noheadings",
                    "--output",
                    "SOURCE,TARGET",
                ]
                assert command[4] == "--mountpoint"
                assert command[5] == mount_point
                return MagicMock(
                    stdout=f"/dev/sda1 {target or mount_point}\n", returncode=0
                )
            if command[0] == "lsblk":
                payload = {
                    "blockdevices": [
                        row or {"tran": "usb", "rm": True, "hotplug": True}
                    ]
                }
                return MagicMock(stdout=json.dumps(payload), returncode=0)
            raise AssertionError(f"unexpected command: {command}")

        return fake_run

    def test_unmount_rejects_subdirectory_not_mountpoint(self, detector, tmp_path):
        """子目录不是挂载点时 findmnt --mountpoint 失败且不调用卸载命令"""
        subdir = tmp_path / "home" / "user" / "subdir"
        subdir.mkdir(parents=True)
        calls: list[list[str]] = []

        def fake_run(command, **_kwargs):
            """模拟子目录查询返回非零"""
            calls.append(list(command))
            if command[0] == "findmnt":
                raise subprocess.CalledProcessError(1, command)
            raise AssertionError(f"must not run unmount command: {command}")

        with patch("subprocess.run", side_effect=fake_run):
            assert detector.unmount_sd_card(subdir, allow_sudo=True) is False
        assert calls == [
            [
                "findmnt",
                "--noheadings",
                "--output",
                "SOURCE,TARGET",
                "--mountpoint",
                str(subdir),
            ]
        ]

    def test_unmount_rejects_target_mismatch(self, detector, tmp_path):
        """findmnt 返回 TARGET 与真实挂载点不一致时拒绝"""
        mount_point = tmp_path / "card"
        mount_point.mkdir()
        calls: list[list[str]] = []
        fake = self._fake_findmnt_lsblk(str(mount_point), target="/home", calls=calls)
        with patch("subprocess.run", side_effect=fake):
            assert detector.unmount_sd_card(mount_point, allow_sudo=True) is False
        assert [call[0] for call in calls] == ["findmnt"]

    @pytest.mark.parametrize(
        "row",
        [
            {"tran": "sata", "rm": False, "hotplug": False},
            {"tran": "", "rm": False, "hotplug": False},
            {"tran": "nvme", "rm": "0", "hotplug": "0"},
        ],
    )
    def test_unmount_rejects_non_candidate_device(self, detector, tmp_path, row):
        """非可移动/热插拔/USB/mmc 系统盘设备拒绝卸载"""
        mount_point = tmp_path / "card"
        mount_point.mkdir()
        calls: list[list[str]] = []
        fake = self._fake_findmnt_lsblk(str(mount_point), row=row, calls=calls)
        with patch("subprocess.run", side_effect=fake):
            assert detector.unmount_sd_card(mount_point, allow_sudo=True) is False
        assert [call[0] for call in calls] == ["findmnt", "lsblk"]

    @pytest.mark.parametrize(
        "row",
        [
            {"tran": "usb", "rm": False, "hotplug": False},
            {"tran": "mmc", "rm": False, "hotplug": False},
            {"tran": "", "rm": "1", "hotplug": False},
            {"tran": "", "rm": False, "hotplug": True},
            {"tran": "", "rm": 1, "hotplug": 0},
        ],
    )
    def test_find_mount_source_accepts_candidate_device(self, detector, tmp_path, row):
        """USB/mmc/可移动/热插拔候选设备允许卸载"""
        mount_point = tmp_path / "card"
        mount_point.mkdir()
        fake = self._fake_findmnt_lsblk(str(mount_point), row=row)
        with patch("subprocess.run", side_effect=fake):
            assert detector._find_mount_source(mount_point) == "/dev/sda1"

    @pytest.mark.parametrize(
        "stdout",
        [
            "",
            "not-json",
            "[]",
            json.dumps({"blockdevices": []}),
            json.dumps({"blockdevices": ["bad"]}),
        ],
    )
    def test_find_mount_source_rejects_bad_lsblk_output(
        self, detector, tmp_path, stdout
    ):
        """lsblk 输出异常、缺失行或结构错误时按非候选设备拒绝"""
        mount_point = tmp_path / "card"
        mount_point.mkdir()

        def fake_run(command, **_kwargs):
            """findmnt 成功，lsblk 返回指定异常输出"""
            if command[0] == "findmnt":
                return MagicMock(stdout=f"/dev/sda1 {mount_point}\n", returncode=0)
            if command[0] == "lsblk":
                return MagicMock(stdout=stdout, returncode=0)
            raise AssertionError(f"unexpected command: {command}")

        with patch("subprocess.run", side_effect=fake_run):
            assert detector._find_mount_source(mount_point) is None

    def test_find_mount_source_rejects_lsblk_command_failure(self, detector, tmp_path):
        """lsblk 失败或缺失时安全拒绝"""
        mount_point = tmp_path / "card"
        mount_point.mkdir()
        for error in (
            subprocess.CalledProcessError(1, "lsblk"),
            FileNotFoundError("lsblk"),
        ):

            def fake_run(command, _error=error, **_kwargs):
                """findmnt 成功，lsblk 抛错"""
                if command[0] == "findmnt":
                    return MagicMock(stdout=f"/dev/sda1 {mount_point}\n", returncode=0)
                raise _error

            with patch("subprocess.run", side_effect=fake_run):
                assert detector._find_mount_source(mount_point) is None

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("1", True),
            (" true ", True),
            ("0", False),
            (True, True),
            (1, True),
            (False, False),
            (None, False),
        ],
    )
    def test_as_bool(self, value, expected):
        """lsblk 布尔字段兼容字符串、整数与布尔值"""
        assert detector_module._as_bool(value) is expected

    def test_find_mount_source_requires_single_source_target_line(
        self, detector, tmp_path
    ):
        """findmnt 多行、缺少 TARGET、非法 TARGET 输出全部拒绝"""
        mount_point = tmp_path / "card"
        mount_point.mkdir()
        outputs = [
            f"/dev/sda1 {mount_point}\n/dev/sdb1 /mnt\n",
            "/dev/sda1\n",
            "\n",
            "/dev/sda1 relative\n",
            f"/dev/sda1 -{mount_point.name}\n",
            f"/dev/sda1 {mount_point}\x00\n",
        ]
        for stdout in outputs:
            result = MagicMock(stdout=stdout, returncode=0)
            with patch("subprocess.run", return_value=result):
                assert detector._find_mount_source(mount_point) is None

    def test_find_mount_source_requires_realpath_target_match(
        self, detector, tmp_path, monkeypatch
    ):
        """TARGET 经 realpath 后必须等于挂载点真实路径"""
        mount_point = tmp_path / "card"
        mount_point.mkdir()
        real_mount = tmp_path / "real-card"
        real_mount.mkdir()
        result = MagicMock(stdout="/dev/sda1 /home\n", returncode=0)
        calls: list[list[str]] = []

        def fake_run(command, **_kwargs):
            """findmnt 返回符号链接挂载点但 realpath 不一致"""
            calls.append(list(command))
            if command[0] == "findmnt":
                return result
            return MagicMock(
                stdout=json.dumps(
                    {"blockdevices": [{"tran": "usb", "rm": False, "hotplug": False}]}
                ),
                returncode=0,
            )

        monkeypatch.setattr(
            detector_module.os.path,
            "realpath",
            lambda path: str(real_mount) if path == str(mount_point) else str(path),
        )
        with patch("subprocess.run", side_effect=fake_run):
            assert detector._find_mount_source(mount_point) is None
        assert [call[0] for call in calls] == ["findmnt"]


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

    def test_find_mount_source_success(self, tmp_path):
        """findmnt --mountpoint 返回匹配 TARGET 且 lsblk 为候选设备时成功"""
        mount_point = tmp_path / "card"
        calls: list[list[str]] = []

        def fake_run(command, **_kwargs):
            """按命令返回 findmnt 与 lsblk 输出"""
            calls.append(list(command))
            if command[0] == "findmnt":
                return MagicMock(stdout=f"/dev/sda1 {mount_point}\n", returncode=0)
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
            assert SDCardDetector()._find_mount_source(mount_point) == "/dev/sda1"
        assert calls[0] == [
            "findmnt",
            "--noheadings",
            "--output",
            "SOURCE,TARGET",
            "--mountpoint",
            str(mount_point),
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
