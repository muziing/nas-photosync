"""
上传器边缘情况测试
"""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock, patch

import pytest

from nas_photosync.media.scanner import PhotoFile
from nas_photosync.target import SSHConfig
from nas_photosync.target.uploader import NASUploader


class TestUploaderEdgeCases:
    """上传器边缘情况测试"""

    def test_upload_file_with_special_characters(self, tmp_path):
        """测试上传包含特殊字符的文件名"""
        key_path = tmp_path / "key"
        key_path.write_text("fake_key")

        uploader = NASUploader(
            SSHConfig(
                host="test.host",
                port=22,
                username="testuser",
                key_path=str(key_path),
            ),
            remote_path="/test/path",
        )

        local_file = tmp_path / "test.JPG"
        local_file.write_bytes(b"data")

        special_filename = "20261112_特殊字符_DSC_0001.JPG"

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "NEW"
        mock_result.stderr = ""

        with patch("subprocess.run", return_value=mock_result):
            result = uploader.upload_file(local_file, special_filename)
            assert result is True

    def test_upload_with_network_timeout(self, tmp_path):
        """测试网络超时"""
        key_path = tmp_path / "key"
        key_path.write_text("fake_key")

        uploader = NASUploader(
            SSHConfig(
                host="test.host",
                port=22,
                username="testuser",
                key_path=str(key_path),
            ),
            remote_path="/test/path",
        )

        local_file = tmp_path / "test.JPG"
        local_file.write_bytes(b"data")

        with patch(
            "subprocess.run", side_effect=subprocess.TimeoutExpired("sftp", 300)
        ):
            result = uploader.upload_file(local_file, "test.JPG")
            assert result is False

    def test_upload_with_generic_exception(self, tmp_path):
        """测试通用异常"""
        key_path = tmp_path / "key"
        key_path.write_text("fake_key")

        uploader = NASUploader(
            SSHConfig(
                host="test.host",
                port=22,
                username="testuser",
                key_path=str(key_path),
            ),
            remote_path="/test/path",
        )

        local_file = tmp_path / "test.JPG"
        local_file.write_bytes(b"data")

        with patch("subprocess.run", side_effect=RuntimeError("unexpected error")):
            result = uploader.upload_file(local_file, "test.JPG")
            assert result is False

    def test_ensure_remote_dir_with_exception(self, tmp_path):
        """测试创建远程目录时异常"""
        key_path = tmp_path / "key"
        key_path.write_text("fake_key")

        uploader = NASUploader(
            SSHConfig(
                host="test.host",
                port=22,
                username="testuser",
                key_path=str(key_path),
            ),
            remote_path="/test/path",
        )

        with patch("subprocess.run", side_effect=RuntimeError("unexpected")):
            result = uploader._ensure_remote_dir("/test/dir")
            assert result is False

    def test_upload_files_empty_list(self, tmp_path):
        """测试上传空文件列表"""
        key_path = tmp_path / "key"
        key_path.write_text("fake_key")

        uploader = NASUploader(
            SSHConfig(
                host="test.host",
                port=22,
                username="testuser",
                key_path=str(key_path),
            ),
            remote_path="/test/path",
        )

        def rename_func(filename: str, mtime: float) -> str:
            return f"renamed_{filename}"

        success, fail = uploader.upload_files([], rename_func)
        assert success == 0
        assert fail == 0


class TestUploaderInternalBranches:
    """上传器内部辅助函数分支测试"""

    @pytest.fixture
    def uploader(self, tmp_path):
        key_path = tmp_path / "key"
        key_path.write_text("fake_key")
        return NASUploader(
            SSHConfig(
                host="test.host",
                port=22,
                username="testuser",
                key_path=str(key_path),
            ),
            remote_path="/test/path",
        )

    def test_check_known_host_delegates(self, uploader):
        """check_known_host 委托给 SSHConfig"""
        with patch(
            "nas_photosync.target.SSHConfig.check_known_host",
            return_value=True,
        ) as check:
            assert uploader.check_known_host() is True
        check.assert_called_once()

    def test_move_generic_exception_returns_error(self, uploader):
        """mv 非超时异常返回错误信息"""
        with patch("subprocess.run", side_effect=RuntimeError("ssh crashed")):
            ok, error = uploader._move_temp_to_final("/tmp/a", "/final/a")

        assert ok is False
        assert error == "ssh crashed"

    def test_sftp_generic_exception_returns_error(self, uploader, tmp_path):
        """SFTP 批处理异常返回错误信息"""
        local = tmp_path / "a.JPG"
        local.write_bytes(b"data")
        with patch.object(
            uploader.backend,
            "run_sftp_batch",
            side_effect=RuntimeError("sftp crashed"),
        ):
            ok, error = uploader._upload_one_sftp(local, "/target/a.JPG", 300)

        assert ok is False
        assert error == "sftp crashed"

    def test_resolve_photo_time_keeps_aware_exif(self, uploader, tmp_path):
        """EXIF 时间已带时区时原样返回"""
        from datetime import UTC, datetime

        photo = PhotoFile(
            path=tmp_path / "a.JPG",
            filename="a.JPG",
            size=1,
            modification_time=1.0,
            exif_datetime=datetime(2026, 12, 1, 17, 12, 30, tzinfo=UTC),
        )

        resolved = uploader._resolve_photo_time(photo, "Asia/Shanghai")

        assert resolved == photo.exif_datetime

    def test_to_utc_applies_timezone_to_naive_time(self, uploader):
        """无时区时间按给定时区转换为 UTC"""
        from datetime import UTC, datetime

        resolved = uploader._to_utc(datetime(2026, 12, 1, 17, 12, 30), "Asia/Shanghai")

        assert resolved == datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC)

    def test_to_utc_without_timezone_returns_none(self, uploader):
        """没有时区信息时返回 None"""
        from datetime import datetime

        assert uploader._to_utc(datetime(2026, 12, 1, 17, 12, 30), None) is None
