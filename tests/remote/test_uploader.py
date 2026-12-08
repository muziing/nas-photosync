"""
上传模块测试
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import snapsync.remote as remote_module
import snapsync.remote.uploader as uploader_module
from snapsync.media.scanner import PhotoFile
from snapsync.remote import SSHConfig
from snapsync.remote.uploader import NASUploader


class TestNASUploader:
    """NAS上传器测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """默认显式测试 POSIX scp 分支；Windows 测试自行覆盖为 True"""
        monkeypatch.setattr(uploader_module, "IS_WINDOWS", False)
        monkeypatch.setattr(remote_module, "IS_WINDOWS", False)

    @pytest.fixture
    def uploader(self, tmp_path):
        """创建上传器实例"""
        key_path = tmp_path / "test_key"
        key_path.write_text("fake_key")

        return NASUploader(
            SSHConfig(
                host="192.168.1.100",
                port=2222,
                username="testuser",
                key_path=str(key_path),
            ),
            remote_path="/vol1/photos",
        )

    @pytest.fixture
    def sample_photo(self, tmp_path):
        """创建示例照片文件"""
        photo_path = tmp_path / "DSC_0001.JPG"
        photo_path.write_bytes(b"fake_photo_data" * 100)

        return PhotoFile(
            path=photo_path,
            filename="DSC_0001.JPG",
            size=photo_path.stat().st_size,
            modification_time=1794496597.81,
            content_hash="abc123def456",
        )

    def test_build_ssh_base_cmd(self, uploader):
        """测试构建SSH基础命令"""
        cmd = uploader._ssh_base_cmd

        assert "ssh" in cmd
        assert "-p" in cmd
        assert "2222" in cmd
        assert "testuser@192.168.1.100" in cmd

        # 验证 SSH 连接复用配置
        assert "ControlMaster=auto" in cmd
        assert any("ControlPath=" in c for c in cmd)
        assert any("ControlPersist=" in c for c in cmd)

    def test_test_connection_success(self, uploader):
        """测试SSH连接成功"""
        mock_result = MagicMock()
        mock_result.returncode = 0

        with patch("subprocess.run", return_value=mock_result):
            result = uploader.test_connection()
            assert result is True

    def test_test_connection_failure(self, uploader):
        """测试SSH连接失败"""
        mock_result = MagicMock()
        mock_result.returncode = 1

        with patch("subprocess.run", return_value=mock_result):
            result = uploader.test_connection()
            assert result is False

    def test_test_connection_timeout(self, uploader):
        """测试SSH连接超时"""
        import subprocess

        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("ssh", 10)):
            result = uploader.test_connection()
            assert result is False

    def test_ensure_remote_dir_success(self, uploader):
        """测试创建远程目录成功"""
        mock_result = MagicMock()
        mock_result.returncode = 0

        with patch("subprocess.run", return_value=mock_result):
            result = uploader._ensure_remote_dir("/test/dir")
            assert result is True

    def test_ensure_remote_dir_failure(self, uploader):
        """测试创建远程目录失败"""
        mock_result = MagicMock()
        mock_result.returncode = 1

        with patch("subprocess.run", return_value=mock_result):
            result = uploader._ensure_remote_dir("/test/dir")
            assert result is False

    def test_upload_file_success(self, uploader, sample_photo):
        """测试上传文件成功"""
        # 模拟scp和ssh命令成功
        mock_result = MagicMock()
        mock_result.returncode = 0

        with patch("subprocess.run", return_value=mock_result):
            result = uploader.upload_file(
                sample_photo.path, "20261112_231637_810_DSC_0001.JPG"
            )
            assert result is True

    def test_upload_file_scp_failure(self, uploader, sample_photo):
        """测试scp上传失败"""
        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stderr = b"scp failed"

        with patch("subprocess.run", return_value=mock_result):
            result = uploader.upload_file(
                sample_photo.path, "20261112_231637_810_DSC_0001.JPG"
            )
            assert result is False

    def test_upload_file_timeout(self, uploader, sample_photo):
        """测试上传超时"""
        import subprocess

        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("scp", 300)):
            result = uploader.upload_file(
                sample_photo.path, "20261112_231637_810_DSC_0001.JPG"
            )
            assert result is False

    def test_windows_upload_uses_sftp_instead_of_scp(
        self, uploader, sample_photo, monkeypatch
    ):
        """Windows 单文件回退使用 sftp put，不调用 scp"""
        monkeypatch.setattr(uploader_module, "IS_WINDOWS", True)
        calls: list[list[str]] = []
        batches: list[str] = []

        def fake_run(cmd, **kwargs):
            calls.append([str(part) for part in cmd])
            result = MagicMock()
            result.returncode = 0
            result.stderr = b""
            if "sftp" in cmd:
                batch_path = Path(cmd[cmd.index("-b") + 1])
                batches.append(batch_path.read_text(encoding="utf-8"))
            return result

        with patch("subprocess.run", side_effect=fake_run):
            result = uploader.upload_file(
                sample_photo.path, "20261112_231637_810_DSC_0001.JPG"
            )

        assert result is True
        assert all(call[0] != "scp" for call in calls)
        assert batches
        batch = batches[0]
        assert batch.startswith("put ")
        assert sample_photo.path.as_posix() in batch
        assert "20261112_231637_810_DSC_0001.JPG" in batch

    def test_windows_sftp_upload_failure(self, uploader, sample_photo, monkeypatch):
        """Windows sftp 上传失败时返回 stderr"""
        monkeypatch.setattr(uploader_module, "IS_WINDOWS", True)

        def fake_run(cmd, **kwargs):
            result = MagicMock()
            if "sftp" in cmd:
                result.returncode = 1
                result.stderr = b"sftp put failed"
            else:
                result.returncode = 0
                result.stderr = b""
            return result

        with patch("subprocess.run", side_effect=fake_run):
            ok, error = uploader._upload_one(
                sample_photo.path, "20261112_231637_810_DSC_0001.JPG"
            )

        assert ok is False
        assert error is not None
        assert "sftp put failed" in error

    def test_windows_sftp_path_with_spaces(self, uploader, tmp_path, monkeypatch):
        """含空格的本地路径在 sftp 批处理中被正确引用且使用 POSIX 分隔符"""
        monkeypatch.setattr(uploader_module, "IS_WINDOWS", True)
        spaced_dir = tmp_path / "SD Card"
        spaced_dir.mkdir()
        local_path = spaced_dir / "DSC 0001.JPG"
        local_path.write_bytes(b"fake_data")
        batches: list[str] = []

        def fake_run(cmd, **kwargs):
            result = MagicMock()
            result.returncode = 0
            result.stderr = b""
            if "sftp" in cmd:
                batch_path = Path(cmd[cmd.index("-b") + 1])
                batches.append(batch_path.read_text(encoding="utf-8"))
            return result

        with patch("subprocess.run", side_effect=fake_run):
            assert uploader.upload_file(local_path, "renamed with space.JPG") is True

        assert batches
        batch = batches[0]
        assert f'"{local_path.as_posix()}"' in batch
        assert "\\" not in batch

    def test_windows_sftp_upload_timeout(self, uploader, sample_photo, monkeypatch):
        """Windows sftp 上传超时返回失败而不是抛异常"""
        import subprocess

        monkeypatch.setattr(uploader_module, "IS_WINDOWS", True)

        with patch(
            "subprocess.run", side_effect=subprocess.TimeoutExpired("sftp", 300)
        ):
            ok, error = uploader._upload_one(sample_photo.path, "renamed.JPG")

        assert ok is False
        assert error == "上传超时"

    def test_upload_files_batch(self, uploader, tmp_path):
        """测试批量上传"""
        # 创建多个示例照片
        photos = []
        for i in range(5):
            photo_path = tmp_path / f"DSC_{i:04d}.JPG"
            photo_path.write_bytes(b"fake_data")
            photos.append(
                PhotoFile(
                    path=photo_path,
                    filename=f"DSC_{i:04d}.JPG",
                    size=100,
                    modification_time=1794496597.81 + i,
                    content_hash=f"hash{i}",
                )
            )

        # 模拟上传成功
        mock_result = MagicMock()
        mock_result.returncode = 0

        def rename_func(filename, mtime):
            return f"renamed_{filename}"

        with patch("subprocess.run", return_value=mock_result):
            success, fail = uploader.upload_files(photos, rename_func)
            assert success == 5
            assert fail == 0

    def test_upload_files_partial_failure(self, uploader, tmp_path):
        """测试批量上传部分失败（SFTP 批量上传回退到逐个上传）"""
        # 创建多个示例照片
        photos = []
        for i in range(5):
            photo_path = tmp_path / f"DSC_{i:04d}.JPG"
            photo_path.write_bytes(b"fake_data")
            photos.append(
                PhotoFile(
                    path=photo_path,
                    filename=f"DSC_{i:04d}.JPG",
                    size=100,
                    modification_time=1794496597.81 + i,
                    content_hash=f"hash{i}",
                )
            )

        # 模拟 SFTP 批量上传失败，回退到逐个上传
        # 让第2个和第4个文件的scp失败
        def mock_run_side_effect(*args, **kwargs):
            cmd = args[0] if args else kwargs.get("args", [])
            mock_result = MagicMock()

            # SFTP 批量上传失败
            if "sftp" in cmd:
                mock_result.returncode = 1
                mock_result.stderr = b"sftp failed"
                return mock_result

            # 回退到 SCP 逐个上传
            if "scp" in cmd:
                cmd_str = " ".join(str(c) for c in cmd)
                if "DSC_0001.JPG" in cmd_str or "DSC_0003.JPG" in cmd_str:
                    mock_result.returncode = 1
                    mock_result.stderr = b"scp failed"
                    return mock_result

            mock_result.returncode = 0
            return mock_result

        def rename_func(filename, mtime):
            return f"renamed_{filename}"

        with patch("subprocess.run", side_effect=mock_run_side_effect):
            success, fail = uploader.upload_files(photos, rename_func)
            assert success == 3
            assert fail == 2

    def test_upload_files_parallel(self, uploader, tmp_path):
        """测试 SFTP 批量上传"""
        # 创建多个示例照片
        photos = []
        for i in range(8):
            photo_path = tmp_path / f"DSC_{i:04d}.JPG"
            photo_path.write_bytes(b"fake_data")
            photos.append(
                PhotoFile(
                    path=photo_path,
                    filename=f"DSC_{i:04d}.JPG",
                    size=100,
                    modification_time=1794496597.81 + i,
                    content_hash=f"hash{i}",
                )
            )

        # 模拟上传成功
        mock_result = MagicMock()
        mock_result.returncode = 0

        def rename_func(filename, mtime):
            return f"renamed_{filename}"

        with patch("subprocess.run", return_value=mock_result):
            success, fail = uploader.upload_files(photos, rename_func)
            assert success == 8
            assert fail == 0

    def test_upload_files_parallel_partial_failure(self, uploader, tmp_path):
        """测试 SFTP 批量上传部分失败（回退到逐个上传）"""
        # 创建多个示例照片
        photos = []
        for i in range(6):
            photo_path = tmp_path / f"DSC_{i:04d}.JPG"
            photo_path.write_bytes(b"fake_data")
            photos.append(
                PhotoFile(
                    path=photo_path,
                    filename=f"DSC_{i:04d}.JPG",
                    size=100,
                    modification_time=1794496597.81 + i,
                    content_hash=f"hash{i}",
                )
            )

        # 模拟 SFTP 批量上传失败，回退到逐个上传
        def mock_run_side_effect(*args, **kwargs):
            cmd = args[0] if args else kwargs.get("args", [])
            mock_result = MagicMock()

            # SFTP 批量上传失败
            if "sftp" in cmd:
                mock_result.returncode = 1
                mock_result.stderr = b"sftp failed"
                return mock_result

            # 回退到 SCP 逐个上传，让 DSC_0002.JPG 失败
            if "scp" in cmd:
                cmd_str = " ".join(str(c) for c in cmd)
                if "DSC_0002.JPG" in cmd_str:
                    mock_result.returncode = 1
                    mock_result.stderr = b"scp failed"
                    return mock_result

            mock_result.returncode = 0
            return mock_result

        def rename_func(filename, mtime):
            return f"renamed_{filename}"

        with patch("subprocess.run", side_effect=mock_run_side_effect):
            success, fail = uploader.upload_files(photos, rename_func)
            assert success == 5
            assert fail == 1

    def test_upload_files_sequential_mode(self, uploader, tmp_path):
        """测试串行上传模式（parallel=1）"""
        photos = []
        for i in range(3):
            photo_path = tmp_path / f"DSC_{i:04d}.JPG"
            photo_path.write_bytes(b"fake_data")
            photos.append(
                PhotoFile(
                    path=photo_path,
                    filename=f"DSC_{i:04d}.JPG",
                    size=100,
                    modification_time=1794496597.81 + i,
                    content_hash=f"hash{i}",
                )
            )

        mock_result = MagicMock()
        mock_result.returncode = 0

        def rename_func(filename, mtime):
            return f"renamed_{filename}"

        with patch("subprocess.run", return_value=mock_result):
            # parallel=1 应该使用串行模式
            success, fail = uploader.upload_files(photos, rename_func, parallel=1)
            assert success == 3
            assert fail == 0

    def test_upload_files_batch_sftp(self, uploader, tmp_path):
        """测试 SFTP 批量上传"""
        # 创建多个示例照片
        files = []
        for i in range(5):
            photo_path = tmp_path / f"DSC_{i:04d}.JPG"
            photo_path.write_bytes(b"fake_data")
            files.append((photo_path, f"renamed_DSC_{i:04d}.JPG"))

        # 模拟 SFTP 上传成功
        mock_result = MagicMock()
        mock_result.returncode = 0

        with patch("subprocess.run", return_value=mock_result):
            success, fail = uploader.upload_files_batch(files)
            assert success == 5
            assert fail == 0

    def test_sftp_batch_fallback_to_scp(self, uploader, tmp_path):
        """测试 SFTP 批量上传失败时回退到 SCP 逐个上传"""
        # 创建示例照片
        files = [
            (tmp_path / "DSC_0001.JPG", "renamed_0001.JPG"),
            (tmp_path / "DSC_0002.JPG", "renamed_0002.JPG"),
        ]
        for path, _ in files:
            path.write_bytes(b"fake_data")

        # 模拟 SFTP 失败，SCP 成功
        def mock_run_side_effect(*args, **kwargs):
            cmd = args[0] if args else kwargs.get("args", [])
            mock_result = MagicMock()

            if "sftp" in cmd:
                mock_result.returncode = 1
                mock_result.stderr = b"sftp failed"
                return mock_result

            mock_result.returncode = 0
            return mock_result

        with patch("subprocess.run", side_effect=mock_run_side_effect):
            success, fail = uploader.upload_files_batch(files)
            assert success == 2
            assert fail == 0

    def test_move_timeout_but_final_exists_is_success(self, uploader):
        """远端 mv 超时但最终文件已存在时按成功处理"""
        import subprocess

        def mock_run_side_effect(cmd, **kwargs):
            if "mv" in cmd:
                assert (
                    kwargs.get("timeout") == uploader_module.REMOTE_MOVE_TIMEOUT_SECONDS
                )
                raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 60))
            result = MagicMock()
            result.returncode = 0
            return result

        with patch("subprocess.run", side_effect=mock_run_side_effect):
            ok, error = uploader._move_temp_to_final(
                "/vol1/photos/.temp/a.JPG",
                "/vol1/photos/a.JPG",
            )

        assert ok is True
        assert error is None

    def test_move_timeout_and_final_missing_fails(self, uploader):
        """远端 mv 超时且最终文件不存在时返回失败"""
        import subprocess

        def mock_run_side_effect(cmd, **kwargs):
            if "mv" in cmd:
                raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 60))
            result = MagicMock()
            # test -e 返回非 0，表示最终文件不存在
            result.returncode = 1
            return result

        with patch("subprocess.run", side_effect=mock_run_side_effect):
            ok, error = uploader._move_temp_to_final(
                "/vol1/photos/.temp/a.JPG",
                "/vol1/photos/a.JPG",
            )

        assert ok is False
        assert error is not None
        assert "超时" in error

    def test_remote_file_exists_timeout_returns_false(self, uploader):
        """检查最终文件超时时保守返回不存在"""
        import subprocess

        with patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired("ssh", 10),
        ):
            assert uploader._remote_file_exists("/vol1/photos/a.JPG") is False

    def test_upload_file_rename_failure(self, uploader, sample_photo):
        """测试上传后远程重命名失败"""

        def mock_run_side_effect(*args, **kwargs):
            cmd = args[0] if args else kwargs.get("args", [])
            mock_result = MagicMock()

            # scp 上传成功
            if "scp" in cmd:
                mock_result.returncode = 0
                return mock_result

            # mv 重命名失败
            if "mv" in cmd:
                mock_result.returncode = 1
                mock_result.stderr = b"rename failed"
                return mock_result

            mock_result.returncode = 0
            return mock_result

        with patch("subprocess.run", side_effect=mock_run_side_effect):
            result = uploader.upload_file(
                sample_photo.path, "20261112_231637_810_DSC_0001.JPG"
            )
            assert result is False

    def test_upload_files_batch_rename_failure(self, uploader, tmp_path):
        """测试 SFTP 批量上传后重命名失败"""
        files = [
            (tmp_path / "DSC_0001.JPG", "renamed_0001.JPG"),
            (tmp_path / "DSC_0002.JPG", "renamed_0002.JPG"),
        ]
        for path, _ in files:
            path.write_bytes(b"fake_data")

        call_count = [0]

        def mock_run_side_effect(*args, **kwargs):
            cmd = args[0] if args else kwargs.get("args", [])
            mock_result = MagicMock()

            # SFTP 批量上传成功
            if "sftp" in cmd:
                mock_result.returncode = 0
                return mock_result

            # 第一个 mv 成功，第二个失败
            if "mv" in cmd:
                call_count[0] += 1
                if call_count[0] == 1:
                    mock_result.returncode = 0
                else:
                    mock_result.returncode = 1
                    mock_result.stderr = b"rename failed"
                return mock_result

            mock_result.returncode = 0
            return mock_result

        with patch("subprocess.run", side_effect=mock_run_side_effect):
            success, fail = uploader.upload_files_batch(files)
            assert success == 1
            assert fail == 1

    def test_upload_files_batch_exception_fallback(self, uploader, tmp_path):
        """测试 SFTP 批量上传时出现异常回退到逐个上传"""
        files = [
            (tmp_path / "DSC_0001.JPG", "renamed_0001.JPG"),
        ]
        for path, _ in files:
            path.write_bytes(b"fake_data")

        def mock_run_side_effect(*args, **kwargs):
            cmd = args[0] if args else kwargs.get("args", [])
            mock_result = MagicMock()

            # SFTP 抛出异常
            if "sftp" in cmd:
                raise RuntimeError("unexpected sftp error")

            # SCP 回退成功
            mock_result.returncode = 0
            return mock_result

        with patch("subprocess.run", side_effect=mock_run_side_effect):
            success, fail = uploader.upload_files_batch(files)
            assert success == 1
            assert fail == 0

    def test_fallback_upload_with_exception(self, uploader, tmp_path):
        """测试回退上传时出现异常"""
        files = [
            (tmp_path / "DSC_0001.JPG", "renamed_0001.JPG"),
        ]
        for path, _ in files:
            path.write_bytes(b"fake_data")

        with patch("subprocess.run", side_effect=RuntimeError("unexpected error")):
            success, fail = uploader._upload_files_fallback(files, "/tmp/test")
            assert fail == 1
            assert success == 0

    def test_fallback_upload_rename_failure(self, uploader, tmp_path):
        """测试回退上传时重命名失败"""
        files = [
            (tmp_path / "DSC_0001.JPG", "renamed_0001.JPG"),
        ]
        for path, _ in files:
            path.write_bytes(b"fake_data")

        def mock_run_side_effect(*args, **kwargs):
            cmd = args[0] if args else kwargs.get("args", [])
            mock_result = MagicMock()

            if "scp" in cmd:
                mock_result.returncode = 0
                return mock_result

            if "mv" in cmd:
                mock_result.returncode = 1
                mock_result.stderr = b"rename failed"
                return mock_result

            mock_result.returncode = 0
            return mock_result

        with patch("subprocess.run", side_effect=mock_run_side_effect):
            success, fail = uploader._upload_files_fallback(files, "/tmp/test")
            assert success == 0
            assert fail == 1

    def test_upload_files_with_timezone_info(self, uploader, tmp_path):
        """测试带时区信息的上传"""
        from datetime import datetime

        photo_path = tmp_path / "DSC_0001.JPG"
        photo_path.write_bytes(b"fake_data")

        photo = PhotoFile(
            path=photo_path,
            filename="DSC_0001.JPG",
            size=100,
            modification_time=1794496597.81,
            content_hash="hash1",
            exif_datetime=datetime(2024, 6, 15, 14, 30, 0),
        )

        mock_result = MagicMock()
        mock_result.returncode = 0

        def rename_func(filename, mtime):
            return f"renamed_{filename}"

        # 提供时区信息
        photo_timezones = {id(photo): "Asia/Tokyo"}

        with patch("subprocess.run", return_value=mock_result):
            success, fail = uploader.upload_files(
                [photo], rename_func, photo_timezones=photo_timezones
            )
            assert success == 1
            assert fail == 0

    def test_upload_files_with_timestamp_timezone(self, uploader, tmp_path):
        """测试时间戳类型的时区处理"""
        photo_path = tmp_path / "DSC_0001.JPG"
        photo_path.write_bytes(b"fake_data")

        photo = PhotoFile(
            path=photo_path,
            filename="DSC_0001.JPG",
            size=100,
            modification_time=1794496597.81,
            content_hash="hash1",
        )

        mock_result = MagicMock()
        mock_result.returncode = 0

        def rename_func(filename, mtime):
            return f"renamed_{filename}"

        # 提供时区信息（modification_time 是 float 类型）
        photo_timezones = {id(photo): "America/New_York"}

        with patch("subprocess.run", return_value=mock_result):
            success, fail = uploader.upload_files(
                [photo], rename_func, photo_timezones=photo_timezones
            )
            assert success == 1
            assert fail == 0

    def test_upload_files_with_datetime_timezone(self, uploader, tmp_path):
        """测试 datetime 类型带时区的处理"""
        from datetime import datetime

        photo_path = tmp_path / "DSC_0001.JPG"
        photo_path.write_bytes(b"fake_data")

        # 无时区的 datetime
        photo = PhotoFile(
            path=photo_path,
            filename="DSC_0001.JPG",
            size=100,
            modification_time=1794496597.81,
            content_hash="hash1",
            exif_datetime=datetime(2024, 6, 15, 14, 30, 0),  # naive datetime
        )

        mock_result = MagicMock()
        mock_result.returncode = 0

        def rename_func(filename, mtime):
            return f"renamed_{filename}"

        photo_timezones = {id(photo): "Europe/London"}

        with patch("subprocess.run", return_value=mock_result):
            success, fail = uploader.upload_files(
                [photo], rename_func, photo_timezones=photo_timezones
            )
            assert success == 1
            assert fail == 0


class TestUploaderDetailedResults:
    """逐文件上传结果测试"""

    @pytest.fixture
    def uploader(self, tmp_path):
        key_path = tmp_path / "test_key"
        key_path.write_text("fake_key")
        return NASUploader(
            SSHConfig(
                host="192.168.1.100",
                port=2222,
                username="testuser",
                key_path=str(key_path),
            ),
            remote_path="/vol1/photos",
        )

    def test_exif_timezone_metadata(self, uploader, tmp_path):
        """返回 EXIF 时间/时区/UTC 归一化时间"""
        from datetime import UTC, datetime

        photo_path = tmp_path / "DSC_0001.JPG"
        photo_path.write_bytes(b"fake_data")
        photo = PhotoFile(
            path=photo_path,
            filename="DSC_0001.JPG",
            size=100,
            modification_time=1000.0,
            content_hash="a" * 64,
            exif_datetime=datetime(2026, 12, 1, 17, 12, 30),
        )

        mock_result = MagicMock()
        mock_result.returncode = 0

        def rename_func(filename, photo_time):
            return f"renamed_{filename}"

        with patch("subprocess.run", return_value=mock_result):
            results = uploader.upload_files_detailed(
                [photo],
                rename_func,
                photo_timezones={id(photo): "Asia/Shanghai"},
            )

        assert len(results) == 1
        result = results[0]
        assert result.success is True
        assert result.remote_name == "renamed_DSC_0001.JPG"
        assert result.tz == "Asia/Shanghai"
        assert result.time_source == "exif"
        assert result.taken_at == datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC)

    def test_mtime_fallback(self, uploader, tmp_path):
        """没有 EXIF 时使用 mtime"""
        photo_path = tmp_path / "DSC_0002.JPG"
        photo_path.write_bytes(b"fake_data")
        photo = PhotoFile(
            path=photo_path,
            filename="DSC_0002.JPG",
            size=100,
            modification_time=1000.0,
            content_hash="b" * 64,
        )

        mock_result = MagicMock()
        mock_result.returncode = 0

        def rename_func(filename, photo_time):
            return f"renamed_{filename}"

        with patch("subprocess.run", return_value=mock_result):
            results = uploader.upload_files_detailed(
                [photo],
                rename_func,
                photo_timezones={id(photo): "Asia/Shanghai"},
            )

        result = results[0]
        assert result.time_source == "mtime"
        assert result.taken_at is not None
