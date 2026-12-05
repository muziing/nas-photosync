"""
主程序模块测试
"""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from snapsync.config import Config
from snapsync.database import LedgerStore
from snapsync.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso
from snapsync.main import _dedupe_by_hash, _events_from_results, run, setup_logging
from snapsync.scanner import PhotoFile
from snapsync.uploader import UploadResult


def h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def make_photo(tmp_path, value: str = "a") -> PhotoFile:
    return PhotoFile(
        path=tmp_path / f"{value}.JPG",
        filename=f"{value}.JPG",
        size=100,
        modification_time=1000.0,
        content_hash=h(value),
        exif_datetime=datetime(2026, 12, 1, 17, 12, 30),
    )


def make_result(photo: PhotoFile, success: bool = True) -> UploadResult:
    return UploadResult(
        photo=photo,
        remote_name=f"20261201_171230_000_{photo.filename}",
        success=success,
        error=None if success else "upload failed",
        tz="Asia/Shanghai",
        photo_time=datetime(2026, 12, 1, 17, 12, 30),
        taken_at=datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC),
        time_source="exif",
    )


class TestSetupLogging:
    """日志设置测试"""

    def test_setup_logging_creates_log_file(self, tmp_path):
        """测试日志设置创建日志文件"""
        config_path = tmp_path / "config.yaml"
        log_file = tmp_path / "logs" / "test.log"

        config = Config(config_path=str(config_path))
        config._config["logging"]["file"] = str(log_file)
        config._config["logging"]["level"] = "DEBUG"
        config._config["logging"]["max_size_mb"] = 1
        config._config["logging"]["backup_count"] = 1

        setup_logging(config)

        assert log_file.parent.exists()

    def test_setup_logging_with_different_levels(self, tmp_path):
        """测试不同日志级别"""
        config_path = tmp_path / "config.yaml"
        log_file = tmp_path / "logs" / "test.log"

        config = Config(config_path=str(config_path))
        config._config["logging"]["file"] = str(log_file)
        config._config["logging"]["level"] = "INFO"

        setup_logging(config)
        assert logging.getLogger().level == logging.INFO

        config._config["logging"]["level"] = "WARNING"
        setup_logging(config)
        assert logging.getLogger().level == logging.WARNING


class TestHelpers:
    """辅助函数测试"""

    def test_dedupe_by_hash(self, tmp_path):
        """同一内容只保留第一次出现"""
        first = make_photo(tmp_path, "a")
        duplicate = make_photo(tmp_path, "a")
        other = make_photo(tmp_path, "b")

        result = _dedupe_by_hash([first, duplicate, other])
        assert result == [first, other]

    def test_events_from_results(self, tmp_path):
        """成功结果转换为 uploaded 事件"""
        store = LedgerStore(tmp_path / "cache.db")
        photo = make_photo(tmp_path, "a")
        result = make_result(photo)
        events = _events_from_results([result], store, "host-1")

        assert len(events) == 1
        event = events[0]
        assert event.event == EVENT_UPLOADED
        assert event.hash == photo.content_hash
        assert event.name == result.remote_name
        assert event.tz == "Asia/Shanghai"
        assert event.taken_at == "2026-12-01T09:12:30Z"
        assert event.time_source == "exif"
        store.close()

    def test_events_from_results_skips_failure(self, tmp_path):
        """失败结果不生成事件"""
        store = LedgerStore(tmp_path / "cache.db")
        photo = make_photo(tmp_path, "a")
        result = make_result(photo, success=False)
        assert _events_from_results([result], store, "host-1") == []
        store.close()


class TestRun:
    """主程序运行测试"""

    @pytest.fixture
    def mock_config(self, tmp_path):
        """创建测试配置"""
        config_path = tmp_path / "config.yaml"
        config = Config(config_path=str(config_path))

        config._config["sd_card"]["mount_point"] = str(tmp_path / "sd_card")
        config._config["sd_card"]["photo_pattern"] = "DSC_*.JPG"
        config._config["sd_card"]["min_size_gb"] = 1
        config._config["sd_card"]["max_size_gb"] = 1000
        config._config["database"]["path"] = str(tmp_path / "cache.db")
        config._config["ledger"]["local_dir"] = str(tmp_path / "ledger")
        config._config["ledger"]["outbox_dir"] = str(tmp_path / "outbox")
        config._config["ledger"]["remote_path"] = "/ledger"
        config._config["nas"]["host"] = "test.host"
        config._config["nas"]["port"] = 22
        config._config["nas"]["username"] = "testuser"
        config._config["nas"]["key_path"] = str(tmp_path / "key")
        config._config["nas"]["remote_path"] = "/photos"
        config._config["logging"]["file"] = str(tmp_path / "test.log")
        config._config["logging"]["level"] = "INFO"
        config._config["audio"]["use_pc_speaker"] = False
        config._config["performance"]["use_local_cache"] = False
        return config

    def _patch_common(self, mock_config):
        return (
            patch("snapsync.main.Config", return_value=mock_config),
            patch("snapsync.main.SSHConfig.check_known_host", return_value=True),
            patch("snapsync.main.LedgerClient.flush_outbox", return_value=0),
            patch("snapsync.main.LedgerClient.pull", return_value=0),
            patch("snapsync.main.LedgerClient.append", return_value=[]),
            patch("snapsync.main.NASUploader.test_connection", return_value=True),
            patch(
                "snapsync.main.TimezoneResolver.batch_resolve_timezones",
                return_value={0: "Asia/Shanghai"},
            ),
        )

    def test_run_no_sd_card(self, mock_config, tmp_path):
        """没有 SD 卡时播放失败音"""
        mock_config._config["sd_card"]["mount_point"] = str(tmp_path / "nonexistent")
        patches = self._patch_common(mock_config)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patch(
                "snapsync.main.SDCardDetector.detect_camera_sd_card",
                return_value=False,
            ),
            patch("snapsync.main.AudioNotifier") as notifier,
        ):
            run()
            notifier.return_value.play_failure.assert_called_once()

    def test_run_no_new_photos(self, mock_config, tmp_path):
        """没有新照片时播放成功音"""
        photo = make_photo(tmp_path, "a")

        # 预先写入 processed 状态
        store = LedgerStore(mock_config._config["database"]["path"])
        store.apply_events(
            [
                LedgerEvent(
                    event=EVENT_UPLOADED,
                    hash=photo.content_hash or h("a"),
                    rev=1,
                    host="host-1",
                    ts=utc_now_iso(),
                    name="existing.JPG",
                    size=100,
                    src="existing.JPG",
                    exif_time="2026-12-01T17:12:30",
                    tz="Asia/Shanghai",
                    taken_at="2026-12-01T09:12:30Z",
                    time_source="exif",
                )
            ]
        )
        store.close()

        patches = self._patch_common(mock_config)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patch(
                "snapsync.main.SDCardDetector.detect_camera_sd_card",
                return_value=True,
            ),
            patch(
                "snapsync.main.PhotoScanner.scan_directory",
                return_value=[photo],
            ),
            patch(
                "snapsync.main.PhotoScanner.calculate_hashes",
                return_value=[photo],
            ),
            patch("snapsync.main.AudioNotifier") as notifier,
        ):
            run()
            notifier.return_value.play_success.assert_called_once()

    def test_run_successful_upload(self, mock_config, tmp_path):
        """成功上传并写入账本"""
        photo = make_photo(tmp_path, "a")
        result = make_result(photo)

        patches = self._patch_common(mock_config)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patch("snapsync.main.LedgerClient.append") as append,
            patches[5],
            patches[6],
            patch(
                "snapsync.main.SDCardDetector.detect_camera_sd_card",
                return_value=True,
            ),
            patch(
                "snapsync.main.PhotoScanner.scan_directory",
                return_value=[photo],
            ),
            patch(
                "snapsync.main.PhotoScanner.calculate_hashes",
                return_value=[photo],
            ),
            patch(
                "snapsync.main.PhotoScanner.read_exif_from_photos",
                return_value=[photo],
            ),
            patch(
                "snapsync.main.NASUploader.upload_files_detailed",
                return_value=[result],
            ),
            patch("snapsync.main.SDCardDetector.unmount_sd_card"),
            patch("snapsync.main.AudioNotifier") as notifier,
        ):
            run()
            append.assert_called_once()
            events = append.call_args.args[0]
            assert len(events) == 1
            assert events[0].event == EVENT_UPLOADED
            notifier.return_value.play_success.assert_called_once()

    def test_run_upload_failure(self, mock_config, tmp_path):
        """上传失败时播放失败音"""
        photo = make_photo(tmp_path, "a")
        result = make_result(photo, success=False)

        patches = self._patch_common(mock_config)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patch("snapsync.main.LedgerClient.append") as append,
            patches[5],
            patches[6],
            patch(
                "snapsync.main.SDCardDetector.detect_camera_sd_card",
                return_value=True,
            ),
            patch(
                "snapsync.main.PhotoScanner.scan_directory",
                return_value=[photo],
            ),
            patch(
                "snapsync.main.PhotoScanner.calculate_hashes",
                return_value=[photo],
            ),
            patch(
                "snapsync.main.PhotoScanner.read_exif_from_photos",
                return_value=[photo],
            ),
            patch(
                "snapsync.main.NASUploader.upload_files_detailed",
                return_value=[result],
            ),
            patch("snapsync.main.SDCardDetector.unmount_sd_card"),
            patch("snapsync.main.AudioNotifier") as notifier,
        ):
            run()
            append.assert_not_called()
            notifier.return_value.play_failure.assert_called_once()

    def test_run_ledger_pull_failure(self, mock_config):
        """账本拉取失败时终止"""
        patches = self._patch_common(mock_config)
        with (
            patches[0],
            patches[1],
            patches[2],
            patch(
                "snapsync.main.LedgerClient.pull",
                side_effect=RuntimeError("ledger down"),
            ),
            patches[4],
            patches[5],
            patches[6],
            patch("snapsync.main.AudioNotifier") as notifier,
        ):
            run()
            notifier.return_value.play_failure.assert_called_once()
