"""
远端临时文件清理测试

覆盖按名称删除、过期清理、失败即删以及批次/单文件异常路径。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.target.sftp as sftp_module
from nas_photosync.target.sftp import SSHBackend, SSHConfig
from nas_photosync.target.uploader import UploadEngine, UploadItem, UploadOutcome


def make_uploader(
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


def make_item(tmp_path: Path) -> UploadItem:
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
        assert make_uploader(tmp_path).temp_dir == "/photos/.temp"

    def test_empty_names_returns_zero(self, tmp_path):
        """空列表不执行删除"""
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run") as run:
            assert uploader.remove_temp_files([]) == 0
        run.assert_not_called()

    def test_invalid_names_are_ignored(self, tmp_path):
        """空名、点目录和带路径的名称都被拒绝"""
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run") as run:
            removed = uploader.remove_temp_files(
                ["", ".", "..", "sub/a.JPG", "/abs/a.JPG"]
            )
        assert removed == 0
        run.assert_not_called()

    def test_removes_valid_names(self, tmp_path):
        """合法名称通过一条命令删除"""
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run", return_value=command_result(stdout="1")) as run:
            removed = uploader.remove_temp_files(["a.JPG", "b.JPG", "c.JPG"])

        assert removed == 3
        assert run.call_count == 3

    @pytest.mark.parametrize("stdout", ["", "not-a-number"])
    def test_chunk_unparseable_count_returns_zero(self, tmp_path, stdout):
        """无法解析删除计数时按 0 处理"""
        uploader = make_uploader(tmp_path)
        with patch(
            "subprocess.run",
            return_value=command_result(stdout=stdout),
        ):
            assert uploader.backend.remove_temp_chunk(["'/photos/.temp/a'"]) == 0

    def test_chunk_skips_empty(self, tmp_path):
        """空分块不执行命令"""
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run") as run:
            assert uploader.backend.remove_temp_chunk([]) == 0
        run.assert_not_called()

    @pytest.mark.parametrize(
        "error", [OSError("no ssh"), subprocess.TimeoutExpired("ssh", 1)]
    )
    def test_chunk_command_error_returns_zero(self, tmp_path, error):
        """命令无法执行或超时时返回 0"""
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run", side_effect=error):
            assert uploader.backend.remove_temp_chunk(["'/photos/.temp/a'"]) == 0

    @pytest.mark.parametrize("stderr", [b"denied", "denied"])
    def test_chunk_nonzero_returns_zero(self, tmp_path, stderr):
        """删除命令失败时返回 0"""
        uploader = make_uploader(tmp_path)
        with patch(
            "subprocess.run",
            return_value=command_result(returncode=1, stderr=stderr),
        ):
            assert uploader.backend.remove_temp_chunk(["'/photos/.temp/a'"]) == 0


class TestCleanupStaleTemp:
    """过期临时文件清理测试"""

    def test_disabled_returns_zero(self, tmp_path):
        """阈值 0 表示关闭清理"""
        uploader = make_uploader(tmp_path, temp_max_age_hours=0)
        with patch.object(uploader.backend, "run_script") as run:
            assert uploader.cleanup_stale_temp() == 0
        run.assert_not_called()

    def test_find_unavailable_returns_zero(self, tmp_path):
        """远端不支持 find 时跳过"""
        uploader = make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value=None):
            assert uploader.cleanup_stale_temp() == 0

    def test_removes_listed_files(self, tmp_path):
        """把 find 输出的完整路径转换为文件名后删除"""
        uploader = make_uploader(tmp_path, temp_max_age_hours=1.5)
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
        uploader = make_uploader(tmp_path)
        with (
            patch.object(uploader.backend, "run_script", return_value="\0\0"),
            patch.object(uploader.backend, "remove_temp_files", return_value=0),
        ):
            assert uploader.cleanup_stale_temp() == 0

    def test_negative_age_is_disabled(self, tmp_path):
        """负阈值按 0 处理"""
        uploader = make_uploader(tmp_path, temp_max_age_hours=-1)
        assert uploader.temp_max_age_hours == 0.0
        assert uploader.cleanup_stale_temp() == 0


class TestFinalizeCleanup:
    """校验失败与异常时删除临时文件测试"""

    def test_success_keeps_temp_until_renamed(self, tmp_path):
        """成功结果由 finalize 自己处理临时文件，不再额外删除"""
        uploader = make_uploader(tmp_path)
        item = make_item(tmp_path)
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
        uploader = make_uploader(tmp_path)
        item = make_item(tmp_path)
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
        uploader = make_uploader(tmp_path)
        item = make_item(tmp_path)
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
        uploader = make_uploader(tmp_path)
        item = make_item(tmp_path)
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
        uploader = make_uploader(tmp_path)
        item = make_item(tmp_path)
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
        uploader = make_uploader(tmp_path)
        item = make_item(tmp_path)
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
        uploader = make_uploader(tmp_path)
        item = make_item(tmp_path)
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
