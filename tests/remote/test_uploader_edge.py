"""
上传器边缘情况测试
"""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock, patch

from snapsync.remote import SSHConfig
from snapsync.remote.uploader import NASUploader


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

        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("scp", 300)):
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
