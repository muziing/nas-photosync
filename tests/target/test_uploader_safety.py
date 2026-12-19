"""
上传安全测试

覆盖目标文件不覆盖、冲突候选名、远端改名状态解析和远端同步分支。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.target.uploader as uploader_module
from nas_photosync.media.scanner import PhotoFile
from nas_photosync.target import SSHConfig, TargetCapabilities
from nas_photosync.target.uploader import (
    NASUploader,
    RenamePolicy,
    UploadEngine,
    UploadItem,
    iter_conflict_candidates,
)


def make_uploader(tmp_path: Path, **kwargs) -> NASUploader:
    """创建测试上传器"""
    key_path = tmp_path / "key"
    key_path.write_text("fake_key")
    return NASUploader(
        SSHConfig(
            host="test.host",
            port=22,
            username="testuser",
            key_path=str(key_path),
        ),
        remote_path="/photos",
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
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result("NEW")):
            assert uploader._try_place_no_overwrite("/a.temp", "/a") == ("new", None)

    def test_exists(self, tmp_path):
        """远端返回 EXISTS 表示目标已存在"""
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result("EXISTS")):
            assert uploader._try_place_no_overwrite("/a.temp", "/a") == (
                "exists",
                None,
            )

    def test_unknown_output_is_error(self, tmp_path):
        """无法识别的输出按错误处理"""
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result("WHAT")):
            status, error = uploader._try_place_no_overwrite("/a.temp", "/a")
        assert status == "error"
        assert error is not None

    def test_empty_output_is_error(self, tmp_path):
        """空输出按错误处理"""
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result("")):
            status, error = uploader._try_place_no_overwrite("/a.temp", "/a")
        assert status == "error"
        assert error is not None

    def test_command_failure_returns_stderr(self, tmp_path):
        """传输级命令失败后探测失败，错误信息保留 stderr"""
        uploader = make_uploader(tmp_path)
        with patch(
            "subprocess.run",
            return_value=result(returncode=1, stderr="rename failed"),
        ):
            status, error = uploader._try_place_no_overwrite("/a.temp", "/a")
        assert status == "error"
        assert error is not None and "rename failed" in error

    def test_timeout_target_exists_temp_missing_is_new(self, tmp_path):
        """超时但目标存在、临时文件消失，按改名成功处理"""
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
        with (
            patch("subprocess.run", side_effect=subprocess.TimeoutExpired("ssh", 60)),
            patch.object(uploader.backend, "_probe_exists", side_effect=[False, False]),
        ):
            status, error = uploader._try_place_no_overwrite("/a.temp", "/a")
        assert status == "error"
        assert error is not None and "超时" in error

    def test_generic_exception_is_error(self, tmp_path):
        """非超时异常转换为错误结果"""
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run", side_effect=RuntimeError("ssh crashed")):
            status, error = uploader._try_place_no_overwrite("/a.temp", "/a")
        assert status == "error"
        assert error == "ssh crashed"


class TestRenameRetry:
    """远端最终放置重试策略测试"""

    def test_retry_then_new_sleeps_and_passes_timeout(self, tmp_path):
        """retry 后按策略等待并再次尝试，成功返回 new"""
        uploader = make_uploader(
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
        uploader = make_uploader(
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
        uploader = make_uploader(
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
        uploader = make_uploader(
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
        uploader = make_uploader(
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
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
        item = make_item(
            tmp_path,
            local_path=tmp_path / "missing.JPG",
            expected_size=1,
            expected_mtime_ns=1,
        )

        assert uploader._local_file_changed(item) is True

    def test_existing_same_size_is_reused(self, tmp_path):
        """目标存在且哈希一致时复用，不覆盖"""
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result("output")):
            assert uploader._run_remote_script("echo output", 10) == "output"

    def test_empty_stdout_returns_empty_string(self, tmp_path):
        """空输出返回空字符串"""
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result("")):
            assert uploader._run_remote_script("true", 10) == ""

    def test_nonzero_returncode_returns_none(self, tmp_path):
        """命令失败返回 None"""
        uploader = make_uploader(tmp_path)
        with patch(
            "subprocess.run",
            return_value=result(returncode=1, stderr="failed"),
        ):
            assert uploader._run_remote_script("false", 10) is None

    def test_timeout_returns_none(self, tmp_path):
        """超时返回 None"""
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("ssh", 10)):
            assert uploader._run_remote_script("sleep", 10) is None

    def test_oserror_returns_none(self, tmp_path):
        """无法执行返回 None"""
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run", side_effect=OSError("no ssh")):
            assert uploader._run_remote_script("true", 10) is None


class TestVerificationPolicy:
    """校验模式与超时策略测试"""

    def test_should_hash_only_in_sample_mode(self, tmp_path):
        """只有 sample 模式才使用抽样判断"""
        uploader = make_uploader(tmp_path, verify_mode="hash")
        assert uploader._should_hash(make_item(tmp_path)) is False

    def test_sample_without_hash_is_skipped(self, tmp_path):
        """sample 模式下缺少哈希时不抽样"""
        uploader = make_uploader(tmp_path, verify_mode="sample")
        assert uploader._should_hash(make_item(tmp_path, content_hash=None)) is False

    def test_sample_zero_percent(self, tmp_path):
        """抽样比例为 0 时不哈希"""
        uploader = make_uploader(
            tmp_path, verify_mode="sample", verify_sample_percent=0
        )
        assert uploader._should_hash(make_item(tmp_path)) is False

    def test_sample_full_percent(self, tmp_path):
        """抽样比例为 100 时全部哈希"""
        uploader = make_uploader(
            tmp_path, verify_mode="sample", verify_sample_percent=100
        )
        assert uploader._should_hash(make_item(tmp_path)) is True

    def test_verification_timeout_size_only(self, tmp_path):
        """只比较大小时使用固定的短超时"""
        uploader = make_uploader(tmp_path)
        assert (
            uploader._verification_timeout(make_item(tmp_path), False)
            == uploader_module.REMOTE_QUERY_TIMEOUT_SECONDS
        )

    def test_verification_timeout_has_minimum(self, tmp_path):
        """哈希校验超时不低于下限"""
        uploader = make_uploader(tmp_path)
        assert (
            uploader._verification_timeout(make_item(tmp_path, size=0), True)
            == uploader_module.VERIFY_MIN_TIMEOUT_SECONDS
        )

    def test_verification_timeout_has_maximum(self, tmp_path):
        """哈希校验超时不超过上限"""
        uploader = make_uploader(tmp_path)
        huge = uploader_module.VERIFY_BYTES_PER_SECOND * 4000
        assert (
            uploader._verification_timeout(make_item(tmp_path, size=huge), True)
            == uploader_module.VERIFY_MAX_TIMEOUT_SECONDS
        )


class TestVerifyTemp:
    """临时文件上传后校验测试"""

    def test_off_mode_passes_without_query(self, tmp_path):
        """off 模式不访问远端"""
        uploader = make_uploader(tmp_path, verify_mode="off")
        with patch.object(uploader, "_remote_size") as size:
            assert uploader._verify_temp(make_item(tmp_path), "/a") == (
                True,
                "none",
                None,
            )
        size.assert_not_called()

    def test_size_mode_passes(self, tmp_path):
        """大小一致时 size 校验通过"""
        uploader = make_uploader(tmp_path, verify_mode="size")
        with patch.object(uploader, "_remote_size", return_value=100):
            assert uploader._verify_temp(make_item(tmp_path), "/a") == (
                True,
                "size",
                None,
            )

    def test_size_mode_mismatch(self, tmp_path):
        """大小不符时失败"""
        uploader = make_uploader(tmp_path, verify_mode="size")
        with patch.object(uploader, "_remote_size", return_value=99):
            ok, kind, error = uploader._verify_temp(make_item(tmp_path), "/a")
        assert ok is False
        assert kind == "none"
        assert error is not None and "大小不符" in error

    def test_size_unavailable(self, tmp_path):
        """无法读取大小时失败"""
        uploader = make_uploader(tmp_path, verify_mode="size")
        with patch.object(uploader, "_remote_size", return_value=None):
            ok, _, error = uploader._verify_temp(make_item(tmp_path), "/a")
        assert ok is False
        assert error is not None

    def test_hash_mode_passes(self, tmp_path):
        """哈希一致时通过"""
        uploader = make_uploader(tmp_path, verify_mode="hash")
        item = make_item(tmp_path)
        with (
            patch.object(uploader, "_remote_size", return_value=item.size),
            patch.object(uploader, "_remote_sha256", return_value=item.content_hash),
        ):
            assert uploader._verify_temp(item, "/a") == (True, "hash", None)

    def test_hash_mode_mismatch(self, tmp_path):
        """哈希不符时失败"""
        uploader = make_uploader(tmp_path, verify_mode="hash")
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
        uploader = make_uploader(tmp_path, verify_mode="hash")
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
        uploader = make_uploader(tmp_path, verify_mode="hash")
        item = make_item(tmp_path, content_hash=None)
        with patch.object(uploader, "_remote_size", return_value=item.size):
            ok, _, error = uploader._verify_temp(item, "/a")
        assert ok is False
        assert error is not None and "缺少内容哈希" in error

    def test_sample_not_selected_uses_size(self, tmp_path):
        """sample 未抽中时只比较大小"""
        uploader = make_uploader(
            tmp_path, verify_mode="sample", verify_sample_percent=0
        )
        item = make_item(tmp_path)
        with patch.object(uploader, "_remote_size", return_value=item.size):
            assert uploader._verify_temp(item, "/a") == (True, "size", None)

    def test_sample_selected_uses_hash(self, tmp_path):
        """sample 抽中时执行哈希校验"""
        uploader = make_uploader(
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
        uploader = make_uploader(tmp_path, verify_mode="size")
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
        uploader = make_uploader(tmp_path)
        item = make_item(tmp_path)
        with patch.object(uploader, "_remote_size", return_value=item.size):
            assert uploader._same_content("/a", item, "size") is True

    def test_size_mismatch(self, tmp_path):
        """大小不一致"""
        uploader = make_uploader(tmp_path)
        item = make_item(tmp_path)
        with patch.object(uploader, "_remote_size", return_value=item.size + 1):
            assert uploader._same_content("/a", item, "size") is False

    def test_size_unavailable(self, tmp_path):
        """无法读取大小时视为不一致"""
        uploader = make_uploader(tmp_path)
        item = make_item(tmp_path)
        with patch.object(uploader, "_remote_size", return_value=None):
            assert uploader._same_content("/a", item, "size") is False

    def test_hash_match(self, tmp_path):
        """哈希一致"""
        uploader = make_uploader(tmp_path)
        item = make_item(tmp_path)
        with (
            patch.object(uploader, "_remote_size", return_value=item.size),
            patch.object(uploader, "_remote_sha256", return_value=item.content_hash),
        ):
            assert uploader._same_content("/a", item, "hash") is True

    def test_hash_mismatch(self, tmp_path):
        """哈希不一致"""
        uploader = make_uploader(tmp_path)
        item = make_item(tmp_path)
        with (
            patch.object(uploader, "_remote_size", return_value=item.size),
            patch.object(uploader, "_remote_sha256", return_value="b" * 64),
        ):
            assert uploader._same_content("/a", item, "hash") is False

    def test_hash_without_content_hash(self, tmp_path):
        """缺少内容哈希时不能按哈希复用"""
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
        uploader._ssh_base_cmd = ["bash", "-c"]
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
        uploader = make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value="123\n"):
            assert uploader._remote_size("/a") == 123

    def test_remote_size_invalid_output(self, tmp_path):
        """无法解析时返回 None"""
        uploader = make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value="noise"):
            assert uploader._remote_size("/a") is None
        with patch.object(uploader.backend, "run_script", return_value=None):
            assert uploader._remote_size("/a") is None

    def test_remote_sha256_nul_separated(self, tmp_path):
        """解析 sha256sum -z 输出"""
        uploader = make_uploader(tmp_path)
        digest = "a" * 64
        with patch.object(
            uploader.backend,
            "run_script",
            return_value=f"{digest}\0/a\0",
        ):
            assert uploader._remote_sha256("/a") == digest

    def test_remote_sha256_newline_separated(self, tmp_path):
        """兼容换行分隔的 sha256sum 输出"""
        uploader = make_uploader(tmp_path)
        digest = "b" * 64
        with patch.object(
            uploader.backend,
            "run_script",
            return_value=f"{digest}  /a\n",
        ):
            assert uploader._remote_sha256("/a") == digest

    def test_remote_sha256_skips_empty_entries(self, tmp_path):
        """跳过 NUL 分隔产生的空条目"""
        uploader = make_uploader(tmp_path)
        digest = "d" * 64
        with patch.object(
            uploader.backend,
            "run_script",
            return_value=f"\0{digest}\0/a\0",
        ):
            assert uploader._remote_sha256("/a") == digest

    def test_remote_sha256_invalid_output(self, tmp_path):
        """输出中没有合法摘要时返回 None"""
        uploader = make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value="noise\n"):
            assert uploader._remote_sha256("/a") is None
        with patch.object(uploader.backend, "run_script", return_value=None):
            assert uploader._remote_sha256("/a") is None

    def test_remote_sync_skipped_when_off(self, tmp_path):
        """配置为 off 时不执行远端 sync"""
        uploader = make_uploader(tmp_path, remote_fsync="off")
        with patch.object(uploader.backend, "run_sync") as run_sync:
            uploader._remote_sync_paths(["/a"])
        run_sync.assert_not_called()

    def test_remote_sync_skipped_when_unsupported(self, tmp_path):
        """探测失败后本次运行不再尝试"""
        uploader = make_uploader(tmp_path)
        uploader._remote_sync_available = False
        with patch.object(uploader.backend, "run_sync") as run_sync:
            uploader._remote_sync_paths(["/a"])
        run_sync.assert_not_called()

    def test_remote_sync_chunks_long_paths(self, tmp_path):
        """路径较长时分块执行"""
        uploader = make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_sync") as run_sync:
            uploader._remote_sync_paths(["/a" * 20000, "/b" * 20000])
        assert run_sync.call_count == 2

    def test_run_remote_sync_failure_disables(self, tmp_path):
        """远端不支持 sync -f 时禁用后续尝试"""
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result(returncode=1, stderr="bad")):
            uploader._run_remote_sync(["/a"])
        assert uploader._remote_sync_available is False

    def test_run_remote_sync_exception_disables(self, tmp_path):
        """远端 sync 异常时禁用后续尝试"""
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run", side_effect=OSError("boom")):
            uploader._run_remote_sync(["/a"])
        assert uploader._remote_sync_available is False

    def test_run_remote_sync_success(self, tmp_path):
        """远端 sync 成功时记录可用"""
        uploader = make_uploader(tmp_path)
        with patch("subprocess.run", return_value=result()):
            uploader._run_remote_sync(["/a"])
        assert uploader._remote_sync_available is True

    def test_discard_temp_handles_exception(self, tmp_path):
        """删除临时文件失败不抛出异常"""
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value="WRITABLE\n"):
            assert uploader.check_target_writable() == "writable"

    def test_target_unwritable(self, tmp_path):
        """远端返回 UNWRITABLE 时报告不可写"""
        uploader = make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value="UNWRITABLE\n"):
            assert uploader.check_target_writable() == "unwritable"

    def test_target_unknown_on_command_failure(self, tmp_path):
        """远端命令失败时返回 unknown"""
        uploader = make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value=None):
            assert uploader.check_target_writable() == "unknown"

    def test_target_unknown_on_empty_output(self, tmp_path):
        """远端没有输出时返回 unknown"""
        uploader = make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value="\n"):
            assert uploader.check_target_writable() == "unknown"

    def test_target_unknown_on_unexpected_output(self, tmp_path):
        """远端输出无法识别时返回 unknown"""
        uploader = make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_script", return_value="WHAT\n"):
            assert uploader.check_target_writable() == "unknown"

    def test_check_uses_nearest_existing_ancestor(self, tmp_path):
        """目标目录多级缺失时检查最近已存在祖先目录"""
        uploader = make_uploader(tmp_path)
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
        uploader = NASUploader(
            SSHConfig(
                host="test.host",
                port=22,
                username="testuser",
                key_path=str(tmp_path / "key"),
            ),
            remote_path=str(base / "a" / "b" / "photos"),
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
            uploader = NASUploader(
                SSHConfig(
                    host="test.host",
                    port=22,
                    username="testuser",
                    key_path=str(tmp_path / "key"),
                ),
                remote_path=str(read_only / "a" / "photos"),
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
        uploader = make_uploader(tmp_path)
        assert (
            uploader.temp_name("2026-12/20261201_171230_000_DSC_0001.JPG")
            == "20261201_171230_000_DSC_0001.JPG"
        )

    def test_temp_name_isolated_by_host_and_run(self, tmp_path):
        """配置主机标识后临时文件名带主机和运行前缀"""
        uploader = make_uploader(tmp_path, host_id="host-a", run_id="deadbeef")
        assert uploader.temp_name("2026-12/a.JPG") == "host-a-deadbeef-a.JPG"

    def test_invalid_host_id_is_rejected(self, tmp_path):
        """临时文件前缀拒绝含路径穿越或非法字符的 host_id"""
        with pytest.raises(ValueError, match="host_id"):
            make_uploader(tmp_path, host_id="../evil", run_id="deadbeef")
        with pytest.raises(ValueError, match="host_id"):
            make_uploader(tmp_path, host_id="bad host", run_id="deadbeef")

    def test_invalid_run_id_is_rejected(self, tmp_path):
        """显式 run_id 同样拒绝路径穿越或非法字符"""
        with pytest.raises(ValueError, match="run_id"):
            make_uploader(tmp_path, host_id="host-a", run_id="../evil")
        with pytest.raises(ValueError, match="run_id"):
            make_uploader(tmp_path, host_id="host-a", run_id="bad/run")
        with pytest.raises(ValueError, match="run_id"):
            make_uploader(tmp_path, host_id="host-a", run_id=".")

    def test_temp_name_hashes_long_basename(self, tmp_path):
        """超长 basename 使用哈希截断，避免超过文件名限制"""
        uploader = make_uploader(tmp_path, host_id="host-a", run_id="deadbeef")
        name = uploader.temp_name("x" * 300 + ".JPG")
        assert len(name) <= 200
        assert name.startswith("host-a-deadbeef-")
        assert name.endswith(".JPG")

    def test_ensure_final_dir_creates_month_directory(self, tmp_path):
        """monthly 布局创建 YYYY-MM 目录"""
        uploader = make_uploader(tmp_path)
        with patch.object(uploader, "_ensure_remote_dir", return_value=True) as ensure:
            assert uploader._ensure_final_dir("2026-12/a.JPG") is True
        ensure.assert_called_once_with("/photos/2026-12")

    def test_ensure_final_dir_skips_flat_root(self, tmp_path):
        """flat 布局不需要额外创建目录"""
        uploader = make_uploader(tmp_path)
        with patch.object(uploader, "_ensure_remote_dir") as ensure:
            assert uploader._ensure_final_dir("a.JPG") is True
        ensure.assert_not_called()

    def test_existing_monthly_target_checks_full_path(self, tmp_path):
        """冲突复用必须用完整远端路径查询大小和哈希"""
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
        first = tmp_path / "a.JPG"
        second = tmp_path / "b.JPG"
        first.write_bytes(b"a")
        second.write_bytes(b"bb")

        items = uploader._coerce_items([(first, "a.JPG"), (second, "b.JPG")])

        assert [item.remote_name for item in items] == ["a.JPG", "b.JPG"]
        assert items[1].size == 2

    def test_batch_empty(self, tmp_path):
        """空批次不执行任何命令"""
        uploader = make_uploader(tmp_path)
        assert uploader.upload_files_batch_detailed([]) == []

    def test_upload_file_uses_local_size(self, tmp_path):
        """单文件上传从本地文件读取大小"""
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
        with patch.object(
            uploader,
            "_upload_one_item",
            return_value=MagicMock(success=False, error="missing"),
        ):
            assert uploader.upload_file(tmp_path / "missing.JPG", "a.JPG") is False

    def test_move_temp_to_final_existing_is_failure(self, tmp_path):
        """兼容方法在目标存在时拒绝覆盖"""
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
        with patch.object(
            uploader,
            "_try_place_no_overwrite",
            return_value=("error", "boom"),
        ):
            assert uploader._move_temp_to_final("/a.temp", "/a") == (False, "boom")

    def test_coerce_items_missing_file_uses_zero_size(self, tmp_path):
        """元组中的本地文件不存在时大小为 0"""
        uploader = make_uploader(tmp_path)
        items = uploader._coerce_items([(tmp_path / "missing.JPG", "a.JPG")])
        assert items[0].size == 0

    def test_upload_one_item_catches_unexpected_exception(self, tmp_path):
        """上传流程中的未预期异常转换为失败结果"""
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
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
        uploader = make_uploader(tmp_path)
        with patch.object(uploader.backend, "run_sync") as run_sync:
            uploader._remote_sync_paths([])
        run_sync.assert_not_called()

    def test_photo_result_carries_verification(self, tmp_path):
        """照片级结果携带校验字段"""
        uploader = make_uploader(tmp_path)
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
