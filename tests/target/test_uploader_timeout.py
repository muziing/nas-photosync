"""
上传超时与吞吐日志测试

覆盖按文件大小动态计算超时、批次超时汇总、单文件 SFTP 超时参数、
批次超时回退和吞吐日志。
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.target.sftp as sftp_module
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.media.scanner import PhotoFile
from nas_photosync.target.sftp import SSHBackend, SSHConfig
from nas_photosync.target.uploader import (
    BATCH_TIMEOUT_FLOOR_SECONDS,
    UploadEngine,
    UploadItem,
    UploadOutcome,
    UploadTimeouts,
)

_MIB = 1024 * 1024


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


def make_item(tmp_path: Path, size: int = 100, name: str = "a.JPG") -> UploadItem:
    """创建测试上传项"""
    return UploadItem(
        local_path=tmp_path / name,
        remote_name=name,
        size=size,
        content_hash="a" * 64,
    )


def command_result(returncode: int = 0, stdout: str = "NEW") -> MagicMock:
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
        uploader = make_uploader(
            tmp_path,
            timeouts=UploadTimeouts(base_sec=100, min_speed_mib_s=2.0),
        )
        item = make_item(tmp_path, size=4 * 1024 * _MIB)
        assert uploader._file_timeout(item) == 100 + 2048

    def test_batch_timeout_has_floor(self, tmp_path):
        """小批次超时不低于下限"""
        uploader = make_uploader(
            tmp_path,
            timeouts=UploadTimeouts(base_sec=10, min_speed_mib_s=1.0),
        )
        items = [make_item(tmp_path), make_item(tmp_path, name="b.JPG")]
        assert uploader._batch_timeout(items) == BATCH_TIMEOUT_FLOOR_SECONDS

    def test_batch_timeout_sums_file_budgets(self, tmp_path):
        """批次超时汇总逐文件预算并加余量"""
        uploader = make_uploader(
            tmp_path,
            timeouts=UploadTimeouts(base_sec=300, min_speed_mib_s=1.0),
        )
        items = [
            make_item(tmp_path, size=100 * _MIB),
            make_item(tmp_path, size=100 * _MIB, name="b.JPG"),
        ]
        # 单项 400 秒，合计 800 秒，乘 1.2 再加 120 秒
        assert uploader._batch_timeout(items) == 1080

    def test_sftp_uses_computed_timeout(self, tmp_path):
        """单文件 SFTP 上传把计算出的超时传给 subprocess"""
        uploader = make_uploader(
            tmp_path,
            timeouts=UploadTimeouts(base_sec=300, min_speed_mib_s=2.0),
        )
        item = make_item(tmp_path, size=2 * 1024 * _MIB)
        item.local_path.write_bytes(b"x")
        with patch("subprocess.run", return_value=command_result()) as run:
            assert uploader._upload_to_temp(item, "/photos/.temp/a.JPG") == (True, None)

        assert run.call_args.kwargs["timeout"] == 300 + 1024
        assert run.call_args.args[0][0] == "sftp"

    def test_sftp_single_uses_computed_timeout(self, tmp_path, monkeypatch):
        """sftp 单文件上传使用传入的超时"""
        monkeypatch.setattr(sftp_module, "IS_WINDOWS", True)
        uploader = make_uploader(tmp_path)
        (tmp_path / "a.JPG").write_bytes(b"x")
        with patch.object(
            uploader.backend, "run_sftp_batch", return_value=command_result()
        ) as run:
            ok, error = uploader.backend.upload_one_sftp(
                tmp_path / "a.JPG", "/remote", 1234
            )

        assert (ok, error) == (True, None)
        assert run.call_args.kwargs["timeout"] == 1234

    def test_timeout_error_includes_seconds(self, tmp_path):
        """超时错误信息包含实际超时秒数"""
        uploader = make_uploader(
            tmp_path,
            timeouts=UploadTimeouts(mode="fixed", base_sec=42),
        )
        item = make_item(tmp_path)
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
        uploader = make_uploader(tmp_path)
        items = [make_item(tmp_path)]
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
        uploader = make_uploader(tmp_path)
        item = make_item(tmp_path, size=2 * 1024 * _MIB)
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
                uploader.backend, "run_sftp_batch", return_value=command_result()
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
        uploader = make_uploader(tmp_path)
        item = make_item(tmp_path, size=_MIB)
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
        uploader = make_uploader(tmp_path)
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
                photo_timezones={
                    id(photo_a): "Asia/Shanghai",
                    id(photo_b): "Asia/Shanghai",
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
        uploader = make_uploader(
            tmp_path,
            timeouts=UploadTimeouts(mode="fixed", base_sec=42),
        )
        item = make_item(tmp_path)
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
