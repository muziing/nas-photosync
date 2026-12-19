"""
上传模块测试
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.target.sftp as remote_module
import nas_photosync.target.uploader as uploader_module
from nas_photosync.media.scanner import PhotoFile
from nas_photosync.target import LocalBackend, SSHConfig
from nas_photosync.target.uploader import NASUploader, UploadEngine, UploadItem


def ok_result(stdout: str = "NEW", stderr: str = "") -> MagicMock:
    """构造一个成功的外部命令结果"""
    result = MagicMock()
    result.returncode = 0
    result.stdout = stdout
    result.stderr = stderr
    return result


def failed_result(stderr: str | bytes = "failed") -> MagicMock:
    """构造一个失败的外部命令结果"""
    result = MagicMock()
    result.returncode = 1
    result.stdout = ""
    result.stderr = stderr
    return result


def command_text(cmd: list[str]) -> str:
    """把命令列表拼成便于断言和分支判断的字符串"""
    return " ".join(str(part) for part in cmd)


def sftp_batch_lines(cmd: list[str]) -> list[str] | None:
    """读取 sftp -b 批处理文件的内容行；非 sftp 命令返回 None"""
    if "sftp" not in cmd or "-b" not in cmd:
        return None
    batch_path = Path(cmd[cmd.index("-b") + 1])
    return batch_path.read_text(encoding="utf-8").splitlines()


class TestNASUploader:
    """NAS上传器测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """默认显式测试 POSIX 分支；Windows 测试自行覆盖为 True"""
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
        mock_result = ok_result()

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
        mock_result = ok_result()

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
        # 模拟 sftp 和 ssh 命令成功
        mock_result = ok_result()

        with patch("subprocess.run", return_value=mock_result):
            result = uploader.upload_file(
                sample_photo.path, "20261112_231637_810_DSC_0001.JPG"
            )
            assert result is True

    def test_upload_file_sftp_failure(self, uploader, sample_photo):
        """测试 SFTP 单文件上传失败"""
        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stderr = b"sftp failed"

        with patch("subprocess.run", return_value=mock_result):
            result = uploader.upload_file(
                sample_photo.path, "20261112_231637_810_DSC_0001.JPG"
            )
            assert result is False

    def test_upload_file_timeout(self, uploader, sample_photo):
        """测试上传超时"""
        import subprocess

        with patch(
            "subprocess.run", side_effect=subprocess.TimeoutExpired("sftp", 300)
        ):
            result = uploader.upload_file(
                sample_photo.path, "20261112_231637_810_DSC_0001.JPG"
            )
            assert result is False

    def test_windows_upload_uses_sftp_instead_of_scp(
        self, uploader, sample_photo, monkeypatch
    ):
        """Windows 单文件回退使用 sftp put，不调用 scp"""
        monkeypatch.setattr(remote_module, "IS_WINDOWS", True)
        calls: list[list[str]] = []
        batches: list[str] = []

        def fake_run(cmd, **kwargs):
            calls.append([str(part) for part in cmd])
            result = ok_result()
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
        monkeypatch.setattr(remote_module, "IS_WINDOWS", True)

        def fake_run(cmd, **kwargs):
            if "sftp" in cmd:
                result = MagicMock()
                result.returncode = 1
                result.stdout = ""
                result.stderr = b"sftp put failed"
                return result
            return ok_result()

        with patch("subprocess.run", side_effect=fake_run):
            ok, error = uploader._upload_one(
                sample_photo.path, "20261112_231637_810_DSC_0001.JPG"
            )

        assert ok is False
        assert error is not None
        assert "sftp put failed" in error

    def test_windows_sftp_path_with_spaces(self, uploader, tmp_path, monkeypatch):
        """含空格的本地路径在 sftp 批处理中被正确引用且使用 POSIX 分隔符"""
        monkeypatch.setattr(remote_module, "IS_WINDOWS", True)
        spaced_dir = tmp_path / "SD Card"
        spaced_dir.mkdir()
        local_path = spaced_dir / "DSC 0001.JPG"
        local_path.write_bytes(b"fake_data")
        batches: list[str] = []

        def fake_run(cmd, **kwargs):
            result = ok_result()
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

        monkeypatch.setattr(remote_module, "IS_WINDOWS", True)

        with patch(
            "subprocess.run", side_effect=subprocess.TimeoutExpired("sftp", 300)
        ):
            ok, error = uploader._upload_one(sample_photo.path, "renamed.JPG")

        assert ok is False
        assert error is not None
        assert error.startswith("上传超时")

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
        mock_result = ok_result()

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

        # 模拟 SFTP 批量上传失败，回退到逐个 SFTP 上传；让第 2 个和第 4 个失败
        def mock_run_side_effect(*args, **kwargs):
            cmd = args[0] if args else kwargs.get("args", [])
            lines = sftp_batch_lines(cmd)
            if lines is not None:
                if len(lines) > 1:
                    return failed_result(b"sftp batch failed")
                if any(name in lines[0] for name in ("DSC_0001.JPG", "DSC_0003.JPG")):
                    return failed_result(b"sftp put failed")
            return ok_result()

        def rename_func(filename, mtime):
            return f"renamed_{filename}"

        with patch("subprocess.run", side_effect=mock_run_side_effect):
            success, fail = uploader.upload_files(photos, rename_func)
            assert success == 3
            assert fail == 2

    def test_upload_files_batch_all_success(self, uploader, tmp_path):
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
        mock_result = ok_result()

        def rename_func(filename, mtime):
            return f"renamed_{filename}"

        with patch("subprocess.run", return_value=mock_result):
            success, fail = uploader.upload_files(photos, rename_func)
            assert success == 8
            assert fail == 0

    def test_upload_files_batch_partial_failure(self, uploader, tmp_path):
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

        # 模拟 SFTP 批量上传失败，回退到逐个 SFTP 上传，让 DSC_0002.JPG 失败
        def mock_run_side_effect(*args, **kwargs):
            cmd = args[0] if args else kwargs.get("args", [])
            lines = sftp_batch_lines(cmd)
            if lines is not None:
                if len(lines) > 1:
                    return failed_result(b"sftp batch failed")
                if "DSC_0002.JPG" in lines[0]:
                    return failed_result(b"sftp put failed")
            return ok_result()

        def rename_func(filename, mtime):
            return f"renamed_{filename}"

        with patch("subprocess.run", side_effect=mock_run_side_effect):
            success, fail = uploader.upload_files(photos, rename_func)
            assert success == 5
            assert fail == 1

    def test_upload_files_batch_sftp(self, uploader, tmp_path):
        """测试 SFTP 批量上传"""
        # 创建多个示例照片
        files = []
        for i in range(5):
            photo_path = tmp_path / f"DSC_{i:04d}.JPG"
            photo_path.write_bytes(b"fake_data")
            files.append((photo_path, f"renamed_DSC_{i:04d}.JPG"))

        # 模拟 SFTP 上传成功
        mock_result = ok_result()

        with patch("subprocess.run", return_value=mock_result):
            success, fail = uploader.upload_files_batch(files)
            assert success == 5
            assert fail == 0

    def test_sftp_batch_fallback_to_single_sftp(self, uploader, tmp_path):
        """测试 SFTP 批量上传失败时回退到逐个 SFTP 上传"""
        # 创建示例照片
        files = [
            (tmp_path / "DSC_0001.JPG", "renamed_0001.JPG"),
            (tmp_path / "DSC_0002.JPG", "renamed_0002.JPG"),
        ]
        for path, _ in files:
            path.write_bytes(b"fake_data")

        # 模拟批量 SFTP 失败，逐个 SFTP put 成功
        def mock_run_side_effect(*args, **kwargs):
            cmd = args[0] if args else kwargs.get("args", [])
            lines = sftp_batch_lines(cmd)
            if lines is not None and len(lines) > 1:
                return failed_result(b"sftp batch failed")
            return ok_result()

        with patch("subprocess.run", side_effect=mock_run_side_effect):
            success, fail = uploader.upload_files_batch(files)
            assert success == 2
            assert fail == 0

    def test_move_timeout_but_final_exists_is_success(self, uploader):
        """远端 mv 超时但最终文件已存在时按成功处理"""
        import subprocess

        def mock_run_side_effect(cmd, **kwargs):
            if "mv" in command_text(cmd):
                assert kwargs.get("timeout") == 60.0
                raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 60))
            result = MagicMock()
            # 探测脚本：最终文件存在（YES），临时文件已消失（NO）
            result.returncode = 0
            result.stdout = "NO" if ".temp" in command_text(cmd) else "YES"
            result.stderr = ""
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
            if "mv" in command_text(cmd):
                raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 60))
            result = MagicMock()
            result.stdout = ""
            result.stderr = ""
            # test -e 返回非 0，表示最终文件和临时文件都不存在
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

            # mv 重命名失败；其余（SFTP 上传）成功
            if "mv" in command_text(cmd):
                return failed_result(b"rename failed")

            return ok_result()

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

            # SFTP 批量上传成功
            if "sftp" in cmd:
                return ok_result()

            # 第一个 mv 成功，第二个失败
            if "mv" in command_text(cmd):
                call_count[0] += 1
                if call_count[0] == 1:
                    return ok_result()
                return failed_result(b"rename failed")

            return ok_result()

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

        sftp_calls = 0

        def mock_run_side_effect(*args, **kwargs):
            nonlocal sftp_calls
            cmd = args[0] if args else kwargs.get("args", [])
            if sftp_batch_lines(cmd) is not None:
                sftp_calls += 1
                # 第一次是批量上传，抛出异常；后续逐个回退成功
                if sftp_calls == 1:
                    raise RuntimeError("unexpected sftp error")
            return ok_result()

        with patch("subprocess.run", side_effect=mock_run_side_effect):
            success, fail = uploader.upload_files_batch(files)
            assert success == 1
            assert fail == 0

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

        mock_result = ok_result()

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

        mock_result = ok_result()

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

        mock_result = ok_result()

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

        mock_result = ok_result()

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

        mock_result = ok_result()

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


class TestUploadEngineBackendBranches:
    """上传引擎的后端无关分支"""

    def test_ssh_base_cmd_is_empty_for_local_backend(self):
        """非 SSH 后端不暴露 SSH 基础命令"""
        engine = UploadEngine(LocalBackend(None), "/photos")
        assert engine._ssh_base_cmd == []

    def test_exists_expression_quotes_path(self):
        """exists 表达式同时识别普通文件与符号链接"""
        expression = UploadEngine._exists_expression("/photos/a b.JPG")
        assert "-e" in expression
        assert "-L" in expression
        assert "'/photos/a b.JPG'" in expression

    def test_local_file_changed_detects_mtime(self, tmp_path):
        """mtime 变化被识别为源文件变化"""
        path = tmp_path / "a.JPG"
        path.write_bytes(b"data")
        stat = path.stat()
        item = UploadItem(
            local_path=path,
            remote_name="a.JPG",
            size=stat.st_size,
            expected_size=stat.st_size,
            expected_mtime_ns=stat.st_mtime_ns + 1,
        )
        assert UploadEngine._local_file_changed(item) is True

    def test_run_sftp_batch_delegates(self, tmp_path):
        """批量传输包装方法委托后端"""
        backend = MagicMock()
        sentinel = object()
        backend.run_sftp_batch.return_value = sentinel
        engine = UploadEngine(backend, "/photos")
        assert engine._run_sftp_batch(["put a b"], 10) is sentinel
        backend.run_sftp_batch.assert_called_once_with(["put a b"], 10)

    def test_batch_timeout_falls_back(self, tmp_path):
        """后端批量上传超时时逐文件回退"""
        backend = MagicMock()
        backend.upload_many.side_effect = uploader_module.subprocess.TimeoutExpired(
            "sftp", 10
        )
        engine = UploadEngine(backend, "/photos")
        item = UploadItem(tmp_path / "a.JPG", "a.JPG", 1)
        with patch.object(
            engine, "_upload_files_fallback_detailed", return_value=[]
        ) as fallback:
            assert engine.upload_files_batch_detailed([item]) == []
        fallback.assert_called_once()

    def test_batch_generic_error_falls_back(self, tmp_path):
        """后端批量上传异常时逐文件回退"""
        backend = MagicMock()
        backend.upload_many.side_effect = RuntimeError("boom")
        engine = UploadEngine(backend, "/photos")
        item = UploadItem(tmp_path / "a.JPG", "a.JPG", 1)
        with patch.object(
            engine, "_upload_files_fallback_detailed", return_value=[]
        ) as fallback:
            assert engine.upload_files_batch_detailed([item]) == []
        fallback.assert_called_once()
