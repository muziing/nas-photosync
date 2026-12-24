"""上传模块测试"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.target.sftp as remote_module
import nas_photosync.target.sftp as sftp_module
import nas_photosync.target.uploader as uploader_module
from nas_photosync.core.capture import ResolvedCapture
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.media.scanner import PhotoFile
from nas_photosync.target import TargetCapabilities
from nas_photosync.target.sftp import SSHBackend, SSHConfig
from nas_photosync.target.uploader import (
    BATCH_TIMEOUT_FLOOR_SECONDS,
    RenamePolicy,
    UploadEngine,
    UploadItem,
    UploadOutcome,
    UploadTimeouts,
    iter_conflict_candidates,
)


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


def make_ssh_uploader(
    tmp_path: Path, *, remote_path: str = "/vol1/photos", **kwargs
) -> UploadEngine:
    """创建测试上传器"""
    key_path = tmp_path / "test_key"
    key_path.write_text("fake_key")
    return UploadEngine(
        SSHBackend(
            SSHConfig(
                host="192.168.1.100",
                port=2222,
                username="testuser",
                key_path=str(key_path),
            )
        ),
        remote_path=remote_path,
        **kwargs,
    )


class TestUploader:
    """上传器测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """默认显式测试 POSIX 分支；Windows 测试自行覆盖为 True"""
        monkeypatch.setattr(remote_module, "IS_WINDOWS", False)

    @pytest.fixture
    def uploader(self, tmp_path):
        """创建上传器实例"""
        return make_ssh_uploader(tmp_path)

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
        cmd = uploader.backend.config.ssh_base_cmd()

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
            capture_local=datetime(2024, 6, 15, 14, 30, 0),
        )

        mock_result = ok_result()

        def rename_func(filename, mtime):
            return f"renamed_{filename}"

        # 提供解析后的拍摄时间
        photo_times = {
            id(photo): ResolvedCapture(
                captured_local=datetime(2024, 6, 15, 14, 30, 0),
                captured_at_utc=datetime(2024, 6, 15, 5, 30, 0, tzinfo=UTC),
                utc_offset_minutes=540,
                time_source="exif",
                offset_source="default",
            )
        }

        with patch("subprocess.run", return_value=mock_result):
            success, fail = uploader.upload_files(
                [photo], rename_func, photo_capture_times=photo_times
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

        # 提供从 mtime 解析出的拍摄时间
        photo_times = {
            id(photo): ResolvedCapture(
                captured_local=datetime(2024, 6, 15, 14, 30, 0),
                captured_at_utc=datetime(2024, 6, 15, 18, 30, 0, tzinfo=UTC),
                utc_offset_minutes=-240,
                time_source="mtime",
                offset_source="default",
            )
        }

        with patch("subprocess.run", return_value=mock_result):
            success, fail = uploader.upload_files(
                [photo], rename_func, photo_capture_times=photo_times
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
            capture_local=datetime(2024, 6, 15, 14, 30, 0),
        )

        mock_result = ok_result()

        def rename_func(filename, mtime):
            return f"renamed_{filename}"

        photo_times = {
            id(photo): ResolvedCapture(
                captured_local=datetime(2024, 6, 15, 14, 30, 0),
                captured_at_utc=datetime(2024, 6, 15, 13, 30, 0, tzinfo=UTC),
                utc_offset_minutes=60,
                time_source="exif",
                offset_source="default",
            )
        }

        with patch("subprocess.run", return_value=mock_result):
            success, fail = uploader.upload_files(
                [photo], rename_func, photo_capture_times=photo_times
            )
            assert success == 1
            assert fail == 0


class TestUploaderDetailedResults:
    """逐文件上传结果测试"""

    @pytest.fixture
    def uploader(self, tmp_path):
        return make_ssh_uploader(tmp_path)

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
            capture_local=datetime(2026, 12, 1, 17, 12, 30),
        )
        capture = ResolvedCapture(
            captured_local=datetime(2026, 12, 1, 17, 12, 30),
            captured_at_utc=datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC),
            utc_offset_minutes=480,
            time_source="exif",
            offset_source="exif_offset",
        )

        mock_result = ok_result()

        def rename_func(filename, photo_time):
            return f"renamed_{filename}"

        with patch("subprocess.run", return_value=mock_result):
            results = uploader.upload_files_detailed(
                [photo],
                rename_func,
                photo_capture_times={id(photo): capture},
            )

        assert len(results) == 1
        result = results[0]
        assert result.success is True
        assert result.remote_name == "renamed_DSC_0001.JPG"
        assert result.capture == capture
        assert result.capture.time_source == "exif"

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

        capture = ResolvedCapture(
            captured_local=datetime(2026, 12, 1, 8, 0, 0),
            captured_at_utc=datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC),
            utc_offset_minutes=480,
            time_source="mtime",
            offset_source="default",
        )
        with patch("subprocess.run", return_value=mock_result):
            results = uploader.upload_files_detailed(
                [photo],
                rename_func,
                photo_capture_times={id(photo): capture},
            )

        result = results[0]
        assert result.capture is not None
        assert result.capture.time_source == "mtime"


class TestUploadEngineBackendBranches:
    """上传引擎的后端无关分支"""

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

    def test_batch_timeout_falls_back(self, tmp_path):
        """后端批量上传超时时逐文件回退"""
        backend = MagicMock()
        backend.upload_many.side_effect = RuntimeError("batch timed out")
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


def make_uploader(
    tmp_path: Path, *, remote_path: str = "/test/path", **kwargs
) -> UploadEngine:
    """创建测试上传器"""
    key_path = tmp_path / "key"
    key_path.write_text("fake_key")
    return UploadEngine(
        SSHBackend(
            SSHConfig(
                host="test.host",
                port=22,
                username="testuser",
                key_path=str(key_path),
            )
        ),
        remote_path=remote_path,
        **kwargs,
    )


class TestUploaderEdgeCases:
    """上传器边缘情况测试"""

    def test_upload_file_with_special_characters(self, tmp_path):
        """测试上传包含特殊字符的文件名"""
        uploader = make_uploader(tmp_path)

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
        uploader = make_uploader(tmp_path)

        local_file = tmp_path / "test.JPG"
        local_file.write_bytes(b"data")

        with patch(
            "subprocess.run", side_effect=subprocess.TimeoutExpired("sftp", 300)
        ):
            result = uploader.upload_file(local_file, "test.JPG")
            assert result is False

    def test_upload_with_generic_exception(self, tmp_path):
        """测试通用异常"""
        uploader = make_uploader(tmp_path)

        local_file = tmp_path / "test.JPG"
        local_file.write_bytes(b"data")

        with patch("subprocess.run", side_effect=RuntimeError("unexpected error")):
            result = uploader.upload_file(local_file, "test.JPG")
            assert result is False

    def test_ensure_remote_dir_with_exception(self, tmp_path):
        """测试创建远程目录时异常"""
        uploader = make_uploader(tmp_path)

        with patch("subprocess.run", side_effect=RuntimeError("unexpected")):
            result = uploader._ensure_remote_dir("/test/dir")
            assert result is False

    def test_upload_files_empty_list(self, tmp_path):
        """测试上传空文件列表"""
        uploader = make_uploader(tmp_path)

        def rename_func(filename: str, mtime: float) -> str:
            return f"renamed_{filename}"

        success, fail = uploader.upload_files([], rename_func)
        assert success == 0
        assert fail == 0


class TestUploaderInternalBranches:
    """上传器内部辅助函数分支测试"""

    @pytest.fixture
    def uploader(self, tmp_path):
        return make_uploader(tmp_path)

    def test_check_known_host_delegates(self, uploader):
        """check_known_host 委托给 SSHConfig"""
        with patch(
            "nas_photosync.target.sftp.SSHConfig.check_known_host",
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
            ok, error = uploader.backend.upload_one_sftp(local, "/target/a.JPG", 300)

        assert ok is False
        assert error == "sftp crashed"

    def test_display_time_prefers_capture_local(self, uploader, tmp_path):
        """解析后的本地时间优先用于命名"""
        from datetime import datetime

        capture = ResolvedCapture(
            captured_local=datetime(2026, 12, 1, 17, 12, 30),
            captured_at_utc=datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC),
            utc_offset_minutes=480,
            time_source="exif",
            offset_source="exif_offset",
        )
        photo = PhotoFile(
            path=tmp_path / "a.JPG",
            filename="a.JPG",
            size=1,
            modification_time=1.0,
        )
        assert uploader._display_time(photo, capture) == datetime(
            2026, 12, 1, 17, 12, 30
        )


def _test_uploader_safety__make_uploader(
    tmp_path: Path, *, remote_path: str = "/photos", **kwargs
) -> UploadEngine:
    """创建测试上传器"""
    key_path = tmp_path / "key"
    key_path.write_text("fake_key")
    return UploadEngine(
        SSHBackend(
            SSHConfig(
                host="test.host",
                port=22,
                username="testuser",
                key_path=str(key_path),
            )
        ),
        remote_path=remote_path,
        **kwargs,
    )


def make_item(tmp_path: Path, **overrides) -> UploadItem:
    """创建测试上传项"""
    defaults = {
        "local_path": tmp_path / "DSC_0001.JPG",
        "remote_name": "20261201_171230_000_DSC_0001.JPG",
        "size": 100,
        "content_hash": "a" * 64,
    }
    defaults.update(overrides)
    return UploadItem(**defaults)


def result(stdout: str = "", returncode: int = 0, stderr: str = "") -> MagicMock:
    """构造远端命令结果"""
    mock = MagicMock()
    mock.returncode = returncode
    mock.stdout = stdout
    mock.stderr = stderr
    return mock


class TestConflictCandidates:
    """冲突候选名测试"""

    def test_canonical_only_without_hash(self):
        """没有内容哈希时只生成规范名"""
        assert list(iter_conflict_candidates("a.JPG", None)) == ["a.JPG"]

    def test_hash_suffix_and_counter(self):
        """候选顺序为规范名、hash8、计数器"""
        candidates = list(iter_conflict_candidates("a.JPG", "deadbeef" + "0" * 56))
        assert candidates[0] == "a.JPG"
        assert candidates[1] == "a__deadbeef.JPG"
        assert candidates[2] == "a__deadbeef_2.JPG"

    def test_limit(self):
        """候选数量受 limit 限制"""
        assert len(list(iter_conflict_candidates("a.JPG", "b" * 64, limit=3))) == 3

    def test_no_suffix_for_extensionless_name(self):
        """没有扩展名时也能生成候选名"""
        candidates = list(iter_conflict_candidates("README", "c" * 64))
        assert candidates[1] == "README__cccccccc"


class TestTryPlace:
    """原子不覆盖改名测试"""

    def test_new(self, tmp_path):
        """远端返回 NEW 表示改名成功"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result("NEW")):
            assert uploader._try_place_no_overwrite("/a.temp", "/a") == ("new", None)

    def test_exists(self, tmp_path):
        """远端返回 EXISTS 表示目标已存在"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result("EXISTS")):
            assert uploader._try_place_no_overwrite("/a.temp", "/a") == (
                "exists",
                None,
            )

    def test_unknown_output_is_error(self, tmp_path):
        """无法识别的输出按错误处理"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result("WHAT")):
            status, error = uploader._try_place_no_overwrite("/a.temp", "/a")
        assert status == "error"
        assert error is not None

    def test_empty_output_is_error(self, tmp_path):
        """空输出按错误处理"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result("")):
            status, error = uploader._try_place_no_overwrite("/a.temp", "/a")
        assert status == "error"
        assert error is not None

    def test_command_failure_returns_stderr(self, tmp_path):
        """传输级命令失败后探测失败，错误信息保留 stderr"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch(
            "subprocess.run",
            return_value=result(returncode=1, stderr="rename failed"),
        ):
            status, error = uploader._try_place_no_overwrite("/a.temp", "/a")
        assert status == "error"
        assert error is not None and "rename failed" in error

    def test_timeout_target_exists_temp_missing_is_new(self, tmp_path):
        """超时但目标存在、临时文件消失，按改名成功处理"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with (
            patch("subprocess.run", side_effect=subprocess.TimeoutExpired("ssh", 60)),
            patch.object(
                uploader.backend,
                "_probe_exists",
                side_effect=[True, False],
            ),
        ):
            assert uploader._try_place_no_overwrite("/a.temp", "/a") == ("new", None)

    def test_timeout_both_exist_is_exists(self, tmp_path):
        """超时且两个文件都存在，按目标已存在处理"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with (
            patch("subprocess.run", side_effect=subprocess.TimeoutExpired("ssh", 60)),
            patch.object(uploader.backend, "_probe_exists", side_effect=[True, True]),
        ):
            assert uploader._try_place_no_overwrite("/a.temp", "/a") == (
                "exists",
                None,
            )

    def test_timeout_neither_exists_is_error(self, tmp_path):
        """超时且两个文件都不存在，返回错误"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with (
            patch("subprocess.run", side_effect=subprocess.TimeoutExpired("ssh", 60)),
            patch.object(uploader.backend, "_probe_exists", side_effect=[False, False]),
        ):
            status, error = uploader._try_place_no_overwrite("/a.temp", "/a")
        assert status == "error"
        assert error is not None and "超时" in error

    def test_generic_exception_is_error(self, tmp_path):
        """非超时异常转换为错误结果"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch("subprocess.run", side_effect=RuntimeError("ssh crashed")):
            status, error = uploader._try_place_no_overwrite("/a.temp", "/a")
        assert status == "error"
        assert error == "ssh crashed"


class TestRenameRetry:
    """远端最终放置重试策略测试"""

    def test_retry_then_new_sleeps_and_passes_timeout(self, tmp_path):
        """retry 后按策略等待并再次尝试，成功返回 new"""
        uploader = _test_uploader_safety__make_uploader(
            tmp_path,
            rename_policy=RenamePolicy(
                timeout_sec=7.5,
                retries=1,
                retry_backoff_sec=0.5,
            ),
        )
        with (
            patch.object(
                uploader.backend,
                "place_no_overwrite",
                side_effect=[("retry", "timed out"), ("new", None)],
            ) as place,
            patch.object(uploader_module.time, "sleep") as sleep,
        ):
            status, error = uploader._try_place_no_overwrite("/a.temp", "/a")

        assert (status, error) == ("new", None)
        assert place.call_count == 2
        assert place.call_args.kwargs == {"timeout": 7.5}
        sleep.assert_called_once_with(0.5)

    def test_retry_exhausted_returns_error(self, tmp_path):
        """重试次数耗尽后返回包含尝试次数的错误"""
        uploader = _test_uploader_safety__make_uploader(
            tmp_path,
            rename_policy=RenamePolicy(
                timeout_sec=5.0,
                retries=2,
                retry_backoff_sec=0.0,
            ),
        )
        with (
            patch.object(
                uploader.backend,
                "place_no_overwrite",
                return_value=("retry", "timeout detail"),
            ) as place,
            patch.object(uploader_module.time, "sleep") as sleep,
        ):
            status, error = uploader._try_place_no_overwrite("/a.temp", "/a")

        assert status == "error"
        assert error is not None
        assert "已尝试 3 次" in error
        assert "timeout detail" in error
        assert place.call_count == 3
        sleep.assert_not_called()

    def test_non_retry_status_does_not_sleep(self, tmp_path):
        """exists 与明确 error 立即返回，不等待不重试"""
        uploader = _test_uploader_safety__make_uploader(
            tmp_path,
            rename_policy=RenamePolicy(timeout_sec=10.0, retries=3),
        )
        with (
            patch.object(
                uploader.backend,
                "place_no_overwrite",
                return_value=("exists", None),
            ) as place,
            patch.object(uploader_module.time, "sleep") as sleep,
        ):
            assert uploader._try_place_no_overwrite("/a.temp", "/a") == (
                "exists",
                None,
            )
        place.assert_called_once()
        sleep.assert_not_called()

        with patch.object(
            uploader.backend,
            "place_no_overwrite",
            return_value=("error", "denied"),
        ) as place:
            assert uploader._try_place_no_overwrite("/a.temp", "/a") == (
                "error",
                "denied",
            )
        place.assert_called_once()

    def test_retry_then_exists_reuses_conflict_content(self, tmp_path):
        """retry 后探测为 exists 时仍走完整哈希冲突复用"""
        uploader = _test_uploader_safety__make_uploader(
            tmp_path,
            rename_policy=RenamePolicy(
                timeout_sec=10.0,
                retries=1,
                retry_backoff_sec=0.0,
            ),
        )
        item = make_item(tmp_path)
        with (
            patch.object(uploader, "_verify_temp", return_value=(True, "size", None)),
            patch.object(
                uploader.backend,
                "place_no_overwrite",
                side_effect=[("retry", "timeout"), ("exists", None)],
            ) as place,
            patch.object(uploader, "_same_content", return_value=True),
        ):
            outcome = uploader._finalize_item(item, "/photos/.temp/a")

        assert outcome.success is True
        assert outcome.existing is True
        assert outcome.verification == "hash"
        assert place.call_count == 2

    def test_max_attempts_never_below_one(self):
        """负 retries 也至少尝试一次"""
        assert RenamePolicy(retries=-5).max_attempts == 1
        assert RenamePolicy(retries=0).max_attempts == 1
        assert RenamePolicy(retries=2).max_attempts == 3

    def test_retry_without_error_detail_uses_fallback(self, tmp_path):
        """retry 未附带错误详情时使用兜底文案"""
        uploader = _test_uploader_safety__make_uploader(
            tmp_path,
            rename_policy=RenamePolicy(retries=0),
        )
        with patch.object(
            uploader.backend,
            "place_no_overwrite",
            return_value=("retry", None),
        ):
            status, error = uploader._try_place_no_overwrite("/a.temp", "/a")
        assert status == "error"
        assert error is not None and "未知错误" in error


class TestFinalizeItem:
    """临时文件落到最终路径测试"""

    def test_canonical_name_new(self, tmp_path):
        """规范名可用时直接使用，并传入完整最终路径"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path)
        with patch.object(
            uploader,
            "_try_place_no_overwrite",
            return_value=("new", None),
        ) as place:
            outcome = uploader._finalize_item(item, "/photos/.temp/a")

        assert outcome.success is True
        assert outcome.remote_name == item.remote_name
        assert outcome.verified is True
        assert outcome.verification == "none"
        place.assert_called_once_with(
            "/photos/.temp/a",
            f"/photos/{item.remote_name}",
        )

    def test_local_file_changed_before_finalize_fails(self, tmp_path):
        """本地文件在上传期间变化时拒绝放置最终文件"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        local = tmp_path / "DSC_0001.JPG"
        local.write_bytes(b"original")
        stat = local.stat()
        item = make_item(
            tmp_path,
            local_path=local,
            size=stat.st_size,
            expected_size=stat.st_size,
            expected_mtime_ns=stat.st_mtime_ns,
        )
        local.write_bytes(b"changed")

        with patch.object(uploader, "_verify_temp") as verify:
            outcome = uploader._finalize_item(item, "/photos/.temp/a")

        assert outcome.success is False
        assert outcome.error == "Local file changed during upload"
        verify.assert_not_called()

    def test_local_file_changed_when_missing(self, tmp_path):
        """本地文件消失时按变化处理"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(
            tmp_path,
            local_path=tmp_path / "missing.JPG",
            expected_size=1,
            expected_mtime_ns=1,
        )

        assert uploader._local_file_changed(item) is True

    def test_existing_same_size_is_reused(self, tmp_path):
        """目标存在且哈希一致时复用，不覆盖"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path)
        with (
            patch.object(
                uploader,
                "_try_place_no_overwrite",
                return_value=("exists", None),
            ),
            patch.object(uploader, "_remote_size", return_value=item.size),
            patch.object(
                uploader,
                "_remote_sha256",
                return_value=item.content_hash,
            ),
            patch.object(uploader, "_discard_temp") as discard,
        ):
            outcome = uploader._finalize_item(item, "/photos/.temp/a")

        assert outcome.success is True
        assert outcome.existing is True
        assert outcome.verification == "hash"
        assert outcome.remote_name == item.remote_name
        discard.assert_called_once()

    def test_existing_different_content_uses_hash_suffix(self, tmp_path):
        """目标存在但大小不同时使用哈希后缀"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path)
        expected = "20261201_171230_000_DSC_0001__" + item.content_hash[:8] + ".JPG"
        with (
            patch.object(
                uploader,
                "_try_place_no_overwrite",
                side_effect=[("exists", None), ("new", None)],
            ),
            patch.object(uploader, "_remote_size", return_value=item.size + 1),
        ):
            outcome = uploader._finalize_item(item, "/photos/.temp/a")

        assert outcome.success is True
        assert outcome.remote_name == expected

    def test_existing_same_size_different_hash_uses_suffix(self, tmp_path):
        """目标大小相同但哈希不同时不得复用"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path)
        expected = "20261201_171230_000_DSC_0001__" + item.content_hash[:8] + ".JPG"
        with (
            patch.object(
                uploader,
                "_try_place_no_overwrite",
                side_effect=[("exists", None), ("new", None)],
            ),
            patch.object(uploader, "_remote_size", return_value=item.size),
            patch.object(uploader, "_remote_sha256", return_value="b" * 64),
        ):
            outcome = uploader._finalize_item(item, "/photos/.temp/a")

        assert outcome.success is True
        assert outcome.existing is False
        assert outcome.remote_name == expected

    def test_multiple_candidates_collision(self, tmp_path, monkeypatch):
        """规范名和哈希后缀都冲突时继续使用计数器"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path)
        monkeypatch.setattr(
            uploader_module,
            "iter_conflict_candidates",
            lambda name, content_hash: iter(["a.JPG", "a__hash.JPG", "a__hash_2.JPG"]),
        )
        with (
            patch.object(
                uploader,
                "_try_place_no_overwrite",
                side_effect=[("exists", None), ("exists", None), ("new", None)],
            ),
            patch.object(uploader, "_remote_size", return_value=item.size + 1),
        ):
            outcome = uploader._finalize_item(item, "/photos/.temp/a")

        assert outcome.success is True
        assert outcome.remote_name == "a__hash_2.JPG"

    def test_existing_without_hash_fails_safe(self, tmp_path):
        """目标已存在且没有内容哈希时拒绝复用或覆盖"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path, content_hash=None)
        with patch.object(
            uploader,
            "_try_place_no_overwrite",
            return_value=("exists", None),
        ):
            outcome = uploader._finalize_item(item, "/photos/.temp/a")

        assert outcome.success is False
        assert outcome.error is not None
        assert "缺少内容哈希" in outcome.error

    def test_all_candidates_taken_fails(self, tmp_path, monkeypatch):
        """候选名全部被占用时返回失败"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path)
        monkeypatch.setattr(
            uploader_module,
            "iter_conflict_candidates",
            lambda name, content_hash: iter(["a.JPG", "b.JPG"]),
        )
        with (
            patch.object(
                uploader,
                "_try_place_no_overwrite",
                return_value=("exists", None),
            ),
            patch.object(uploader, "_remote_size", return_value=item.size + 1),
        ):
            outcome = uploader._finalize_item(item, "/photos/.temp/a")

        assert outcome.success is False
        assert outcome.error is not None
        assert "没有可用" in outcome.error

    def test_place_error_returns_failure(self, tmp_path):
        """改名错误直接返回失败"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path)
        with patch.object(
            uploader,
            "_try_place_no_overwrite",
            return_value=("error", "rename failed"),
        ):
            outcome = uploader._finalize_item(item, "/photos/.temp/a")

        assert outcome.success is False
        assert outcome.error == "rename failed"


class TestRunRemoteScript:
    """远端脚本执行测试"""

    def test_success_returns_stdout(self, tmp_path):
        """成功时返回标准输出"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result("output")):
            assert uploader.backend.run_script("echo output", 10) == "output"

    def test_empty_stdout_returns_empty_string(self, tmp_path):
        """空输出返回空字符串"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result("")):
            assert uploader.backend.run_script("true", 10) == ""

    def test_nonzero_returncode_returns_none(self, tmp_path):
        """命令失败返回 None"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch(
            "subprocess.run",
            return_value=result(returncode=1, stderr="failed"),
        ):
            assert uploader.backend.run_script("false", 10) is None

    def test_timeout_returns_none(self, tmp_path):
        """超时返回 None"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("ssh", 10)):
            assert uploader.backend.run_script("sleep", 10) is None

    def test_oserror_returns_none(self, tmp_path):
        """无法执行返回 None"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch("subprocess.run", side_effect=OSError("no ssh")):
            assert uploader.backend.run_script("true", 10) is None


class TestVerificationPolicy:
    """校验模式与超时策略测试"""

    def test_should_hash_only_in_sample_mode(self, tmp_path):
        """只有 sample 模式才使用抽样判断"""
        uploader = _test_uploader_safety__make_uploader(tmp_path, verify_mode="hash")
        assert uploader._should_hash(make_item(tmp_path)) is False

    def test_sample_without_hash_is_skipped(self, tmp_path):
        """sample 模式下缺少哈希时不抽样"""
        uploader = _test_uploader_safety__make_uploader(tmp_path, verify_mode="sample")
        assert uploader._should_hash(make_item(tmp_path, content_hash=None)) is False

    def test_sample_zero_percent(self, tmp_path):
        """抽样比例为 0 时不哈希"""
        uploader = _test_uploader_safety__make_uploader(
            tmp_path, verify_mode="sample", verify_sample_percent=0
        )
        assert uploader._should_hash(make_item(tmp_path)) is False

    def test_sample_full_percent(self, tmp_path):
        """抽样比例为 100 时全部哈希"""
        uploader = _test_uploader_safety__make_uploader(
            tmp_path, verify_mode="sample", verify_sample_percent=100
        )
        assert uploader._should_hash(make_item(tmp_path)) is True

    def test_verification_timeout_size_only(self, tmp_path):
        """只比较大小时使用固定的短超时"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        assert (
            uploader._verification_timeout(make_item(tmp_path), False)
            == uploader_module.REMOTE_QUERY_TIMEOUT_SECONDS
        )

    def test_verification_timeout_has_minimum(self, tmp_path):
        """哈希校验超时不低于下限"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        assert (
            uploader._verification_timeout(make_item(tmp_path, size=0), True)
            == uploader_module.VERIFY_MIN_TIMEOUT_SECONDS
        )

    def test_verification_timeout_has_maximum(self, tmp_path):
        """哈希校验超时不超过上限"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        huge = uploader_module.VERIFY_BYTES_PER_SECOND * 4000
        assert (
            uploader._verification_timeout(make_item(tmp_path, size=huge), True)
            == uploader_module.VERIFY_MAX_TIMEOUT_SECONDS
        )


class TestVerifyTemp:
    """临时文件上传后校验测试"""

    def test_off_mode_passes_without_query(self, tmp_path):
        """off 模式不访问远端"""
        uploader = _test_uploader_safety__make_uploader(tmp_path, verify_mode="off")
        with patch.object(uploader, "_remote_size") as size:
            assert uploader._verify_temp(make_item(tmp_path), "/a") == (
                True,
                "none",
                None,
            )
        size.assert_not_called()

    def test_size_mode_passes(self, tmp_path):
        """大小一致时 size 校验通过"""
        uploader = _test_uploader_safety__make_uploader(tmp_path, verify_mode="size")
        with patch.object(uploader, "_remote_size", return_value=100):
            assert uploader._verify_temp(make_item(tmp_path), "/a") == (
                True,
                "size",
                None,
            )

    def test_size_mode_mismatch(self, tmp_path):
        """大小不符时失败"""
        uploader = _test_uploader_safety__make_uploader(tmp_path, verify_mode="size")
        with patch.object(uploader, "_remote_size", return_value=99):
            ok, kind, error = uploader._verify_temp(make_item(tmp_path), "/a")
        assert ok is False
        assert kind == "none"
        assert error is not None and "大小不符" in error

    def test_size_unavailable(self, tmp_path):
        """无法读取大小时失败"""
        uploader = _test_uploader_safety__make_uploader(tmp_path, verify_mode="size")
        with patch.object(uploader, "_remote_size", return_value=None):
            ok, _, error = uploader._verify_temp(make_item(tmp_path), "/a")
        assert ok is False
        assert error is not None

    def test_hash_mode_passes(self, tmp_path):
        """哈希一致时通过"""
        uploader = _test_uploader_safety__make_uploader(tmp_path, verify_mode="hash")
        item = make_item(tmp_path)
        with (
            patch.object(uploader, "_remote_size", return_value=item.size),
            patch.object(uploader, "_remote_sha256", return_value=item.content_hash),
        ):
            assert uploader._verify_temp(item, "/a") == (True, "hash", None)

    def test_hash_mode_mismatch(self, tmp_path):
        """哈希不符时失败"""
        uploader = _test_uploader_safety__make_uploader(tmp_path, verify_mode="hash")
        item = make_item(tmp_path)
        with (
            patch.object(uploader, "_remote_size", return_value=item.size),
            patch.object(uploader, "_remote_sha256", return_value="b" * 64),
        ):
            ok, _, error = uploader._verify_temp(item, "/a")
        assert ok is False
        assert error is not None and "哈希不符" in error

    def test_hash_mode_unavailable(self, tmp_path):
        """无法计算哈希时失败"""
        uploader = _test_uploader_safety__make_uploader(tmp_path, verify_mode="hash")
        item = make_item(tmp_path)
        with (
            patch.object(uploader, "_remote_size", return_value=item.size),
            patch.object(uploader, "_remote_sha256", return_value=None),
        ):
            ok, _, error = uploader._verify_temp(item, "/a")
        assert ok is False
        assert error is not None

    def test_hash_mode_without_content_hash(self, tmp_path):
        """缺少内容哈希时拒绝哈希校验"""
        uploader = _test_uploader_safety__make_uploader(tmp_path, verify_mode="hash")
        item = make_item(tmp_path, content_hash=None)
        with patch.object(uploader, "_remote_size", return_value=item.size):
            ok, _, error = uploader._verify_temp(item, "/a")
        assert ok is False
        assert error is not None and "缺少内容哈希" in error

    def test_sample_not_selected_uses_size(self, tmp_path):
        """sample 未抽中时只比较大小"""
        uploader = _test_uploader_safety__make_uploader(
            tmp_path, verify_mode="sample", verify_sample_percent=0
        )
        item = make_item(tmp_path)
        with patch.object(uploader, "_remote_size", return_value=item.size):
            assert uploader._verify_temp(item, "/a") == (True, "size", None)

    def test_sample_selected_uses_hash(self, tmp_path):
        """sample 抽中时执行哈希校验"""
        uploader = _test_uploader_safety__make_uploader(
            tmp_path, verify_mode="sample", verify_sample_percent=100
        )
        item = make_item(tmp_path)
        with (
            patch.object(uploader, "_remote_size", return_value=item.size),
            patch.object(uploader, "_remote_sha256", return_value=item.content_hash),
        ):
            assert uploader._verify_temp(item, "/a") == (True, "hash", None)

    def test_finalize_propagates_verification_failure(self, tmp_path):
        """校验失败时不执行改名"""
        uploader = _test_uploader_safety__make_uploader(tmp_path, verify_mode="size")
        item = make_item(tmp_path)
        with (
            patch.object(uploader, "_remote_size", return_value=item.size + 1),
            patch.object(uploader, "_try_place_no_overwrite") as place,
        ):
            outcome = uploader._finalize_item(item, "/a")
        assert outcome.success is False
        assert outcome.verified is False
        place.assert_not_called()


class TestSameContent:
    """已有文件内容比较测试"""

    def test_size_match_without_hash(self, tmp_path):
        """只比较大小且一致"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path)
        with patch.object(uploader, "_remote_size", return_value=item.size):
            assert uploader._same_content("/a", item, "size") is True

    def test_size_mismatch(self, tmp_path):
        """大小不一致"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path)
        with patch.object(uploader, "_remote_size", return_value=item.size + 1):
            assert uploader._same_content("/a", item, "size") is False

    def test_size_unavailable(self, tmp_path):
        """无法读取大小时视为不一致"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path)
        with patch.object(uploader, "_remote_size", return_value=None):
            assert uploader._same_content("/a", item, "size") is False

    def test_hash_match(self, tmp_path):
        """哈希一致"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path)
        with (
            patch.object(uploader, "_remote_size", return_value=item.size),
            patch.object(uploader, "_remote_sha256", return_value=item.content_hash),
        ):
            assert uploader._same_content("/a", item, "hash") is True

    def test_hash_mismatch(self, tmp_path):
        """哈希不一致"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path)
        with (
            patch.object(uploader, "_remote_size", return_value=item.size),
            patch.object(uploader, "_remote_sha256", return_value="b" * 64),
        ):
            assert uploader._same_content("/a", item, "hash") is False

    def test_hash_without_content_hash(self, tmp_path):
        """缺少内容哈希时不能按哈希复用"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path, content_hash=None)
        with patch.object(uploader, "_remote_size", return_value=item.size):
            assert uploader._same_content("/a", item, "hash") is False


@pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="需要本地 POSIX bash 验证远端 shell 脚本语义",
)
class TestLocalShellScript:
    """用本地 bash 执行真实远端脚本，验证命令语义"""

    def make_local_uploader(self, tmp_path):
        """把 ssh 基础命令替换成本地 bash"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        uploader.backend._ssh_base_cmd_override = ["bash", "-c"]
        return uploader

    def test_no_overwrite_creates_new_file(self, tmp_path):
        """目标不存在时原子创建，临时文件被删除"""
        uploader = self.make_local_uploader(tmp_path)
        temp = tmp_path / ".temp" / "a.JPG"
        temp.parent.mkdir()
        temp.write_bytes(b"payload")
        final = tmp_path / "a.JPG"

        status, error = uploader._try_place_no_overwrite(str(temp), str(final))

        assert status == "new"
        assert error is None
        assert final.read_bytes() == b"payload"
        assert not temp.exists()

    def test_no_overwrite_refuses_existing_file(self, tmp_path):
        """目标存在时返回 exists，且不修改目标内容"""
        uploader = self.make_local_uploader(tmp_path)
        temp = tmp_path / ".temp" / "a.JPG"
        temp.parent.mkdir()
        temp.write_bytes(b"new")
        final = tmp_path / "a.JPG"
        final.write_bytes(b"old")

        status, error = uploader._try_place_no_overwrite(str(temp), str(final))

        assert status == "exists"
        assert error is None
        assert final.read_bytes() == b"old"
        assert temp.exists()

    def test_remote_size_reads_real_file(self, tmp_path):
        """远端大小脚本能读取真实文件"""
        uploader = self.make_local_uploader(tmp_path)
        target = tmp_path / "a.JPG"
        target.write_bytes(b"abc")

        assert uploader._remote_size(str(target)) == 3

    def test_remote_size_missing_file(self, tmp_path):
        """文件不存在时返回 None"""
        uploader = self.make_local_uploader(tmp_path)
        assert uploader._remote_size(str(tmp_path / "missing")) is None

    def test_remote_sha256_reads_real_file(self, tmp_path):
        """远端哈希脚本与 Python hashlib 结果一致"""
        import hashlib

        uploader = self.make_local_uploader(tmp_path)
        target = tmp_path / "a.JPG"
        target.write_bytes(b"payload")
        expected = hashlib.sha256(b"payload").hexdigest()

        assert uploader._remote_sha256(str(target)) == expected

    def test_remote_sha256_missing_file(self, tmp_path):
        """文件不存在时返回 None"""
        uploader = self.make_local_uploader(tmp_path)
        assert uploader._remote_sha256(str(tmp_path / "missing")) is None


class TestRemoteQueries:
    """远端大小、哈希与同步命令测试"""

    def test_remote_size_parses_output(self, tmp_path):
        """解析 stat/wc 输出"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value="123\n"):
            assert uploader._remote_size("/a") == 123

    def test_remote_size_invalid_output(self, tmp_path):
        """无法解析时返回 None"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value="noise"):
            assert uploader._remote_size("/a") is None
        with patch.object(uploader.backend, "run_script", return_value=None):
            assert uploader._remote_size("/a") is None

    def test_remote_sha256_nul_separated(self, tmp_path):
        """解析 sha256sum -z 输出"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        digest = "a" * 64
        with patch.object(
            uploader.backend,
            "run_script",
            return_value=f"{digest}\0/a\0",
        ):
            assert uploader._remote_sha256("/a") == digest

    def test_remote_sha256_newline_separated(self, tmp_path):
        """兼容换行分隔的 sha256sum 输出"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        digest = "b" * 64
        with patch.object(
            uploader.backend,
            "run_script",
            return_value=f"{digest}  /a\n",
        ):
            assert uploader._remote_sha256("/a") == digest

    def test_remote_sha256_skips_empty_entries(self, tmp_path):
        """跳过 NUL 分隔产生的空条目"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        digest = "d" * 64
        with patch.object(
            uploader.backend,
            "run_script",
            return_value=f"\0{digest}\0/a\0",
        ):
            assert uploader._remote_sha256("/a") == digest

    def test_remote_sha256_invalid_output(self, tmp_path):
        """输出中没有合法摘要时返回 None"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value="noise\n"):
            assert uploader._remote_sha256("/a") is None
        with patch.object(uploader.backend, "run_script", return_value=None):
            assert uploader._remote_sha256("/a") is None

    def test_remote_sync_skipped_when_off(self, tmp_path):
        """配置为 off 时不执行远端 sync"""
        uploader = _test_uploader_safety__make_uploader(tmp_path, remote_fsync="off")
        with patch.object(uploader.backend, "run_sync") as run_sync:
            uploader._remote_sync_paths(["/a"])
        run_sync.assert_not_called()

    def test_remote_sync_skipped_when_unsupported(self, tmp_path):
        """探测失败后本次运行不再尝试"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        uploader.backend.remote_sync_available = False
        with patch.object(uploader.backend, "run_sync") as run_sync:
            uploader._remote_sync_paths(["/a"])
        run_sync.assert_not_called()

    def test_remote_sync_chunks_long_paths(self, tmp_path):
        """路径较长时分块执行"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_sync") as run_sync:
            uploader._remote_sync_paths(["/a" * 20000, "/b" * 20000])
        assert run_sync.call_count == 2

    def test_run_remote_sync_failure_disables(self, tmp_path):
        """远端不支持 sync -f 时禁用后续尝试"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result(returncode=1, stderr="bad")):
            uploader.backend.run_sync(["/a"])
        assert uploader.backend.remote_sync_available is False

    def test_run_remote_sync_exception_disables(self, tmp_path):
        """远端 sync 异常时禁用后续尝试"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch("subprocess.run", side_effect=OSError("boom")):
            uploader.backend.run_sync(["/a"])
        assert uploader.backend.remote_sync_available is False

    def test_run_remote_sync_success(self, tmp_path):
        """远端 sync 成功时记录可用"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result()):
            uploader.backend.run_sync(["/a"])
        assert uploader.backend.remote_sync_available is True

    def test_discard_temp_handles_exception(self, tmp_path):
        """删除临时文件失败不抛出异常"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch("subprocess.run", side_effect=OSError("boom")):
            uploader._discard_temp("/a.temp")


class TestAtomicRequirement:
    """原子不覆盖能力与 require_atomic_rename 校验测试"""

    @staticmethod
    def make_backend(*, atomic_no_overwrite: bool = False) -> MagicMock:
        """构造具有指定原子不覆盖能力的后端替身"""
        backend = MagicMock()
        backend.capabilities = TargetCapabilities(
            atomic_no_overwrite=atomic_no_overwrite,
        )
        backend.upload_many.return_value = (True, None)
        backend.remote_size.return_value = 100
        backend.place_no_overwrite.return_value = ("new", None)
        return backend

    def test_rejects_batch_without_atomic_capability(self, tmp_path):
        """强制要求但后端能力缺失时批量上传直接拒绝且不写入目标"""
        local_path = tmp_path / "a.JPG"
        local_path.write_bytes(b"x" * 100)
        backend = self.make_backend()
        engine = UploadEngine(backend, "/photos", verify_mode="size")
        item = UploadItem(
            local_path=local_path,
            remote_name="a.JPG",
            size=100,
            content_hash="a" * 64,
        )

        outcomes = engine.upload_files_batch_detailed([item])

        assert len(outcomes) == 1
        assert outcomes[0].success is False
        assert outcomes[0].error is not None
        assert "atomic no-overwrite" in outcomes[0].error
        backend.ensure_dir.assert_not_called()
        backend.upload_many.assert_not_called()
        backend.place_no_overwrite.assert_not_called()

    def test_rejects_single_file_without_atomic_capability(self, tmp_path):
        """强制要求但后端能力缺失时单文件上传直接拒绝"""
        local_path = tmp_path / "a.JPG"
        local_path.write_bytes(b"x" * 100)
        backend = self.make_backend()
        engine = UploadEngine(backend, "/photos", verify_mode="size")

        ok, error = engine._upload_one(local_path, "a.JPG")

        assert ok is False
        assert error is not None
        assert "atomic no-overwrite" in error
        backend.ensure_dir.assert_not_called()
        backend.upload.assert_not_called()
        backend.place_no_overwrite.assert_not_called()

    def test_allows_degrade_with_warning_when_not_required(self, tmp_path, caplog):
        """require_atomic_rename 为 false 时允许降级并只告警一次"""
        local_path = tmp_path / "a.JPG"
        local_path.write_bytes(b"x" * 100)
        backend = self.make_backend()
        engine = UploadEngine(
            backend,
            "/photos",
            verify_mode="size",
            require_atomic_rename=False,
        )
        item = UploadItem(
            local_path=local_path,
            remote_name="a.JPG",
            size=100,
            content_hash="a" * 64,
        )

        with caplog.at_level("WARNING"):
            outcomes = engine.upload_files_batch_detailed([item])
            assert engine.check_atomic_requirement() is True

        assert outcomes[0].success is True
        assert backend.upload_many.called
        warnings = [
            record
            for record in caplog.records
            if "require_atomic_rename is false" in record.getMessage()
        ]
        assert len(warnings) == 1


class TestTargetWritable:
    """NAS 目标目录可写性检查测试"""

    def test_target_writable(self, tmp_path):
        """远端返回 WRITABLE 时报告可写"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value="WRITABLE\n"):
            assert uploader.check_target_writable() == "writable"

    def test_target_unwritable(self, tmp_path):
        """远端返回 UNWRITABLE 时报告不可写"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value="UNWRITABLE\n"):
            assert uploader.check_target_writable() == "unwritable"

    def test_target_unknown_on_command_failure(self, tmp_path):
        """远端命令失败时返回 unknown"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value=None):
            assert uploader.check_target_writable() == "unknown"

    def test_target_unknown_on_empty_output(self, tmp_path):
        """远端没有输出时返回 unknown"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value="\n"):
            assert uploader.check_target_writable() == "unknown"

    def test_target_unknown_on_unexpected_output(self, tmp_path):
        """远端输出无法识别时返回 unknown"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value="WHAT\n"):
            assert uploader.check_target_writable() == "unknown"

    def test_check_uses_nearest_existing_ancestor(self, tmp_path):
        """目标目录多级缺失时检查最近已存在祖先目录"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(
            uploader.backend, "run_script", return_value="WRITABLE\n"
        ) as run:
            assert uploader.check_target_writable() == "writable"
        script = run.call_args.args[0]
        assert "/photos" in script
        assert "dirname" in script

    def _run_script_with_sh(self, script: str, timeout: int = 60) -> str | None:
        """在本地用 sh 执行远端脚本，验证脚本真实语义"""
        completed = subprocess.run(
            ["sh", "-c", script],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return completed.stdout or None

    @pytest.mark.skipif(sys.platform == "win32", reason="依赖 POSIX shell 语义")
    def test_script_allows_deep_missing_path(self, tmp_path):
        """多级目录都不存在但最近祖先可写时报告可写"""
        base = tmp_path / "base"
        base.mkdir()
        (tmp_path / "key").write_text("fake_key")
        uploader = _test_uploader_safety__make_uploader(
            tmp_path, remote_path=str(base / "a" / "b" / "photos")
        )
        with patch.object(
            uploader.backend, "run_script", side_effect=self._run_script_with_sh
        ):
            assert uploader.check_target_writable() == "writable"

    @pytest.mark.skipif(sys.platform == "win32", reason="依赖 POSIX shell 语义")
    def test_script_reports_unwritable_ancestor(self, tmp_path):
        """最近已存在祖先不可写时报告不可写"""
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            pytest.skip("root 可绕过目录权限检查")
        base = tmp_path / "base"
        base.mkdir()
        read_only = base / "readonly"
        read_only.mkdir()
        read_only.chmod(0o555)
        try:
            (tmp_path / "key").write_text("fake_key")
            uploader = _test_uploader_safety__make_uploader(
                tmp_path, remote_path=str(read_only / "a" / "photos")
            )
            with patch.object(
                uploader.backend, "run_script", side_effect=self._run_script_with_sh
            ):
                assert uploader.check_target_writable() == "unwritable"
        finally:
            read_only.chmod(0o755)


class TestMonthlyLayout:
    """月度目录布局下的上传路径测试"""

    def test_temp_name_is_flat_for_monthly_path(self, tmp_path):
        """临时文件名不包含月份目录"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        assert (
            uploader.temp_name("2026-12/20261201_171230_000_DSC_0001.JPG")
            == "20261201_171230_000_DSC_0001.JPG"
        )

    def test_temp_name_isolated_by_host_and_run(self, tmp_path):
        """配置主机标识后临时文件名带主机和运行前缀"""
        uploader = _test_uploader_safety__make_uploader(
            tmp_path, host_id="host-a", run_id="deadbeef"
        )
        assert uploader.temp_name("2026-12/a.JPG") == "host-a-deadbeef-a.JPG"

    def test_invalid_host_id_is_rejected(self, tmp_path):
        """临时文件前缀拒绝含路径穿越或非法字符的 host_id"""
        with pytest.raises(ValueError, match="host_id"):
            _test_uploader_safety__make_uploader(
                tmp_path, host_id="../evil", run_id="deadbeef"
            )
        with pytest.raises(ValueError, match="host_id"):
            _test_uploader_safety__make_uploader(
                tmp_path, host_id="bad host", run_id="deadbeef"
            )

    def test_invalid_run_id_is_rejected(self, tmp_path):
        """显式 run_id 同样拒绝路径穿越或非法字符"""
        with pytest.raises(ValueError, match="run_id"):
            _test_uploader_safety__make_uploader(
                tmp_path, host_id="host-a", run_id="../evil"
            )
        with pytest.raises(ValueError, match="run_id"):
            _test_uploader_safety__make_uploader(
                tmp_path, host_id="host-a", run_id="bad/run"
            )
        with pytest.raises(ValueError, match="run_id"):
            _test_uploader_safety__make_uploader(tmp_path, host_id="host-a", run_id=".")

    def test_temp_name_hashes_long_basename(self, tmp_path):
        """超长 basename 使用哈希截断，避免超过文件名限制"""
        uploader = _test_uploader_safety__make_uploader(
            tmp_path, host_id="host-a", run_id="deadbeef"
        )
        name = uploader.temp_name("x" * 300 + ".JPG")
        assert len(name) <= 200
        assert name.startswith("host-a-deadbeef-")
        assert name.endswith(".JPG")

    def test_ensure_final_dir_creates_month_directory(self, tmp_path):
        """monthly 布局创建 YYYY-MM 目录"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(uploader, "_ensure_remote_dir", return_value=True) as ensure:
            assert uploader._ensure_final_dir("2026-12/a.JPG") is True
        ensure.assert_called_once_with("/photos/2026-12")

    def test_ensure_final_dir_skips_flat_root(self, tmp_path):
        """flat 布局不需要额外创建目录"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(uploader, "_ensure_remote_dir") as ensure:
            assert uploader._ensure_final_dir("a.JPG") is True
        ensure.assert_not_called()

    def test_existing_monthly_target_checks_full_path(self, tmp_path):
        """冲突复用必须用完整远端路径查询大小和哈希"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path, remote_name="2026-12/a.JPG")
        with (
            patch.object(
                uploader,
                "_try_place_no_overwrite",
                return_value=("exists", None),
            ),
            patch.object(uploader, "_remote_size", return_value=item.size) as size,
            patch.object(
                uploader,
                "_remote_sha256",
                return_value=item.content_hash,
            ) as sha,
            patch.object(uploader, "_discard_temp"),
        ):
            outcome = uploader._finalize_item(item, "/photos/.temp/a.JPG")

        assert outcome.success is True
        assert outcome.existing is True
        size.assert_called_once_with("/photos/2026-12/a.JPG")
        sha.assert_called_once()
        assert sha.call_args.args[0] == "/photos/2026-12/a.JPG"

    def test_batch_creates_month_dirs_and_flattens_temp(self, tmp_path):
        """批量上传为每个月份创建目录，临时文件保持扁平"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        first = tmp_path / "a.JPG"
        second = tmp_path / "b.JPG"
        first.write_bytes(b"a")
        second.write_bytes(b"bb")
        items = [
            UploadItem(first, "2026-12/a.JPG", 1, "a" * 64),
            UploadItem(second, "2027-01/b.JPG", 2, "b" * 64),
        ]
        with (
            patch.object(uploader, "_ensure_remote_dir") as ensure,
            patch.object(
                uploader.backend, "run_sftp_batch", return_value=result()
            ) as sftp,
            patch.object(uploader, "_remote_sync_paths"),
            patch.object(
                uploader, "_finalize_item", return_value=MagicMock(success=True)
            ),
        ):
            outcomes = uploader.upload_files_batch_detailed(items)

        assert len(outcomes) == 2
        ensured = [call.args[0] for call in ensure.call_args_list]
        assert "/photos" in ensured
        assert "/photos/.temp" in ensured
        assert "/photos/2026-12" in ensured
        assert "/photos/2027-01" in ensured
        commands = sftp.call_args.args[0]
        assert '"/photos/.temp/a.JPG"' in commands[0]
        assert '"/photos/.temp/b.JPG"' in commands[1]
        assert "2026-12" not in commands[0].split(" ")[-1]

    def test_single_upload_fails_when_month_dir_cannot_be_created(self, tmp_path):
        """月份目录创建失败时不上传临时文件"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path, remote_name="2026-12/a.JPG")
        with (
            patch.object(
                uploader,
                "_ensure_remote_dir",
                side_effect=[True, True, False],
            ),
            patch.object(uploader, "_upload_to_temp") as upload_temp,
        ):
            outcome = uploader._upload_one_item(item)

        assert outcome.success is False
        assert outcome.error == "无法创建远端目标目录"
        upload_temp.assert_not_called()


class TestBatchSafety:
    """批量上传安全路径测试"""

    def test_batch_uses_upload_items(self, tmp_path):
        """批量上传把元组转换为 UploadItem 并保留顺序"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        first = tmp_path / "a.JPG"
        second = tmp_path / "b.JPG"
        first.write_bytes(b"a")
        second.write_bytes(b"bb")

        items = uploader._coerce_items([(first, "a.JPG"), (second, "b.JPG")])

        assert [item.remote_name for item in items] == ["a.JPG", "b.JPG"]
        assert items[1].size == 2

    def test_batch_empty(self, tmp_path):
        """空批次不执行任何命令"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        assert uploader.upload_files_batch_detailed([]) == []

    def test_upload_file_uses_local_size(self, tmp_path):
        """单文件上传从本地文件读取大小"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        local = tmp_path / "a.JPG"
        local.write_bytes(b"abc")
        with (
            patch.object(
                uploader,
                "_upload_one_item",
                return_value=MagicMock(success=True),
            ) as upload_one,
        ):
            assert uploader.upload_file(local, "a.JPG") is True
        item = upload_one.call_args.args[0]
        assert item.size == 3
        assert item.content_hash is None

    def test_upload_file_missing_local_uses_zero_size(self, tmp_path):
        """本地文件不存在时大小为 0，由上传阶段返回失败"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(
            uploader,
            "_upload_one_item",
            return_value=MagicMock(success=False, error="missing"),
        ):
            assert uploader.upload_file(tmp_path / "missing.JPG", "a.JPG") is False

    def test_move_temp_to_final_existing_is_failure(self, tmp_path):
        """兼容方法在目标存在时拒绝覆盖"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(
            uploader,
            "_try_place_no_overwrite",
            return_value=("exists", None),
        ):
            ok, error = uploader._move_temp_to_final("/a.temp", "/a")
        assert ok is False
        assert error is not None and "拒绝覆盖" in error

    def test_move_temp_to_final_error(self, tmp_path):
        """兼容方法透传错误"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(
            uploader,
            "_try_place_no_overwrite",
            return_value=("error", "boom"),
        ):
            assert uploader._move_temp_to_final("/a.temp", "/a") == (False, "boom")

    def test_coerce_items_missing_file_uses_zero_size(self, tmp_path):
        """元组中的本地文件不存在时大小为 0"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        items = uploader._coerce_items([(tmp_path / "missing.JPG", "a.JPG")])
        assert items[0].size == 0

    def test_upload_one_item_catches_unexpected_exception(self, tmp_path):
        """上传流程中的未预期异常转换为失败结果"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        item = make_item(tmp_path)
        with (
            patch.object(uploader, "_ensure_remote_dir", return_value=True),
            patch.object(uploader, "_upload_to_temp", return_value=(True, None)),
            patch.object(uploader, "_remote_sync_paths"),
            patch.object(uploader, "_finalize_item", side_effect=RuntimeError("boom")),
        ):
            outcome = uploader._upload_one_item(item)
        assert outcome.success is False
        assert outcome.error == "boom"

    def test_batch_finalize_exception_is_per_file(self, tmp_path):
        """批量上传中单个文件异常不影响其他结果"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        first = tmp_path / "a.JPG"
        first.write_bytes(b"a")
        item = make_item(tmp_path, local_path=first, remote_name="a.JPG")
        with (
            patch.object(uploader, "_ensure_remote_dir", return_value=True),
            patch.object(
                uploader.backend,
                "run_sftp_batch",
                return_value=result(),
            ),
            patch.object(uploader, "_remote_sync_paths"),
            patch.object(uploader, "_finalize_item", side_effect=RuntimeError("boom")),
        ):
            outcomes = uploader.upload_files_batch_detailed([item])
        assert len(outcomes) == 1
        assert outcomes[0].success is False
        assert outcomes[0].error == "boom"

    def test_remote_sync_empty_paths_is_noop(self, tmp_path):
        """空路径列表不执行远端同步"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_sync") as run_sync:
            uploader._remote_sync_paths([])
        run_sync.assert_not_called()

    def test_photo_result_carries_verification(self, tmp_path):
        """照片级结果携带校验字段"""
        uploader = _test_uploader_safety__make_uploader(tmp_path)
        local = tmp_path / "a.JPG"
        local.write_bytes(b"data")
        photo = PhotoFile(
            path=local,
            filename="a.JPG",
            size=4,
            modification_time=1000.0,
            content_hash="c" * 64,
        )
        outcome = uploader_module.UploadOutcome(
            item=make_item(tmp_path, local_path=local),
            remote_name="a.JPG",
            success=True,
            verified=True,
            verification="size",
        )
        with patch.object(
            uploader,
            "upload_files_batch_detailed",
            return_value=[outcome],
        ):
            results = uploader.upload_files_detailed(
                [photo], lambda name, photo_time: name
            )

        assert results[0].verified is True
        assert results[0].verification == "size"


def _engine() -> UploadEngine:
    """构造仅用于快照测试的上传引擎"""

    class _Backend:
        """最小后端替身"""

    return UploadEngine(_Backend(), "/photos")  # type: ignore[arg-type]


def test_local_snapshot_records_inode_and_device(tmp_path: Path) -> None:
    """_local_snapshot 记录 size/mtime/inode/device"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")
    info = path.lstat()
    snapshot = UploadEngine._local_snapshot(path)
    assert snapshot == (info.st_size, info.st_mtime_ns, info.st_ino, info.st_dev)


def test_coerce_items_carries_inode_and_device(tmp_path: Path) -> None:
    """(Path, remote) 元组转换出的 UploadItem 带有 inode/device 快照"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")
    info = path.lstat()
    items = UploadEngine._coerce_items([(path, "a.JPG")])
    assert items[0].expected_inode == info.st_ino
    assert items[0].expected_device == info.st_dev
    assert items[0].expected_size == info.st_size
    assert items[0].expected_mtime_ns == info.st_mtime_ns


def test_local_file_changed_detects_inode_and_device_mismatch(tmp_path: Path) -> None:
    """inode 或 device 与快照不一致视为文件变化"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")
    info = path.lstat()
    base = {
        "local_path": path,
        "remote_name": "a.JPG",
        "size": info.st_size,
        "expected_size": info.st_size,
        "expected_mtime_ns": info.st_mtime_ns,
        "expected_inode": info.st_ino,
        "expected_device": info.st_dev,
    }
    assert UploadEngine._local_file_changed(UploadItem(**base)) is False
    assert (
        UploadEngine._local_file_changed(
            UploadItem(**{**base, "expected_inode": info.st_ino + 1})
        )
        is True
    )
    assert (
        UploadEngine._local_file_changed(
            UploadItem(**{**base, "expected_device": info.st_dev + 1})
        )
        is True
    )


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlink semantics required")
def test_local_file_changed_rejects_symlink_replacement(tmp_path: Path) -> None:
    """快照后源文件被替换为符号链接时检测为变化"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")
    info = path.lstat()
    item = UploadItem(
        local_path=path,
        remote_name="a.JPG",
        size=info.st_size,
        expected_size=info.st_size,
        expected_mtime_ns=info.st_mtime_ns,
        expected_inode=info.st_ino,
        expected_device=info.st_dev,
    )
    real = tmp_path / "real.JPG"
    real.write_bytes(b"data")
    path.unlink()
    path.symlink_to(real)
    assert UploadEngine._local_file_changed(item) is True

    # _local_snapshot 对符号链接返回空快照
    assert UploadEngine._local_snapshot(path) == (0, None, None, None)


def test_local_snapshot_and_change_fstat_error(tmp_path: Path, monkeypatch) -> None:
    """fstat 失败时快照返回空值、变化检测返回 True"""
    import nas_photosync.target.uploader as uploader_module

    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")
    info = path.lstat()
    item = UploadItem(
        local_path=path,
        remote_name="a.JPG",
        size=info.st_size,
        expected_size=info.st_size,
        expected_mtime_ns=info.st_mtime_ns,
        expected_inode=info.st_ino,
        expected_device=info.st_dev,
    )
    real_fstat = uploader_module.os.fstat
    calls = 0

    def fail_second_fstat(fd: int):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("fstat failed")
        return real_fstat(fd)

    monkeypatch.setattr(uploader_module.os, "fstat", fail_second_fstat)
    assert UploadEngine._local_snapshot(path) == (0, None, None, None)
    calls = 0
    assert UploadEngine._local_file_changed(item) is True


def test_display_time_fallbacks_without_capture() -> None:
    """缺少解析结果时按本地、容器、mtime 顺序回退"""
    engine = _engine()
    local = datetime(2026, 12, 1, 12, 30, 0)
    photo = PhotoFile(
        path=Path("/tmp/a.JPG"),
        filename="a.JPG",
        size=1,
        modification_time=5.0,
        capture_local=local,
    )
    assert engine._display_time(photo, None) == local
    photo.capture_local = None
    photo.capture_utc = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    assert engine._display_time(photo, None) == datetime(2026, 12, 1, 12, 0)
    photo.capture_utc = None
    assert engine._display_time(photo, None) == datetime.fromtimestamp(5.0)


def _test_uploader_temp__make_uploader(
    tmp_path: Path, *, remote_path: str = "/photos", **kwargs
) -> UploadEngine:
    """创建测试上传器"""
    key_path = tmp_path / "key"
    key_path.write_text("fake_key")
    return UploadEngine(
        SSHBackend(
            SSHConfig(
                host="test.host",
                port=22,
                username="testuser",
                key_path=str(key_path),
            )
        ),
        remote_path=remote_path,
        **kwargs,
    )


def _test_uploader_temp__make_item(tmp_path: Path) -> UploadItem:
    """创建测试上传项"""
    return UploadItem(
        local_path=tmp_path / "a.JPG",
        remote_name="a.JPG",
        size=100,
        content_hash="a" * 64,
    )


def command_result(
    returncode: int = 0,
    stderr: bytes | str = b"",
    stdout: str = "",
) -> MagicMock:
    """构造外部命令结果"""
    result = MagicMock()
    result.returncode = returncode
    result.stdout = stdout
    result.stderr = stderr
    return result


class TestRemoveTempFiles:
    """按名称删除临时文件测试"""

    def test_temp_dir_property(self, tmp_path):
        """临时目录位于照片目录下"""
        assert _test_uploader_temp__make_uploader(tmp_path).temp_dir == "/photos/.temp"

    def test_empty_names_returns_zero(self, tmp_path):
        """空列表不执行删除"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        with patch("subprocess.run") as run:
            assert uploader.remove_temp_files([]) == 0
        run.assert_not_called()

    def test_invalid_names_are_ignored(self, tmp_path):
        """空名、点目录和带路径的名称都被拒绝"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        with patch("subprocess.run") as run:
            removed = uploader.remove_temp_files(
                ["", ".", "..", "sub/a.JPG", "/abs/a.JPG"]
            )
        assert removed == 0
        run.assert_not_called()

    def test_removes_valid_names(self, tmp_path):
        """合法名称通过一条命令删除"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        with patch("subprocess.run", return_value=command_result(stdout="2")) as run:
            removed = uploader.remove_temp_files(["a.JPG", "b.JPG"])

        assert removed == 2
        command = run.call_args.args[0][-1]
        assert "/photos/.temp/a.JPG" in command
        assert "/photos/.temp/b.JPG" in command
        assert "n=$((n+1))" in command

    def test_long_list_is_chunked(self, tmp_path, monkeypatch):
        """超长列表按参数长度分块执行"""
        monkeypatch.setattr(sftp_module, "REMOVE_TEMP_CHUNK_CHARS", 20)
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        with patch("subprocess.run", return_value=command_result(stdout="1")) as run:
            removed = uploader.remove_temp_files(["a.JPG", "b.JPG", "c.JPG"])

        assert removed == 3
        assert run.call_count == 3

    @pytest.mark.parametrize("stdout", ["", "not-a-number"])
    def test_chunk_unparseable_count_returns_zero(self, tmp_path, stdout):
        """无法解析删除计数时按 0 处理"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        with patch(
            "subprocess.run",
            return_value=command_result(stdout=stdout),
        ):
            assert uploader.backend.remove_temp_chunk(["'/photos/.temp/a'"]) == 0

    def test_chunk_skips_empty(self, tmp_path):
        """空分块不执行命令"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        with patch("subprocess.run") as run:
            assert uploader.backend.remove_temp_chunk([]) == 0
        run.assert_not_called()

    @pytest.mark.parametrize(
        "error", [OSError("no ssh"), subprocess.TimeoutExpired("ssh", 1)]
    )
    def test_chunk_command_error_returns_zero(self, tmp_path, error):
        """命令无法执行或超时时返回 0"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        with patch("subprocess.run", side_effect=error):
            assert uploader.backend.remove_temp_chunk(["'/photos/.temp/a'"]) == 0

    @pytest.mark.parametrize("stderr", [b"denied", "denied"])
    def test_chunk_nonzero_returns_zero(self, tmp_path, stderr):
        """删除命令失败时返回 0"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        with patch(
            "subprocess.run",
            return_value=command_result(returncode=1, stderr=stderr),
        ):
            assert uploader.backend.remove_temp_chunk(["'/photos/.temp/a'"]) == 0


class TestCleanupStaleTemp:
    """过期临时文件清理测试"""

    def test_disabled_returns_zero(self, tmp_path):
        """阈值 0 表示关闭清理"""
        uploader = _test_uploader_temp__make_uploader(tmp_path, temp_max_age_hours=0)
        with patch.object(uploader.backend, "run_script") as run:
            assert uploader.cleanup_stale_temp() == 0
        run.assert_not_called()

    def test_find_unavailable_returns_zero(self, tmp_path):
        """远端不支持 find 时跳过"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value=None):
            assert uploader.cleanup_stale_temp() == 0

    def test_removes_listed_files(self, tmp_path):
        """把 find 输出的完整路径转换为文件名后删除"""
        uploader = _test_uploader_temp__make_uploader(tmp_path, temp_max_age_hours=1.5)
        output = "/photos/.temp/a.JPG\0/photos/.temp/b.JPG\0\0"
        with (
            patch.object(uploader.backend, "run_script", return_value=output) as run,
            patch.object(
                uploader.backend, "remove_temp_files", return_value=2
            ) as remove,
        ):
            assert uploader.cleanup_stale_temp() == 2

        assert remove.call_args.args[0] == ["a.JPG", "b.JPG"]
        script = run.call_args.args[0]
        assert "-mmin +90" in script

    def test_no_listed_files_returns_zero(self, tmp_path):
        """没有过期文件时不记录清理日志"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        with (
            patch.object(uploader.backend, "run_script", return_value="\0\0"),
            patch.object(uploader.backend, "remove_temp_files", return_value=0),
        ):
            assert uploader.cleanup_stale_temp() == 0

    def test_negative_age_is_disabled(self, tmp_path):
        """负阈值按 0 处理"""
        uploader = _test_uploader_temp__make_uploader(tmp_path, temp_max_age_hours=-1)
        assert uploader.temp_max_age_hours == 0.0
        assert uploader.cleanup_stale_temp() == 0


class TestFinalizeCleanup:
    """校验失败与异常时删除临时文件测试"""

    def test_success_keeps_temp_until_renamed(self, tmp_path):
        """成功结果由 finalize 自己处理临时文件，不再额外删除"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        item = _test_uploader_temp__make_item(tmp_path)
        outcome = UploadOutcome(
            item=item,
            remote_name=item.remote_name,
            success=True,
            verified=True,
        )
        with (
            patch.object(uploader, "_finalize_item", return_value=outcome),
            patch.object(uploader, "_discard_temp") as discard,
        ):
            assert uploader._finalize_and_cleanup(item, "/photos/.temp/a") == outcome
        discard.assert_not_called()

    def test_failure_discards_temp(self, tmp_path):
        """校验或改名失败时删除临时文件"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        item = _test_uploader_temp__make_item(tmp_path)
        outcome = UploadOutcome(
            item=item,
            remote_name=item.remote_name,
            success=False,
            error="hash mismatch",
        )
        with (
            patch.object(uploader, "_finalize_item", return_value=outcome),
            patch.object(uploader, "_discard_temp") as discard,
        ):
            assert uploader._finalize_and_cleanup(item, "/photos/.temp/a") == outcome
        discard.assert_called_once_with("/photos/.temp/a")

    def test_exception_discards_and_reraises(self, tmp_path):
        """处理异常时删除临时文件并继续抛出"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        item = _test_uploader_temp__make_item(tmp_path)
        with (
            patch.object(
                uploader,
                "_finalize_item",
                side_effect=RuntimeError("boom"),
            ),
            patch.object(uploader, "_discard_temp") as discard,
        ):
            with pytest.raises(RuntimeError, match="boom"):
                uploader._finalize_and_cleanup(item, "/photos/.temp/a")
        discard.assert_called_once_with("/photos/.temp/a")


class TestUploadFailureCleanup:
    """上传失败路径清理测试"""

    def test_single_upload_failure_discards_temp(self, tmp_path):
        """单文件上传失败时删除可能的部分临时文件"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        item = _test_uploader_temp__make_item(tmp_path)
        with (
            patch.object(uploader, "_ensure_remote_dir", return_value=True),
            patch.object(
                uploader,
                "_upload_to_temp",
                return_value=(False, "upload failed"),
            ),
            patch.object(uploader, "_discard_temp") as discard,
        ):
            outcome = uploader._upload_one_item(item)

        assert outcome.success is False
        discard.assert_called_once_with("/photos/.temp/a.JPG")

    def test_single_upload_exception_discards_temp(self, tmp_path):
        """单文件处理异常时删除临时文件"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        item = _test_uploader_temp__make_item(tmp_path)
        with (
            patch.object(uploader, "_ensure_remote_dir", return_value=True),
            patch.object(
                uploader,
                "_upload_to_temp",
                side_effect=RuntimeError("boom"),
            ),
            patch.object(uploader, "_discard_temp") as discard,
        ):
            outcome = uploader._upload_one_item(item)

        assert outcome.success is False
        discard.assert_called_once_with("/photos/.temp/a.JPG")

    def test_batch_finalize_exception_discards_temp(self, tmp_path):
        """批量 finalize 抛异常时删除临时文件并返回失败"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        item = _test_uploader_temp__make_item(tmp_path)
        with (
            patch.object(uploader, "_ensure_remote_dir", return_value=True),
            patch.object(
                uploader.backend, "run_sftp_batch", return_value=command_result()
            ),
            patch.object(uploader, "_remote_sync_paths"),
            patch.object(
                uploader,
                "_finalize_item",
                side_effect=RuntimeError("boom"),
            ),
            patch.object(uploader, "_discard_temp") as discard,
        ):
            outcomes = uploader.upload_files_batch_detailed([item])

        assert outcomes[0].success is False
        discard.assert_called_once_with("/photos/.temp/a.JPG")

    def test_batch_failed_outcome_discards_temp(self, tmp_path):
        """批量 finalize 返回失败时删除临时文件"""
        uploader = _test_uploader_temp__make_uploader(tmp_path)
        item = _test_uploader_temp__make_item(tmp_path)
        failed = UploadOutcome(
            item=item,
            remote_name=item.remote_name,
            success=False,
            error="hash mismatch",
        )
        with (
            patch.object(uploader, "_ensure_remote_dir", return_value=True),
            patch.object(
                uploader.backend, "run_sftp_batch", return_value=command_result()
            ),
            patch.object(uploader, "_remote_sync_paths"),
            patch.object(uploader, "_finalize_item", return_value=failed),
            patch.object(uploader, "_discard_temp") as discard,
        ):
            outcomes = uploader.upload_files_batch_detailed([item])

        assert outcomes[0].success is False
        discard.assert_called_once_with("/photos/.temp/a.JPG")


_MIB = 1024 * 1024


def _test_uploader_timeout__make_uploader(
    tmp_path: Path, *, remote_path: str = "/photos", **kwargs
) -> UploadEngine:
    """创建测试上传器"""
    key_path = tmp_path / "key"
    key_path.write_text("fake_key")
    return UploadEngine(
        SSHBackend(
            SSHConfig(
                host="test.host",
                port=22,
                username="testuser",
                key_path=str(key_path),
            )
        ),
        remote_path=remote_path,
        **kwargs,
    )


def _test_uploader_timeout__make_item(
    tmp_path: Path, size: int = 100, name: str = "a.JPG"
) -> UploadItem:
    """创建测试上传项"""
    return UploadItem(
        local_path=tmp_path / name,
        remote_name=name,
        size=size,
        content_hash="a" * 64,
    )


def _test_uploader_timeout__command_result(
    returncode: int = 0, stdout: str = "NEW"
) -> MagicMock:
    """构造外部命令结果"""
    result = MagicMock()
    result.returncode = returncode
    result.stdout = stdout
    result.stderr = b""
    return result


class TestUploadTimeouts:
    """超时策略计算测试"""

    def test_fixed_mode_ignores_size(self):
        """fixed 模式对任意大小返回固定超时"""
        timeouts = UploadTimeouts(
            mode="fixed",
            base_sec=900,
            min_speed_mib_s=1.0,
            max_sec=3600,
        )
        assert timeouts.for_size(0) == 900
        assert timeouts.for_size(100 * 1024 * _MIB) == 900

    def test_auto_mode_adds_size_budget(self):
        """auto 模式按大小追加预算"""
        timeouts = UploadTimeouts(base_sec=300, min_speed_mib_s=2.0, max_sec=21600)
        assert timeouts.for_size(0) == 300
        assert timeouts.for_size(8 * 1024 * _MIB) == 300 + 4096

    def test_auto_mode_respects_maximum(self):
        """auto 模式不超过单文件上限"""
        timeouts = UploadTimeouts(base_sec=300, min_speed_mib_s=1.0, max_sec=3600)
        assert timeouts.for_size(100 * 1024 * _MIB) == 3600

    def test_auto_mode_raises_maximum_to_base(self):
        """上限小于基础预算时以基础预算为准"""
        timeouts = UploadTimeouts(base_sec=600, min_speed_mib_s=1.0, max_sec=300)
        assert timeouts.for_size(10 * _MIB) == 600

    def test_invalid_speed_falls_back_to_base(self):
        """速度下限非正时只使用基础预算"""
        timeouts = UploadTimeouts(base_sec=300, min_speed_mib_s=0.0)
        assert timeouts.for_size(1024 * _MIB) == 300

    def test_base_is_at_least_one_second(self):
        """固定超时最小为 1 秒"""
        timeouts = UploadTimeouts(mode="fixed", base_sec=0)
        assert timeouts.for_size(10) == 1


class TestTimeoutSelection:
    """超时参数传递测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """固定为 POSIX 平台"""
        monkeypatch.setattr(sftp_module, "IS_WINDOWS", False)

    def test_file_timeout_uses_item_size(self, tmp_path):
        """单文件超时按该项大小计算"""
        uploader = _test_uploader_timeout__make_uploader(
            tmp_path,
            timeouts=UploadTimeouts(base_sec=100, min_speed_mib_s=2.0),
        )
        item = _test_uploader_timeout__make_item(tmp_path, size=4 * 1024 * _MIB)
        assert uploader._file_timeout(item) == 100 + 2048

    def test_batch_timeout_has_floor(self, tmp_path):
        """小批次超时不低于下限"""
        uploader = _test_uploader_timeout__make_uploader(
            tmp_path,
            timeouts=UploadTimeouts(base_sec=10, min_speed_mib_s=1.0),
        )
        items = [
            _test_uploader_timeout__make_item(tmp_path),
            _test_uploader_timeout__make_item(tmp_path, name="b.JPG"),
        ]
        assert uploader._batch_timeout(items) == BATCH_TIMEOUT_FLOOR_SECONDS

    def test_batch_timeout_sums_file_budgets(self, tmp_path):
        """批次超时汇总逐文件预算并加余量"""
        uploader = _test_uploader_timeout__make_uploader(
            tmp_path,
            timeouts=UploadTimeouts(base_sec=300, min_speed_mib_s=1.0),
        )
        items = [
            _test_uploader_timeout__make_item(tmp_path, size=100 * _MIB),
            _test_uploader_timeout__make_item(tmp_path, size=100 * _MIB, name="b.JPG"),
        ]
        # 单项 400 秒，合计 800 秒，乘 1.2 再加 120 秒
        assert uploader._batch_timeout(items) == 1080

    def test_sftp_uses_computed_timeout(self, tmp_path):
        """单文件 SFTP 上传把计算出的超时传给 subprocess"""
        uploader = _test_uploader_timeout__make_uploader(
            tmp_path,
            timeouts=UploadTimeouts(base_sec=300, min_speed_mib_s=2.0),
        )
        item = _test_uploader_timeout__make_item(tmp_path, size=2 * 1024 * _MIB)
        item.local_path.write_bytes(b"x")
        with patch(
            "subprocess.run", return_value=_test_uploader_timeout__command_result()
        ) as run:
            assert uploader._upload_to_temp(item, "/photos/.temp/a.JPG") == (True, None)

        assert run.call_args.kwargs["timeout"] == 300 + 1024
        assert run.call_args.args[0][0] == "sftp"

    def test_sftp_single_uses_computed_timeout(self, tmp_path, monkeypatch):
        """sftp 单文件上传使用传入的超时"""
        monkeypatch.setattr(sftp_module, "IS_WINDOWS", True)
        uploader = _test_uploader_timeout__make_uploader(tmp_path)
        (tmp_path / "a.JPG").write_bytes(b"x")
        with patch.object(
            uploader.backend,
            "run_sftp_batch",
            return_value=_test_uploader_timeout__command_result(),
        ) as run:
            ok, error = uploader.backend.upload_one_sftp(
                tmp_path / "a.JPG", "/remote", 1234
            )

        assert (ok, error) == (True, None)
        assert run.call_args.kwargs["timeout"] == 1234

    def test_timeout_error_includes_seconds(self, tmp_path):
        """超时错误信息包含实际超时秒数"""
        uploader = _test_uploader_timeout__make_uploader(
            tmp_path,
            timeouts=UploadTimeouts(mode="fixed", base_sec=42),
        )
        item = _test_uploader_timeout__make_item(tmp_path)
        item.local_path.write_bytes(b"x")
        with patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired("sftp", 42),
        ):
            ok, error = uploader._upload_to_temp(item, "/photos/.temp/a.JPG")

        assert ok is False
        assert error == "上传超时（42 秒）"


class TestBatchTimeout:
    """批量上传超时与日志测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """固定 POSIX 平台"""
        monkeypatch.setattr(sftp_module, "IS_WINDOWS", False)

    def test_batch_timeout_falls_back_to_single_file(self, tmp_path, caplog):
        """批次超时后逐文件回退"""
        caplog.set_level(logging.INFO)
        uploader = _test_uploader_timeout__make_uploader(tmp_path)
        items = [_test_uploader_timeout__make_item(tmp_path)]
        items[0].local_path.write_bytes(b"x")
        with (
            patch.object(uploader, "_ensure_remote_dir", return_value=True),
            patch.object(
                uploader.backend,
                "run_sftp_batch",
                side_effect=subprocess.TimeoutExpired("sftp", 600),
            ),
            patch.object(
                uploader,
                "_upload_files_fallback_detailed",
                return_value=[],
            ) as fallback,
        ):
            assert uploader.upload_files_batch_detailed(items) == []

        fallback.assert_called_once_with(items)
        assert any("上传超时" in record.message for record in caplog.records)

    def test_batch_success_logs_throughput(self, tmp_path, caplog):
        """批次成功后记录总大小与吞吐"""
        caplog.set_level(logging.INFO)
        uploader = _test_uploader_timeout__make_uploader(tmp_path)
        item = _test_uploader_timeout__make_item(tmp_path, size=2 * 1024 * _MIB)
        item.local_path.write_bytes(b"x")
        outcome = UploadOutcome(
            item=item,
            remote_name=item.remote_name,
            success=True,
            verified=True,
            verification="size",
        )
        with (
            patch.object(uploader, "_ensure_remote_dir", return_value=True),
            patch.object(
                uploader.backend,
                "run_sftp_batch",
                return_value=_test_uploader_timeout__command_result(),
            ),
            patch.object(uploader, "_remote_sync_paths"),
            patch.object(uploader, "_finalize_item", return_value=outcome),
        ):
            assert uploader.upload_files_batch_detailed([item]) == [outcome]

        messages = [record.message for record in caplog.records]
        assert any("Batch transfer complete" in message for message in messages)
        assert any("MiB/s" in message for message in messages)


class TestSingleFileLogging:
    """单文件上传日志测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """固定 POSIX 平台"""
        monkeypatch.setattr(sftp_module, "IS_WINDOWS", False)

    def test_success_logs_throughput(self, tmp_path, caplog):
        """单文件成功记录耗时与吞吐"""
        caplog.set_level(logging.INFO)
        uploader = _test_uploader_timeout__make_uploader(tmp_path)
        item = _test_uploader_timeout__make_item(tmp_path, size=_MIB)
        outcome = UploadOutcome(
            item=item,
            remote_name=item.remote_name,
            success=True,
            verified=True,
            verification="size",
        )
        with (
            patch.object(uploader, "_ensure_remote_dir", return_value=True),
            patch.object(uploader, "_upload_to_temp", return_value=(True, None)),
            patch.object(uploader, "_remote_sync_paths"),
            patch.object(uploader, "_finalize_item", return_value=outcome),
        ):
            assert uploader._upload_one_item(item) == outcome

        assert any("MiB/s" in record.message for record in caplog.records)

    def test_planned_callback_matches_upload_names(self, tmp_path):
        """规划回调拿到的是实际上传名，不会因重复命名产生计数器"""
        uploader = _test_uploader_timeout__make_uploader(tmp_path)
        renamer = PhotoRenamer("Asia/Shanghai")
        photo_a = PhotoFile(
            path=tmp_path / "a.JPG",
            filename="a.JPG",
            size=100,
            modification_time=1000.0,
        )
        photo_b = PhotoFile(
            path=tmp_path / "b.JPG",
            filename="b.JPG",
            size=100,
            modification_time=1000.0,
        )
        planned: list[tuple[PhotoFile, str]] = []

        def fake_batch(items):
            return [
                UploadOutcome(
                    item=item,
                    remote_name=item.remote_name,
                    success=True,
                    verified=True,
                )
                for item in items
            ]

        with patch.object(
            uploader,
            "upload_files_batch_detailed",
            side_effect=fake_batch,
        ):
            results = uploader.upload_files_detailed(
                [photo_a, photo_b],
                renamer.rename_photo,
                photo_capture_times={
                    id(photo_a): ResolvedCapture(
                        captured_local=datetime(2026, 12, 1, 17, 12, 30),
                        captured_at_utc=datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC),
                        utc_offset_minutes=480,
                        time_source="exif",
                        offset_source="exif_offset",
                    ),
                    id(photo_b): ResolvedCapture(
                        captured_local=datetime(2026, 12, 1, 17, 12, 30),
                        captured_at_utc=datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC),
                        utc_offset_minutes=480,
                        time_source="exif",
                        offset_source="exif_offset",
                    ),
                },
                planned_callback=planned.extend,
            )

        assert len(planned) == 2
        assert [name for _, name in planned] == [
            result.remote_name for result in results
        ]
        assert all("_001_" not in result.remote_name for result in results)

    def test_failure_logs_timeout_budget(self, tmp_path, caplog):
        """单文件失败记录耗时、大小与超时预算"""
        uploader = _test_uploader_timeout__make_uploader(
            tmp_path,
            timeouts=UploadTimeouts(mode="fixed", base_sec=42),
        )
        item = _test_uploader_timeout__make_item(tmp_path)
        with (
            patch.object(uploader, "_ensure_remote_dir", return_value=True),
            patch.object(
                uploader,
                "_upload_to_temp",
                return_value=(False, "上传超时（42 秒）"),
            ),
        ):
            outcome = uploader._upload_one_item(item)

        assert outcome.success is False
        assert outcome.error == "上传超时（42 秒）"
        assert any("timeout=42 s" in record.message for record in caplog.records)
