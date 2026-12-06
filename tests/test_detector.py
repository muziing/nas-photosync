"""
SD卡检测模块测试
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import snapsync.detector as detector_module
from snapsync.detector import SDCardDetector


class TestSDCardDetector:
    """SD卡检测器测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """在任意平台上显式测试 POSIX mount/umount/findmnt 分支"""
        monkeypatch.setattr(detector_module, "IS_WINDOWS", False)

    @pytest.fixture
    def detector(self):
        """创建检测器实例"""
        return SDCardDetector(min_size_gb=30, max_size_gb=256)

    @pytest.fixture
    def camera_sd_structure(self, tmp_path):
        """创建相机SD卡目录结构"""
        # 创建DCIM目录
        dcim_dir = tmp_path / "DCIM" / "100NZ502"
        dcim_dir.mkdir(parents=True)

        # 创建示例照片
        for i in range(5):
            photo_path = dcim_dir / f"DSC_{i:04d}.JPG"
            photo_path.write_bytes(b"fake_photo_data")

        return tmp_path

    def test_detect_camera_sd_card_valid(self, detector, camera_sd_structure):
        """测试检测有效的相机SD卡"""
        with patch.object(detector, "_check_capacity", return_value=(True, 60.0)):
            result = detector.detect_camera_sd_card(camera_sd_structure)
            assert result is True

    def test_detect_camera_sd_card_no_dcim(self, detector, tmp_path):
        """测试检测没有DCIM目录的情况"""
        with patch.object(detector, "_check_capacity", return_value=(True, 60.0)):
            result = detector.detect_camera_sd_card(tmp_path)
            assert result is False

    def test_detect_camera_sd_card_no_photos(self, detector, tmp_path):
        """测试检测没有照片的情况"""
        # 创建DCIM但没有照片
        dcim_dir = tmp_path / "DCIM" / "100NZ502"
        dcim_dir.mkdir(parents=True)

        with patch.object(detector, "_check_capacity", return_value=(True, 60.0)):
            result = detector.detect_camera_sd_card(tmp_path)
            assert result is False

    def test_detect_camera_sd_card_wrong_capacity(self, detector, camera_sd_structure):
        """测试检测容量不符合要求的情况"""
        with patch.object(detector, "_check_capacity", return_value=(False, 10.0)):
            result = detector.detect_camera_sd_card(camera_sd_structure)
            assert result is False

    def test_detect_camera_sd_card_nonexistent(self, detector, tmp_path):
        """测试检测不存在的挂载点"""
        nonexistent = tmp_path / "nonexistent"
        result = detector.detect_camera_sd_card(nonexistent)
        assert result is False

    def test_check_capacity_valid(self, detector, tmp_path):
        """测试容量检查 - 有效情况（使用 shutil.disk_usage）"""
        usage = MagicMock()
        usage.total = 60 * 1024**3

        with (
            patch("shutil.disk_usage", return_value=usage),
            patch("subprocess.run") as mock_run,
        ):
            is_valid, size = detector._check_capacity(tmp_path)
            assert is_valid is True
            assert size == pytest.approx(60.0)
            # 容量检测不应再依赖 df 命令
            mock_run.assert_not_called()

    def test_check_capacity_too_small(self, detector, tmp_path):
        """测试容量检查 - 太小"""
        usage = MagicMock()
        usage.total = 16 * 1024**3

        with patch("shutil.disk_usage", return_value=usage):
            is_valid, size = detector._check_capacity(tmp_path)
            assert is_valid is False
            assert size == pytest.approx(16.0)

    def test_check_capacity_too_large(self, detector, tmp_path):
        """测试容量检查 - 太大"""
        usage = MagicMock()
        usage.total = 512 * 1024**3

        with patch("shutil.disk_usage", return_value=usage):
            is_valid, size = detector._check_capacity(tmp_path)
            assert is_valid is False
            assert size == pytest.approx(512.0)

    def test_check_capacity_handles_error(self, detector, tmp_path):
        """容量读取异常时返回 (False, 0.0)"""
        with patch("shutil.disk_usage", side_effect=OSError("denied")):
            assert detector._check_capacity(tmp_path) == (False, 0.0)

    def test_mount_sd_card_success(self, detector, tmp_path):
        """测试成功挂载SD卡"""
        mount_point = tmp_path / "sd_card"

        mock_result = MagicMock()
        mock_result.returncode = 0

        with patch("subprocess.run", return_value=mock_result) as mock_run:
            result = detector.mount_sd_card("/dev/sda1", mount_point)
            assert result is True
            assert mount_point.exists()

            # 验证调用了mount命令
            mock_run.assert_called()
            call_args = mock_run.call_args[0][0]
            assert "mount" in call_args
            assert "/dev/sda1" in call_args

    def test_mount_sd_card_failure(self, detector, tmp_path):
        """测试挂载SD卡失败"""
        mount_point = tmp_path / "sd_card"

        import subprocess

        with patch(
            "subprocess.run",
            side_effect=subprocess.CalledProcessError(
                1, "mount", stderr=b"mount failed"
            ),
        ):
            result = detector.mount_sd_card("/dev/sda1", mount_point)
            assert result is False

    def test_mount_sd_card_command_missing(self, detector, tmp_path):
        """mount 或 sudo 不可用时返回 False，不抛出异常"""
        with patch("subprocess.run", side_effect=FileNotFoundError("mount")):
            result = detector.mount_sd_card("/dev/sda1", tmp_path / "sd_card")
            assert result is False

    def test_unmount_sd_card_success(self, detector, tmp_path):
        """测试成功卸载SD卡"""
        mount_point = tmp_path / "sd_card"

        mock_result = MagicMock()
        mock_result.returncode = 0

        with patch("subprocess.run", return_value=mock_result) as mock_run:
            result = detector.unmount_sd_card(mount_point)
            assert result is True

            # 验证调用了 udisksctl 命令（优先使用）
            mock_run.assert_called()
            call_args = mock_run.call_args[0][0]
            assert "udisksctl" in call_args
            assert "unmount" in call_args

    def test_unmount_sd_card_failure(self, detector, tmp_path):
        """测试卸载SD卡失败"""
        mount_point = tmp_path / "sd_card"

        import subprocess

        with patch(
            "subprocess.run",
            side_effect=subprocess.CalledProcessError(
                1, "umount", stderr=b"umount failed"
            ),
        ):
            result = detector.unmount_sd_card(mount_point)
            assert result is False

    def test_unmount_sd_card_fallback_to_sudo(self, detector, tmp_path):
        """测试 udisksctl 失败时回退到 sudo umount"""
        mount_point = tmp_path / "sd_card"

        # 第一次调用 udisksctl 失败，第二次调用 sudo umount 成功
        def mock_run_side_effect(cmd, **kwargs):
            if cmd[0] == "udisksctl":
                raise FileNotFoundError("udisksctl not found")
            elif cmd[0] == "sudo":
                mock_result = MagicMock()
                mock_result.returncode = 0
                return mock_result
            return MagicMock()

        with patch("subprocess.run", side_effect=mock_run_side_effect) as mock_run:
            result = detector.unmount_sd_card(mount_point)
            assert result is True

            # 验证调用了两次：第一次 udisksctl，第二次 sudo umount
            assert mock_run.call_count == 2
            first_call = mock_run.call_args_list[0][0][0]
            second_call = mock_run.call_args_list[1][0][0]
            assert first_call[0] == "udisksctl"
            assert second_call[0] == "sudo"
            assert "umount" in second_call

    def test_unmount_sd_card_missing_commands(self, detector, tmp_path):
        """udisksctl 与 sudo 都不存在时不抛出异常"""
        with patch("subprocess.run", side_effect=FileNotFoundError):
            result = detector.unmount_sd_card(tmp_path / "sd_card")
            assert result is False

    def test_unmount_sd_card_without_sudo_fallback(self, detector, tmp_path):
        """allow_sudo=False 时 udisksctl 失败后直接返回"""
        with patch("subprocess.run", side_effect=FileNotFoundError) as mock_run:
            result = detector.unmount_sd_card(
                tmp_path / "sd_card",
                allow_sudo=False,
            )

        assert result is False
        # 只尝试了一次 udisksctl，没有调用 sudo umount
        assert mock_run.call_count == 1


class TestRequirePhotosSemantics:
    """detect_camera_sd_card 的 require_photos 两种语义"""

    @pytest.fixture
    def detector(self):
        """创建检测器实例"""
        return SDCardDetector(min_size_gb=30, max_size_gb=256)

    def test_empty_card_accepted_when_photos_not_required(self, detector, tmp_path):
        """require_photos=False 时，空卡只要 DCIM 与容量有效即通过"""
        (tmp_path / "DCIM" / "100NZ502").mkdir(parents=True)
        with patch.object(detector, "_check_capacity", return_value=(True, 60.0)):
            assert (
                detector.detect_camera_sd_card(tmp_path, require_photos=False) is True
            )

    def test_empty_card_rejected_by_default(self, detector, tmp_path):
        """默认 require_photos=True 时，空卡不通过（udev 语义不变）"""
        (tmp_path / "DCIM" / "100NZ502").mkdir(parents=True)
        with patch.object(detector, "_check_capacity", return_value=(True, 60.0)):
            assert detector.detect_camera_sd_card(tmp_path) is False

    def test_photos_not_required_still_needs_dcim(self, detector, tmp_path):
        """require_photos=False 仍要求 DCIM 目录"""
        with patch.object(detector, "_check_capacity", return_value=(True, 60.0)):
            assert (
                detector.detect_camera_sd_card(tmp_path, require_photos=False) is False
            )

    def test_photos_not_required_still_checks_capacity(self, detector, tmp_path):
        """require_photos=False 仍检查容量"""
        (tmp_path / "DCIM" / "100NZ502").mkdir(parents=True)
        with patch.object(detector, "_check_capacity", return_value=(False, 10.0)):
            assert (
                detector.detect_camera_sd_card(tmp_path, require_photos=False) is False
            )

    def test_photo_check_short_circuits(self, detector, tmp_path, monkeypatch):
        """找到第一张匹配照片即返回，不再遍历整张卡"""
        (tmp_path / "DCIM" / "100NZ502").mkdir(parents=True)

        def fake_rglob(self, pattern, **kwargs):
            yield self / "DSC_0001.JPG"
            raise AssertionError("照片检查未短路，继续遍历了整张卡")

        monkeypatch.setattr(Path, "rglob", fake_rglob)
        with patch.object(detector, "_check_capacity", return_value=(True, 60.0)):
            assert detector.detect_camera_sd_card(tmp_path) is True

    def test_no_photo_scan_when_not_required(self, detector, tmp_path, monkeypatch):
        """require_photos=False 时完全不遍历照片"""

        def fail_rglob(self, pattern, **kwargs):
            raise AssertionError("require_photos=False 不应扫描照片")

        monkeypatch.setattr(Path, "rglob", fail_rglob)
        (tmp_path / "DCIM" / "100NZ502").mkdir(parents=True)
        with patch.object(detector, "_check_capacity", return_value=(True, 60.0)):
            assert (
                detector.detect_camera_sd_card(tmp_path, require_photos=False) is True
            )


class TestFindMountPoint:
    """find_mount_point 方法测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """在任意平台上显式测试 POSIX findmnt 分支"""
        monkeypatch.setattr(detector_module, "IS_WINDOWS", False)

    @pytest.fixture
    def detector(self):
        """创建检测器实例"""
        return SDCardDetector(min_size_gb=30, max_size_gb=256)

    def test_find_mount_point_success(self, detector):
        """测试成功找到挂载点"""
        mock_result = MagicMock()
        mock_result.stdout = "/media/user/DA0C-005E\n"
        mock_result.returncode = 0

        with patch("subprocess.run", return_value=mock_result) as mock_run:
            result = detector.find_mount_point("sda1")

            assert result is not None
            assert result == Path("/media/user/DA0C-005E")

            # 验证调用了 findmnt 命令
            mock_run.assert_called_once()
            call_args = mock_run.call_args[0][0]
            assert call_args[0] == "findmnt"
            assert "/dev/sda1" in call_args

    def test_find_mount_point_not_mounted(self, detector):
        """测试设备未挂载"""
        mock_result = MagicMock()
        mock_result.stdout = "\n"
        mock_result.returncode = 0

        with patch("subprocess.run", return_value=mock_result):
            result = detector.find_mount_point("sda1")
            assert result is None

    def test_find_mount_point_command_failure(self, detector):
        """测试 findmnt 命令执行失败"""
        import subprocess

        with patch(
            "subprocess.run",
            side_effect=subprocess.CalledProcessError(1, "findmnt", stderr=b"error"),
        ):
            result = detector.find_mount_point("sda1")
            assert result is None

    def test_find_mount_point_command_missing(self, detector):
        """findmnt 不存在时返回 None，不抛出异常"""
        with patch("subprocess.run", side_effect=FileNotFoundError("findmnt")):
            assert detector.find_mount_point("sda1") is None

    def test_find_mount_point_with_different_devices(self, detector):
        """测试不同设备名称"""
        mock_result = MagicMock()
        mock_result.stdout = "/mnt/usb\n"
        mock_result.returncode = 0

        with patch("subprocess.run", return_value=mock_result) as mock_run:
            result = detector.find_mount_point("sdb2")

            assert result is not None
            assert result == Path("/mnt/usb")

            # 验证使用了正确的设备路径
            call_args = mock_run.call_args[0][0]
            assert "/dev/sdb2" in call_args


class TestWindowsPlatformBranches:
    """Windows 平台分支测试（在非 Windows 环境通过 mock 验证）"""

    @pytest.fixture
    def detector(self):
        """创建检测器实例"""
        return SDCardDetector(min_size_gb=30, max_size_gb=256)

    def test_unmount_sd_card_unsupported(self, detector, tmp_path, monkeypatch):
        """Windows 卸载返回 False 且不调用外部命令"""
        monkeypatch.setattr(detector_module, "IS_WINDOWS", True)
        with patch("subprocess.run") as mock_run:
            assert detector.unmount_sd_card(tmp_path / "E") is False
            mock_run.assert_not_called()

    def test_mount_sd_card_unsupported(self, detector, tmp_path, monkeypatch):
        """Windows 挂载返回 False 且不调用外部命令"""
        monkeypatch.setattr(detector_module, "IS_WINDOWS", True)
        with patch("subprocess.run") as mock_run:
            assert detector.mount_sd_card("E:", tmp_path / "E") is False
            mock_run.assert_not_called()

    def test_find_mount_point_unsupported(self, detector, monkeypatch):
        """Windows 查找挂载点返回 None 且不调用外部命令"""
        monkeypatch.setattr(detector_module, "IS_WINDOWS", True)
        with patch("subprocess.run") as mock_run:
            assert detector.find_mount_point("E:") is None
            mock_run.assert_not_called()
