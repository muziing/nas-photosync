"""
主程序模块测试
"""

from __future__ import annotations

import hashlib
import logging
from contextlib import ExitStack
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from snapsync.app.config import Config
from snapsync.core.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso
from snapsync.core.results import SyncStatus
from snapsync.ledger.client import LedgerPushError
from snapsync.media.scanner import PhotoFile
from snapsync.platforms.cardid import CardIdentity
from snapsync.remote.uploader import UploadResult
from snapsync.storage.ledger_store import LedgerStore
from snapsync.storage.manifest import CardRecord, ManifestEntry, ManifestStore
from snapsync.sync.cache import CachedPhoto
from snapsync.sync.pipeline import (
    _card_capacity_mismatch,
    _dedupe_by_hash,
    _events_from_results,
    _is_full_hash_overdue,
    _maybe_eject_card,
    _process_batch,
    run,
    setup_logging,
)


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

    def test_card_capacity_mismatch(self):
        """同一卡片标识容量明显不同视为克隆/异常卡"""
        record = CardRecord(
            card_id="linux-uuid:test-card",
            identity_source="linux_uuid",
            reliable=True,
            label="SD",
            total_bytes=1000,
            initialized=True,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
        same = CardIdentity(
            card_id="linux-uuid:test-card",
            source="linux_uuid",
            reliable=True,
            total_bytes=1000,
        )
        different = CardIdentity(
            card_id="linux-uuid:test-card",
            source="linux_uuid",
            reliable=True,
            total_bytes=2000,
        )
        assert _card_capacity_mismatch(record, same) is False
        assert _card_capacity_mismatch(record, different) is True

    def test_full_hash_overdue(self):
        """全量哈希提醒间隔判断"""
        assert _is_full_hash_overdue(None, 0) is False
        assert _is_full_hash_overdue(None, 30) is True
        assert _is_full_hash_overdue("2026-12-08T00:00:00Z", 30) is False
        assert _is_full_hash_overdue("2020-01-01T00:00:00Z", 30) is True

    def test_dedupe_skips_photo_without_hash(self, tmp_path):
        """缺少内容哈希的照片在去重阶段被跳过"""
        photo = make_photo(tmp_path, "a")
        photo.content_hash = None
        assert _dedupe_by_hash([photo]) == []

    def test_events_from_results_skips_missing_hash(self, tmp_path):
        """成功结果缺少哈希时不生成事件"""
        store = LedgerStore(tmp_path / "cache.db")
        photo = make_photo(tmp_path, "a")
        photo.content_hash = None
        assert _events_from_results([make_result(photo)], store, "host-1") == []
        store.close()

    @pytest.mark.parametrize(
        "overrides",
        [
            {"remote_name": None},
            {"tz": None},
            {"taken_at": None},
        ],
    )
    def test_events_from_results_skips_incomplete_metadata(self, tmp_path, overrides):
        """远程名、时区或拍摄时间缺失时不生成事件"""
        store = LedgerStore(tmp_path / "cache.db")
        photo = make_photo(tmp_path, "a")
        result = replace(make_result(photo), **overrides)
        assert _events_from_results([result], store, "host-1") == []
        store.close()

    def test_events_from_results_strips_aware_exif_timezone(self, tmp_path):
        """带时区的 EXIF 时间写入账本前去掉 tzinfo"""
        store = LedgerStore(tmp_path / "cache.db")
        photo = make_photo(tmp_path, "a")
        photo.exif_datetime = datetime(2026, 12, 1, 17, 12, 30, tzinfo=UTC)
        events = _events_from_results([make_result(photo)], store, "host-1")
        assert events[0].exif_time == "2026-12-01T17:12:30"
        store.close()

    def test_process_batch_handles_ledger_push_error(self, tmp_path):
        """账本推送失败时仍返回上传统计"""
        photo = make_photo(tmp_path, "a")
        uploader = MagicMock()
        uploader.upload_files_detailed.return_value = [make_result(photo)]
        resolver = MagicMock()
        resolver.batch_resolve_timezones.return_value = {0: "Asia/Shanghai"}
        store = LedgerStore(tmp_path / "cache.db")
        ledger = MagicMock()
        ledger.append.side_effect = LedgerPushError("ledger down")

        success, fail = _process_batch(
            [photo],
            uploader,
            MagicMock(),
            resolver,
            store,
            ledger,
            "host-1",
            1,
        )

        assert (success, fail) == (1, 0)
        store.close()


@pytest.fixture
def mock_config(tmp_path, monkeypatch):
    """创建测试配置"""
    config_path = tmp_path / "config.yaml"
    config = Config(config_path=str(config_path))

    card_root = tmp_path / "sd_card"
    config.card_root = card_root
    monkeypatch.setattr(
        "snapsync.sync.pipeline.list_candidate_mounts",
        lambda _config: [config.card_root],
    )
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


class TestRun:
    """主程序运行测试"""

    def _patch_common(self, mock_config):
        return (
            patch("snapsync.sync.pipeline.Config", return_value=mock_config),
            patch(
                "snapsync.sync.pipeline.SSHConfig.check_known_host", return_value=True
            ),
            patch("snapsync.sync.pipeline.LedgerClient.flush_outbox", return_value=0),
            patch("snapsync.sync.pipeline.LedgerClient.pull", return_value=0),
            patch("snapsync.sync.pipeline.LedgerClient.append", return_value=[]),
            patch(
                "snapsync.sync.pipeline.NASUploader.test_connection", return_value=True
            ),
            patch(
                "snapsync.sync.pipeline.TimezoneResolver.batch_resolve_timezones",
                return_value={0: "Asia/Shanghai"},
            ),
        )

    def test_run_no_sd_card(self, mock_config, tmp_path):
        """没有 SD 卡时播放失败音"""
        mock_config.card_root = tmp_path / "nonexistent"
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
                "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                return_value=False,
            ),
            patch("snapsync.sync.pipeline.AudioNotifier") as notifier,
        ):
            result = run()
            notifier.return_value.play_failure.assert_called_once()
            assert result.status is SyncStatus.NOT_CAMERA_CARD
            assert result.exit_code == 1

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
                "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                return_value=True,
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.scan_directory",
                return_value=[photo],
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.calculate_hashes",
                return_value=[photo],
            ),
            patch(
                "snapsync.sync.pipeline.SDCardDetector.unmount_sd_card",
                return_value=True,
            ),
            patch("snapsync.sync.pipeline.AudioNotifier") as notifier,
        ):
            result = run()
            notifier.return_value.play_success.assert_called_once()
            assert result.status is SyncStatus.SUCCESS
            assert result.exit_code == 0
            assert result.uploaded == 0

    def _prepare_fast_skip_card(self, mock_config, tmp_path):
        """构造一张已建立清单的模拟 SD 卡"""
        card_root = Path(mock_config.card_root)
        dcim = card_root / "DCIM" / "100NZ502"
        dcim.mkdir(parents=True)
        photo_path = dcim / "DSC_0001.JPG"
        content = b"fast-skip-photo-content"
        photo_path.write_bytes(content)
        stat = photo_path.stat()
        content_hash = hashlib.sha256(content).hexdigest()

        store = LedgerStore(mock_config.database["path"])
        store.apply_events(
            [
                LedgerEvent(
                    event=EVENT_UPLOADED,
                    hash=content_hash,
                    rev=1,
                    host="host-1",
                    ts=utc_now_iso(),
                    name="20261201_171230_000_DSC_0001.JPG",
                    size=stat.st_size,
                    src="DSC_0001.JPG",
                    exif_time="2026-12-01T17:12:30",
                    tz="Asia/Shanghai",
                    taken_at="2026-12-01T09:12:30Z",
                    time_source="exif",
                )
            ]
        )
        store.close()

        manifest = ManifestStore(mock_config.manifest_path)
        manifest.upsert_card(
            CardRecord(
                card_id="linux-uuid:test-card",
                identity_source="linux_uuid",
                reliable=True,
                label="SD",
                total_bytes=1024,
                initialized=True,
                first_seen_ts="2026-12-01T00:00:00Z",
                last_seen_ts="2026-12-01T00:00:00Z",
            )
        )
        manifest.upsert_entry(
            ManifestEntry(
                card_id="linux-uuid:test-card",
                relpath="DCIM/100NZ502/DSC_0001.JPG",
                size=stat.st_size,
                mtime_ns=stat.st_mtime_ns,
                content_hash=content_hash,
                source="full_hash",
                verified_ts="2026-12-01T00:00:00Z",
                first_seen_ts="2026-12-01T00:00:00Z",
                last_seen_ts="2026-12-01T00:00:00Z",
            )
        )
        manifest.close()
        return card_root, content_hash

    def test_run_uses_l0_manifest_match(self, mock_config, tmp_path):
        """L0 命中时不计算候选照片哈希"""
        card_root, _ = self._prepare_fast_skip_card(mock_config, tmp_path)
        mock_config._config["performance"]["verify_sample"] = 0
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
                "snapsync.sync.pipeline.identify_card",
                return_value=CardIdentity(
                    card_id="linux-uuid:test-card",
                    source="linux_uuid",
                    reliable=True,
                ),
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.calculate_hashes",
                return_value=[],
            ) as calculate,
            patch(
                "snapsync.sync.pipeline.SDCardDetector.unmount_sd_card",
                return_value=True,
            ),
            patch("snapsync.sync.pipeline.AudioNotifier") as notifier,
        ):
            result = run(mount_point=card_root)

        assert result.status is SyncStatus.SUCCESS
        assert result.uploaded == 0
        calculate.assert_called_once_with([])
        notifier.return_value.play_success.assert_called_once()

    def test_run_uses_l1_ledger_metadata(self, mock_config, tmp_path):
        """L1 命中时只读取 EXIF 头，不计算完整哈希"""
        card_root = Path(mock_config.card_root)
        dcim = card_root / "DCIM" / "101NZ502"
        dcim.mkdir(parents=True)
        photo_path = dcim / "DSC_0001.JPG"
        content = b"l1-photo-content"
        photo_path.write_bytes(content)
        stat = photo_path.stat()
        content_hash = hashlib.sha256(content).hexdigest()

        store = LedgerStore(mock_config.database["path"])
        store.apply_events(
            [
                LedgerEvent(
                    event=EVENT_UPLOADED,
                    hash=content_hash,
                    rev=1,
                    host="host-1",
                    ts=utc_now_iso(),
                    name="20261201_171230_000_DSC_0001.JPG",
                    size=stat.st_size,
                    src="DSC_0001.JPG",
                    exif_time="2026-12-01T17:12:30",
                    tz="Asia/Shanghai",
                    taken_at="2026-12-01T09:12:30Z",
                    time_source="exif",
                )
            ]
        )
        store.close()

        manifest = ManifestStore(mock_config.manifest_path)
        manifest.upsert_card(
            CardRecord(
                card_id="linux-uuid:test-card",
                identity_source="linux_uuid",
                reliable=True,
                label="SD",
                total_bytes=1024,
                initialized=True,
                first_seen_ts="2026-12-01T00:00:00Z",
                last_seen_ts="2026-12-01T00:00:00Z",
            )
        )
        manifest.upsert_entry(
            ManifestEntry(
                card_id="linux-uuid:test-card",
                relpath="DCIM/100NZ502/DSC_0001.JPG",
                size=stat.st_size,
                mtime_ns=1,
                content_hash=content_hash,
                source="full_hash",
                verified_ts="2026-12-01T00:00:00Z",
                first_seen_ts="2026-12-01T00:00:00Z",
                last_seen_ts="2026-12-01T00:00:00Z",
            )
        )
        manifest.close()

        mock_config._config["performance"]["verify_sample"] = 0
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
                "snapsync.sync.pipeline.identify_card",
                return_value=CardIdentity(
                    card_id="linux-uuid:test-card",
                    source="linux_uuid",
                    reliable=True,
                ),
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.read_exif_datetime",
                return_value=datetime(2026, 12, 1, 17, 12, 30),
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.calculate_hashes",
                return_value=[],
            ) as calculate,
            patch(
                "snapsync.sync.pipeline.SDCardDetector.unmount_sd_card",
                return_value=True,
            ),
            patch("snapsync.sync.pipeline.AudioNotifier"),
        ):
            result = run(mount_point=card_root)

        assert result.status is SyncStatus.SUCCESS
        calculate.assert_called_once_with([])

        manifest = ManifestStore(mock_config.manifest_path)
        entry = manifest.get_entry(
            "linux-uuid:test-card",
            "DCIM/101NZ502/DSC_0001.JPG",
        )
        assert entry is not None
        assert entry.content_hash == content_hash
        assert entry.source == "ledger_metadata"
        assert entry.verified_ts is None
        manifest.close()

    def test_run_full_hash_forces_candidate_hash(self, mock_config, tmp_path):
        """--full-hash 会忽略 L0 并哈希所有照片"""
        card_root, _ = self._prepare_fast_skip_card(mock_config, tmp_path)
        patches = self._patch_common(mock_config)

        def fake_hash(photos):
            digest = hashlib.sha256(b"fast-skip-photo-content").hexdigest()
            for photo in photos:
                photo.content_hash = digest
            return photos

        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patch(
                "snapsync.sync.pipeline.identify_card",
                return_value=CardIdentity(
                    card_id="linux-uuid:test-card",
                    source="linux_uuid",
                    reliable=True,
                ),
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.calculate_hashes",
                side_effect=fake_hash,
            ) as calculate,
            patch(
                "snapsync.sync.pipeline.SDCardDetector.unmount_sd_card",
                return_value=True,
            ),
            patch("snapsync.sync.pipeline.AudioNotifier"),
        ):
            result = run(mount_point=card_root, full_hash=True)

        assert result.status is SyncStatus.SUCCESS
        assert calculate.call_count == 1
        assert len(calculate.call_args.args[0]) == 1

    def test_run_fast_skip_off_forces_candidate_hash(self, mock_config, tmp_path):
        """配置 fast_skip_known=off 时忽略 L0 并哈希所有照片"""
        card_root, content_hash = self._prepare_fast_skip_card(mock_config, tmp_path)
        mock_config._config["performance"]["fast_skip_known"] = "off"
        patches = self._patch_common(mock_config)

        def fake_hash(photos):
            for photo in photos:
                photo.content_hash = content_hash
            return photos

        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patch(
                "snapsync.sync.pipeline.identify_card",
                return_value=CardIdentity(
                    card_id="linux-uuid:test-card",
                    source="linux_uuid",
                    reliable=True,
                ),
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.calculate_hashes",
                side_effect=fake_hash,
            ) as calculate,
            patch(
                "snapsync.sync.pipeline.SDCardDetector.unmount_sd_card",
                return_value=True,
            ),
            patch("snapsync.sync.pipeline.AudioNotifier"),
        ):
            result = run(mount_point=card_root)

        assert result.status is SyncStatus.SUCCESS
        assert calculate.call_count == 1
        assert len(calculate.call_args.args[0]) == 1

    def test_run_dry_run_does_not_create_manifest(self, mock_config, tmp_path):
        """清单不存在时，dry-run 不创建空清单文件"""
        card_root = Path(mock_config.card_root)
        dcim = card_root / "DCIM" / "100NZ502"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.JPG").write_bytes(b"dry-run-photo")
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
                "snapsync.sync.pipeline.identify_card",
                return_value=CardIdentity(
                    card_id="linux-uuid:test-card",
                    source="linux_uuid",
                    reliable=True,
                ),
            ),
            patch("snapsync.sync.pipeline.PhotoScanner.calculate_hashes") as calculate,
            patch("snapsync.sync.pipeline.SDCardDetector.unmount_sd_card"),
            patch("snapsync.sync.pipeline.AudioNotifier"),
        ):
            result = run(mount_point=card_root, dry_run=True)

        assert result.status is SyncStatus.SUCCESS
        calculate.assert_not_called()
        assert not mock_config.manifest_path.exists()

    def test_run_dry_run_does_not_hash(self, mock_config, tmp_path):
        """--dry-run 只分类，不计算哈希"""
        card_root, _ = self._prepare_fast_skip_card(mock_config, tmp_path)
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
                "snapsync.sync.pipeline.identify_card",
                return_value=CardIdentity(
                    card_id="linux-uuid:test-card",
                    source="linux_uuid",
                    reliable=True,
                ),
            ),
            patch("snapsync.sync.pipeline.PhotoScanner.calculate_hashes") as calculate,
            patch("snapsync.sync.pipeline.SDCardDetector.unmount_sd_card") as unmount,
            patch("snapsync.sync.pipeline.AudioNotifier") as notifier,
        ):
            result = run(mount_point=card_root, dry_run=True)

        assert result.status is SyncStatus.SUCCESS
        calculate.assert_not_called()
        unmount.assert_not_called()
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
            patch("snapsync.sync.pipeline.LedgerClient.append") as append,
            patches[5],
            patches[6],
            patch(
                "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                return_value=True,
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.scan_directory",
                return_value=[photo],
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.calculate_hashes",
                return_value=[photo],
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.read_exif_from_photos",
                return_value=[photo],
            ),
            patch(
                "snapsync.sync.pipeline.NASUploader.upload_files_detailed",
                return_value=[result],
            ),
            patch("snapsync.sync.pipeline.SDCardDetector.unmount_sd_card"),
            patch("snapsync.sync.pipeline.AudioNotifier") as notifier,
        ):
            result = run()
            append.assert_called_once()
            events = append.call_args.args[0]
            assert len(events) == 1
            assert events[0].event == EVENT_UPLOADED
            notifier.return_value.play_success.assert_called_once()
            assert result.status is SyncStatus.SUCCESS
            assert result.uploaded == 1
            assert result.exit_code == 0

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
            patch("snapsync.sync.pipeline.LedgerClient.append") as append,
            patches[5],
            patches[6],
            patch(
                "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                return_value=True,
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.scan_directory",
                return_value=[photo],
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.calculate_hashes",
                return_value=[photo],
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.read_exif_from_photos",
                return_value=[photo],
            ),
            patch(
                "snapsync.sync.pipeline.NASUploader.upload_files_detailed",
                return_value=[result],
            ),
            patch("snapsync.sync.pipeline.SDCardDetector.unmount_sd_card"),
            patch("snapsync.sync.pipeline.AudioNotifier") as notifier,
        ):
            result = run()
            append.assert_not_called()
            notifier.return_value.play_failure.assert_called_once()
            assert result.status is SyncStatus.UPLOAD_FAILED
            assert result.failed == 1
            assert result.exit_code == 1

    def test_run_ledger_pull_failure(self, mock_config, tmp_path):
        """账本拉取失败时终止"""
        photo = make_photo(tmp_path, "a")
        patches = self._patch_common(mock_config)
        with (
            patches[0],
            patches[1],
            patches[2],
            patch(
                "snapsync.sync.pipeline.LedgerClient.pull",
                side_effect=RuntimeError("ledger down"),
            ),
            patches[4],
            patches[5],
            patches[6],
            patch(
                "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                return_value=True,
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.scan_directory",
                return_value=[photo],
            ),
            patch("snapsync.sync.pipeline.AudioNotifier") as notifier,
        ):
            result = run()
            notifier.return_value.play_failure.assert_called_once()
            assert result.status is SyncStatus.NAS_UNREACHABLE
            assert result.exit_code == 1


def _enter_common_patches(stack: ExitStack, config: Config) -> None:
    """把与具体场景无关的补丁统一压入 ExitStack"""
    stack.enter_context(patch("snapsync.sync.pipeline.Config", return_value=config))
    stack.enter_context(
        patch("snapsync.sync.pipeline.SSHConfig.check_known_host", return_value=True)
    )
    stack.enter_context(
        patch("snapsync.sync.pipeline.LedgerClient.flush_outbox", return_value=0)
    )
    stack.enter_context(
        patch("snapsync.sync.pipeline.LedgerClient.pull", return_value=0)
    )
    stack.enter_context(
        patch("snapsync.sync.pipeline.LedgerClient.append", return_value=[])
    )
    stack.enter_context(
        patch("snapsync.sync.pipeline.NASUploader.test_connection", return_value=True)
    )
    stack.enter_context(
        patch(
            "snapsync.sync.pipeline.TimezoneResolver.batch_resolve_timezones",
            return_value={0: "Asia/Shanghai"},
        )
    )


class TestRunResults:
    """主流程结果化、显式挂载点与卸载策略测试"""

    def test_empty_card_returns_no_photos(self, mock_config):
        """空卡进入同步流程，返回 NO_PHOTOS 且退出码为 0"""
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.PhotoScanner.scan_directory",
                    return_value=[],
                )
            )
            stack.enter_context(patch("snapsync.sync.pipeline.AudioNotifier"))
            unmount = stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.unmount_sd_card",
                    return_value=True,
                )
            )

            result = run()

        assert result.status is SyncStatus.NO_PHOTOS
        assert result.exit_code == 0
        unmount.assert_called_once()

    def test_explicit_mount_point_skips_find_mount_point(self, mock_config, tmp_path):
        """显式挂载点不再调用 find_mount_point，并传递给检测器"""
        custom_mount = tmp_path / "custom_mount"
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            find_mount = stack.enter_context(
                patch("snapsync.sync.pipeline.SDCardDetector.find_mount_point")
            )
            detect = stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.PhotoScanner.scan_directory",
                    return_value=[],
                )
            )
            stack.enter_context(patch("snapsync.sync.pipeline.AudioNotifier"))
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.unmount_sd_card",
                    return_value=True,
                )
            )

            result = run(mount_point=custom_mount)

        find_mount.assert_not_called()
        assert detect.call_args.args[0] == custom_mount
        assert result.mount_point == custom_mount

    def test_device_and_mount_point_are_mutually_exclusive(self, tmp_path):
        """同时指定设备名与挂载点时抛出 ValueError"""
        with pytest.raises(ValueError):
            run(device_name="sda1", mount_point=tmp_path / "sd")

    def test_policy_forwarded_to_detector(self, mock_config, tmp_path):
        """run(policy=...) 会传给检测器"""
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            detect = stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                    return_value=False,
                )
            )
            stack.enter_context(patch("snapsync.sync.pipeline.AudioNotifier"))

            result = run(
                mount_point=tmp_path / "sd",
                policy="strict",
            )

        assert detect.call_args.kwargs["policy"] == "strict"
        assert result.status is SyncStatus.NOT_CAMERA_CARD
        assert result.status is SyncStatus.NOT_CAMERA_CARD

    def test_nas_connection_failure_returns_error_result(self, mock_config, tmp_path):
        """无法连接 NAS 时返回 NAS_UNREACHABLE"""
        photo = make_photo(tmp_path, "a")
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.NASUploader.test_connection",
                    return_value=False,
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.PhotoScanner.scan_directory",
                    return_value=[photo],
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.PhotoScanner.calculate_hashes",
                    return_value=[photo],
                )
            )
            stack.enter_context(patch("snapsync.sync.pipeline.AudioNotifier"))
            unmount = stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.unmount_sd_card",
                    return_value=True,
                )
            )

            result = run()

        assert result.status is SyncStatus.NAS_UNREACHABLE
        assert result.exit_code == 1
        unmount.assert_called_once()

    def test_host_key_missing_returns_error_result(self, mock_config, tmp_path):
        """known_hosts 缺少主机密钥时返回 HOST_KEY_MISSING"""
        photo = make_photo(tmp_path, "a")
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SSHConfig.check_known_host",
                    return_value=False,
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.PhotoScanner.scan_directory",
                    return_value=[photo],
                )
            )
            stack.enter_context(patch("snapsync.sync.pipeline.AudioNotifier"))

            result = run()

        assert result.status is SyncStatus.HOST_KEY_MISSING
        assert result.exit_code == 1

    def test_unexpected_exception_returns_error(self, mock_config):
        """未预期异常被记录并转换为 ERROR 结果"""
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.PhotoScanner.scan_directory",
                    side_effect=RuntimeError("boom"),
                )
            )
            stack.enter_context(patch("snapsync.sync.pipeline.AudioNotifier"))
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.unmount_sd_card",
                    return_value=True,
                )
            )

            result = run()

        assert result.status is SyncStatus.ERROR
        assert result.exit_code == 1
        assert "boom" in result.message

    def _run_with_eject_policy(self, config: Config, policy: str):
        """在无照片路径上运行一次同步，返回卸载 mock"""
        config._config["storage"]["eject_after_sync"] = policy
        with ExitStack() as stack:
            _enter_common_patches(stack, config)
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.PhotoScanner.scan_directory",
                    return_value=[],
                )
            )
            stack.enter_context(patch("snapsync.sync.pipeline.AudioNotifier"))
            unmount = stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.unmount_sd_card",
                    return_value=True,
                )
            )
            run()
        return unmount

    def test_eject_policy_never_does_not_unmount(self, mock_config):
        """never 策略不调用卸载"""
        unmount = self._run_with_eject_policy(mock_config, "never")
        unmount.assert_not_called()

    def test_eject_policy_auto_disallows_sudo(self, mock_config):
        """auto 策略只尝试 udisksctl，不允许 sudo 回退"""
        unmount = self._run_with_eject_policy(mock_config, "auto")
        unmount.assert_called_once()
        assert unmount.call_args.kwargs["allow_sudo"] is False

    def test_eject_policy_always_allows_sudo(self, mock_config):
        """always 策略允许 sudo 回退"""
        unmount = self._run_with_eject_policy(mock_config, "always")
        unmount.assert_called_once()
        assert unmount.call_args.kwargs["allow_sudo"] is True

    def test_maybe_eject_warns_when_unmount_fails(self, mock_config, tmp_path, caplog):
        """卸载失败只记录 warning，不抛出异常"""
        detector = MagicMock()
        detector.unmount_sd_card.return_value = False
        mock_config._config["storage"]["eject_after_sync"] = "auto"

        with caplog.at_level(logging.WARNING):
            _maybe_eject_card(mock_config, detector, tmp_path)

        assert "卸载 SD 卡失败" in caplog.text

    def test_device_name_uses_find_mount_point(self, mock_config, tmp_path):
        """通过设备名查找挂载点并继续同步"""
        card = tmp_path / "by_device"
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            find = stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.find_mount_point",
                    return_value=card,
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.PhotoScanner.scan_directory",
                    return_value=[],
                )
            )
            stack.enter_context(patch("snapsync.sync.pipeline.AudioNotifier"))
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.unmount_sd_card",
                    return_value=True,
                )
            )

            result = run(device_name="sda1")

        find.assert_called_once_with("sda1")
        assert result.status is SyncStatus.NO_PHOTOS
        assert result.mount_point == card

    def test_device_name_not_found_returns_mount_not_found(self, mock_config):
        """设备未挂载时返回 MOUNT_NOT_FOUND"""
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.find_mount_point",
                    return_value=None,
                )
            )
            stack.enter_context(
                patch("snapsync.sync.pipeline.UDEV_MOUNT_RETRY_TIMEOUT", 0.0)
            )
            stack.enter_context(patch("snapsync.sync.pipeline.AudioNotifier"))

            result = run(device_name="sda1")

        assert result.status is SyncStatus.MOUNT_NOT_FOUND
        assert result.exit_code == 1

    def test_run_accepts_loaded_config(self, mock_config, tmp_path):
        """传入 config 时不再重新读取配置文件"""
        photo = make_photo(tmp_path, "a")
        with (
            patch("snapsync.sync.pipeline.Config") as config_cls,
            patch(
                "snapsync.sync.pipeline.SSHConfig.check_known_host", return_value=False
            ),
            patch(
                "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                return_value=True,
            ),
            patch(
                "snapsync.sync.pipeline.PhotoScanner.scan_directory",
                return_value=[photo],
            ),
            patch("snapsync.sync.pipeline.AudioNotifier"),
        ):
            result = run(config=mock_config)

        config_cls.assert_not_called()
        assert result.status is SyncStatus.HOST_KEY_MISSING

    def test_non_camera_does_not_touch_nas(self, mock_config, tmp_path):
        """本地识别失败时不得访问 NAS"""
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            detect = stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                    return_value=False,
                )
            )
            check_host = stack.enter_context(
                patch("snapsync.sync.pipeline.SSHConfig.check_known_host")
            )
            pull = stack.enter_context(
                patch("snapsync.sync.pipeline.LedgerClient.pull")
            )
            notifier = stack.enter_context(
                patch("snapsync.sync.pipeline.AudioNotifier")
            )

            result = run(mount_point=tmp_path / "usb")

        assert result.status is SyncStatus.NOT_CAMERA_CARD
        assert result.exit_code == 1
        detect.assert_called_once()
        check_host.assert_not_called()
        pull.assert_not_called()
        notifier.return_value.play_failure.assert_called_once()

    def test_udev_non_camera_is_benign_and_silent(self, mock_config, tmp_path):
        """udev 模式非相机卡退出 0 且不响铃"""
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                    return_value=False,
                )
            )
            notifier = stack.enter_context(
                patch("snapsync.sync.pipeline.AudioNotifier")
            )

            result = run(mount_point=tmp_path / "usb", udev_mode=True)

        assert result.status is SyncStatus.NOT_CAMERA_CARD
        assert result.exit_code == 0
        notifier.return_value.play_failure.assert_not_called()

    def test_udev_mount_not_found_is_benign(self, mock_config):
        """udev 模式挂载点消失退出 0 且不响铃"""
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.find_mount_point",
                    return_value=None,
                )
            )
            stack.enter_context(
                patch("snapsync.sync.pipeline.UDEV_MOUNT_RETRY_TIMEOUT", 0.0)
            )
            notifier = stack.enter_context(
                patch("snapsync.sync.pipeline.AudioNotifier")
            )

            result = run(device_name="sda1", udev_mode=True)

        assert result.status is SyncStatus.MOUNT_NOT_FOUND
        assert result.exit_code == 0
        notifier.return_value.play_failure.assert_not_called()

    def test_run_rejects_config_and_config_path(self, mock_config):
        """config 与 config_path 不能同时指定"""
        with pytest.raises(ValueError):
            run(config=mock_config, config_path="/tmp/other.yaml")

    def test_run_logs_outbox_and_ledger_progress(self, mock_config, tmp_path, caplog):
        """outbox 重试与账本拉取有进展时记录日志"""
        with ExitStack() as stack:
            # 避免 setup_logging 清空 caplog 依赖的根日志 handler
            stack.enter_context(patch("snapsync.sync.pipeline.setup_logging"))
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.LedgerClient.flush_outbox", return_value=2
                )
            )
            stack.enter_context(
                patch("snapsync.sync.pipeline.LedgerClient.pull", return_value=3)
            )
            photo = make_photo(tmp_path, "a")
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.PhotoScanner.scan_directory",
                    return_value=[photo],
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.PhotoScanner.calculate_hashes",
                    return_value=[photo],
                )
            )
            stack.enter_context(patch("snapsync.sync.pipeline.AudioNotifier"))

            with caplog.at_level(logging.INFO):
                run()

        assert "已重试推送 2 个 outbox 段" in caplog.text
        assert "账本同步完成: 3 个新段" in caplog.text

    def _run_with_local_cache(self, mock_config, tmp_path, batch_result):
        """在本地缓存模式下运行一次同步，返回缓存 mock"""
        photo = make_photo(tmp_path, "a")
        cached = CachedPhoto(
            original_path=photo.path,
            cached_path=photo.path,
            filename=photo.filename,
            size=photo.size,
            modification_time=photo.modification_time,
            content_hash=photo.content_hash,
        )
        cache = MagicMock()
        cache.check_storage.return_value = MagicMock(available_gb=10.0, is_ssd=True)
        cache.calculate_batches.return_value = [[photo]]
        cache.cache_photos.return_value = [cached]
        cache.session_dir = tmp_path / "session"

        mock_config._config["performance"]["use_local_cache"] = True
        mock_config._config["performance"]["cleanup_on_success"] = True

        with ExitStack() as stack:
            # 避免 setup_logging 清空 caplog 依赖的根日志 handler
            stack.enter_context(patch("snapsync.sync.pipeline.setup_logging"))
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.PhotoScanner.scan_directory",
                    return_value=[photo],
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.PhotoScanner.calculate_hashes",
                    return_value=[photo],
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.PhotoScanner.read_exif_from_photos",
                    return_value=[photo],
                )
            )
            stack.enter_context(
                patch("snapsync.sync.pipeline.LocalCache", return_value=cache)
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline._process_batch", return_value=batch_result
                )
            )
            stack.enter_context(
                patch(
                    "snapsync.sync.pipeline.SDCardDetector.unmount_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(patch("snapsync.sync.pipeline.AudioNotifier"))

            result = run()

        return result, cache

    def test_run_with_local_cache_cleans_session_on_success(
        self, mock_config, tmp_path
    ):
        """本地缓存模式上传成功后清理会话"""
        result, cache = self._run_with_local_cache(mock_config, tmp_path, (2, 0))

        assert result.status is SyncStatus.SUCCESS
        assert result.uploaded == 2
        cache.cache_photos.assert_called_once()
        cache.cleanup.assert_called()

    def test_run_with_local_cache_keeps_session_on_failure(
        self, mock_config, tmp_path, caplog
    ):
        """本地缓存模式上传失败时保留会话目录"""
        with caplog.at_level(logging.INFO):
            result, cache = self._run_with_local_cache(mock_config, tmp_path, (1, 1))

        assert result.status is SyncStatus.UPLOAD_FAILED
        assert result.failed == 1
        assert "保留缓存目录" in caplog.text
