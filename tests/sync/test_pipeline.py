"""主程序模块测试"""

from __future__ import annotations

import hashlib
import logging
import os
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from nas_photosync.app.config import Config
from nas_photosync.app.runner import run
from nas_photosync.core.capture import ResolvedCapture
from nas_photosync.core.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.media.scanner import PhotoFile
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.source.lifecycle import maybe_eject_card
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.storage.manifest import CardRecord, ManifestEntry, ManifestStore
from nas_photosync.sync.fastskip import FastSkipPlan, normalize_relpath
from nas_photosync.sync.pipeline import SyncDeps, SyncPipeline, SyncRequest
from nas_photosync.target.uploader import UploadResult
from tests.sync.factories import make_card, make_pipeline
from tests.sync.factories import make_photo as make_factory_photo


def h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _resolved_for(candidates):
    """为任意数量候选返回固定的上海时间解析结果"""
    item = ResolvedCapture(
        captured_local=datetime(2026, 12, 1, 17, 12, 30),
        captured_at_utc=datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC),
        utc_offset_minutes=480,
        time_source="exif",
        offset_source="exif_offset",
    )
    return [item for _candidates in candidates]


def make_photo(tmp_path, value: str = "a") -> PhotoFile:
    path = tmp_path / f"{value}.JPG"
    path.write_bytes(b"x" * 100)
    return PhotoFile(
        path=path,
        filename=f"{value}.JPG",
        size=100,
        modification_time=1000.0,
        content_hash=h(value),
        capture_local=datetime(2026, 12, 1, 17, 12, 30),
        time_source="exif",
    )


def make_result(photo: PhotoFile, success: bool = True) -> UploadResult:
    return UploadResult(
        photo=photo,
        remote_name=f"20261201_171230_000_{photo.filename}",
        success=success,
        error=None if success else "upload failed",
        capture=ResolvedCapture(
            captured_local=datetime(2026, 12, 1, 17, 12, 30),
            captured_at_utc=datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC),
            utc_offset_minutes=480,
            time_source="exif",
            offset_source="exif_offset",
        ),
        verified=True,
        verification="none",
    )


@pytest.fixture
def mock_config(tmp_path, monkeypatch):
    """创建测试配置"""
    config_path = tmp_path / "config.yaml"
    config = Config(config_path=str(config_path))

    card_root = tmp_path / "sd_card"
    config.card_root = card_root
    monkeypatch.setattr(
        "nas_photosync.sync.discovery.list_candidate_mounts",
        lambda *args, **kwargs: [config.card_root],
    )
    config._config["state"]["database"] = str(tmp_path / "cache.db")
    config._config["state"]["ledger_dir"] = str(tmp_path / "ledger")
    config._config["state"]["outbox_dir"] = str(tmp_path / "outbox")
    config._config["ledger"]["remote_path"] = "/ledger"
    config._config["destination"]["sftp"]["host"] = "test.host"
    config._config["destination"]["sftp"]["port"] = 22
    config._config["destination"]["sftp"]["username"] = "testuser"
    config._config["destination"]["sftp"]["key_path"] = str(tmp_path / "key")
    config._config["destination"]["photos_root"] = "/photos"
    config._config["destination"]["ledger_root"] = "/ledger"
    config._config["logging"]["file"] = str(tmp_path / "test.log")
    config._config["logging"]["level"] = "INFO"
    config._config["feedback"]["sound"]["mode"] = "off"
    config._config["feedback"]["notifications"]["mode"] = "off"
    config._config["transfer"]["strategy"] = "direct"
    return config


class TestRun:
    """主程序运行测试"""

    def _patch_common(self, mock_config):
        return (
            patch("nas_photosync.app.runner.Config", return_value=mock_config),
            patch(
                "nas_photosync.app.runtime.SSHConfig.check_known_host",
                return_value=True,
            ),
            patch(
                "nas_photosync.app.runtime.LedgerClient.flush_outbox", return_value=0
            ),
            patch("nas_photosync.app.runtime.LedgerClient.pull", return_value=0),
            patch("nas_photosync.app.runtime.LedgerClient.append", return_value=[]),
            patch.multiple(
                "nas_photosync.app.runtime.UploadEngine",
                test_connection=MagicMock(return_value=True),
                check_target_writable=MagicMock(return_value="writable"),
                cleanup_stale_temp=MagicMock(return_value=0),
                remove_temp_files=MagicMock(return_value=0),
            ),
            patch(
                "nas_photosync.app.runtime.CaptureTimeResolver.resolve_batch",
                side_effect=_resolved_for,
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
                "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                return_value=False,
            ),
            patch("nas_photosync.app.runtime.Feedback") as feedback,
        ):
            result = run()
            feedback.return_value.play_failure.assert_called_once()
            assert result.status is SyncStatus.NOT_CAMERA_CARD
            assert result.exit_code == 1

    def test_run_no_new_photos(self, mock_config, tmp_path):
        """没有新照片时播放成功音"""
        photo = make_photo(tmp_path, "a")

        # 预先写入 processed 状态
        store = LedgerStore(mock_config._config["state"]["database"])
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
                    captured_local="2026-12-01T17:12:30",
                    captured_at_utc="2026-12-01T09:12:30Z",
                    utc_offset_minutes=480,
                    time_source="exif",
                    offset_source="exif_offset",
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
                "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                return_value=True,
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                return_value=[photo],
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.calculate_hashes",
                return_value=[photo],
            ),
            patch(
                "nas_photosync.app.runtime.SDCardDetector.unmount_sd_card",
                return_value=True,
            ),
            patch("nas_photosync.app.runtime.Feedback") as feedback,
        ):
            result = run()
            feedback.return_value.play_success.assert_called_once()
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
                    captured_local="2026-12-01T17:12:30",
                    captured_at_utc="2026-12-01T09:12:30Z",
                    utc_offset_minutes=480,
                    time_source="exif",
                    offset_source="exif_offset",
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
                relpath=normalize_relpath(photo_path, card_root),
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
        mock_config._config["fast_skip"]["verify_sample"] = 0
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
                "nas_photosync.sync.discovery.identify_card",
                return_value=CardIdentity(
                    card_id="linux-uuid:test-card",
                    source="linux_uuid",
                    reliable=True,
                ),
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.calculate_hashes",
                return_value=[],
            ) as calculate,
            patch(
                "nas_photosync.app.runtime.SDCardDetector.unmount_sd_card",
                return_value=True,
            ),
            patch("nas_photosync.app.runtime.Feedback") as feedback,
        ):
            result = run(mount_point=card_root)

        assert result.status is SyncStatus.SUCCESS
        assert result.uploaded == 0
        calculate.assert_called_once_with([])
        feedback.return_value.play_success.assert_called_once()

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
                    captured_local="2026-12-01T17:12:30",
                    captured_at_utc="2026-12-01T09:12:30Z",
                    utc_offset_minutes=480,
                    time_source="exif",
                    offset_source="exif_offset",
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

        mock_config._config["fast_skip"]["verify_sample"] = 0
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
                "nas_photosync.sync.discovery.identify_card",
                return_value=CardIdentity(
                    card_id="linux-uuid:test-card",
                    source="linux_uuid",
                    reliable=True,
                ),
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.read_exif_datetime",
                return_value=datetime(2026, 12, 1, 17, 12, 30),
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.calculate_hashes",
                return_value=[],
            ) as calculate,
            patch(
                "nas_photosync.app.runtime.SDCardDetector.unmount_sd_card",
                return_value=True,
            ),
            patch("nas_photosync.app.runtime.Feedback"),
        ):
            result = run(mount_point=card_root)

        assert result.status is SyncStatus.SUCCESS
        calculate.assert_called_once_with([])

        manifest = ManifestStore(mock_config.manifest_path)
        entry = manifest.get_entry(
            "linux-uuid:test-card",
            normalize_relpath(photo_path, card_root),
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
                "nas_photosync.sync.discovery.identify_card",
                return_value=CardIdentity(
                    card_id="linux-uuid:test-card",
                    source="linux_uuid",
                    reliable=True,
                ),
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.calculate_hashes",
                side_effect=fake_hash,
            ) as calculate,
            patch(
                "nas_photosync.app.runtime.SDCardDetector.unmount_sd_card",
                return_value=True,
            ),
            patch("nas_photosync.app.runtime.Feedback"),
        ):
            result = run(mount_point=card_root, full_hash=True)

        assert result.status is SyncStatus.SUCCESS
        assert calculate.call_count == 1
        assert len(calculate.call_args.args[0]) == 1

    def test_run_fast_skip_off_forces_candidate_hash(self, mock_config, tmp_path):
        """配置 fast_skip_known=off 时忽略 L0 并哈希所有照片"""
        card_root, content_hash = self._prepare_fast_skip_card(mock_config, tmp_path)
        mock_config._config["fast_skip"]["known"] = "off"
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
                "nas_photosync.sync.discovery.identify_card",
                return_value=CardIdentity(
                    card_id="linux-uuid:test-card",
                    source="linux_uuid",
                    reliable=True,
                ),
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.calculate_hashes",
                side_effect=fake_hash,
            ) as calculate,
            patch(
                "nas_photosync.app.runtime.SDCardDetector.unmount_sd_card",
                return_value=True,
            ),
            patch("nas_photosync.app.runtime.Feedback"),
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
                "nas_photosync.sync.discovery.identify_card",
                return_value=CardIdentity(
                    card_id="linux-uuid:test-card",
                    source="linux_uuid",
                    reliable=True,
                ),
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.calculate_hashes"
            ) as calculate,
            patch("nas_photosync.app.runtime.SDCardDetector.unmount_sd_card"),
            patch("nas_photosync.app.runtime.Feedback"),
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
                "nas_photosync.sync.discovery.identify_card",
                return_value=CardIdentity(
                    card_id="linux-uuid:test-card",
                    source="linux_uuid",
                    reliable=True,
                ),
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.calculate_hashes"
            ) as calculate,
            patch(
                "nas_photosync.app.runtime.SDCardDetector.unmount_sd_card"
            ) as unmount,
            patch("nas_photosync.app.runtime.Feedback") as feedback,
        ):
            result = run(mount_point=card_root, dry_run=True)

        assert result.status is SyncStatus.SUCCESS
        calculate.assert_not_called()
        unmount.assert_not_called()
        feedback.return_value.play_success.assert_called_once()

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
            patch("nas_photosync.app.runtime.LedgerClient.append") as append,
            patches[5],
            patches[6],
            patch(
                "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                return_value=True,
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                return_value=[photo],
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.calculate_hashes",
                return_value=[photo],
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.read_exif_from_photos",
                return_value=[photo],
            ),
            patch(
                "nas_photosync.app.runtime.UploadEngine.upload_files_detailed",
                return_value=[result],
            ),
            patch("nas_photosync.app.runtime.SDCardDetector.unmount_sd_card"),
            patch("nas_photosync.app.runtime.Feedback") as feedback,
        ):
            result = run()
            append.assert_called_once()
            events = append.call_args.args[0]
            assert len(events) == 1
            assert events[0].event == EVENT_UPLOADED
            feedback.return_value.play_success.assert_called_once()
            assert result.status is SyncStatus.SUCCESS
            assert result.uploaded == 1
            assert result.exit_code == 0

    @pytest.mark.skipif(
        os.name != "posix",
        reason="POSIX permission semantics are required",
    )
    def test_run_untrusted_cache_rebuilds_and_does_not_skip_or_persist(
        self, mock_config, tmp_path
    ):
        """缓存权限异常时丢弃注入 processed 行、重新上传且不写已验证清单"""
        card_root = Path(mock_config.card_root)
        dcf = card_root / "DCIM" / "100NZ502"
        dcf.mkdir(parents=True)
        photo_path = dcf / "DSC_0001.JPG"
        content = b"injected-processed-photo"
        photo_path.write_bytes(content)
        content_hash = hashlib.sha256(content).hexdigest()

        store = LedgerStore(mock_config.database["path"])
        store.apply_events(
            [
                LedgerEvent(
                    event=EVENT_UPLOADED,
                    hash=content_hash,
                    rev=1,
                    host="evil",
                    ts=utc_now_iso(),
                    name="evil.JPG",
                    size=len(content),
                    src="DSC_0001.JPG",
                    captured_local="2026-12-01T17:12:30",
                    captured_at_utc="2026-12-01T09:12:30Z",
                    utc_offset_minutes=480,
                    time_source="exif",
                    offset_source="exif_offset",
                )
            ]
        )
        store.close()
        cache_path = Path(mock_config.database["path"])
        os.chmod(cache_path, 0o644)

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
        manifest.close()

        def fake_hash(photos):
            for item in photos:
                item.content_hash = hashlib.sha256(item.path.read_bytes()).hexdigest()
            return photos

        def fake_upload(photos, *args, **kwargs):
            return [make_result(photos[0])]

        patches = self._patch_common(mock_config)
        with (
            patches[0],
            patches[1],
            patches[2],
            patch(
                "nas_photosync.app.runtime.LedgerClient.pull", return_value=0
            ) as pull,
            patches[4],
            patches[5],
            patches[6],
            patch(
                "nas_photosync.sync.discovery.identify_card",
                return_value=CardIdentity(
                    card_id="linux-uuid:test-card",
                    source="linux_uuid",
                    reliable=True,
                ),
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.calculate_hashes",
                side_effect=fake_hash,
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.read_exif_from_photos",
                side_effect=lambda photos: photos,
            ),
            patch(
                "nas_photosync.app.runtime.UploadEngine.upload_files_detailed",
                side_effect=fake_upload,
            ) as upload,
            patch("nas_photosync.app.runtime.SDCardDetector.unmount_sd_card"),
            patch("nas_photosync.app.runtime.Feedback"),
        ):
            result = run(mount_point=card_root)

        assert result.status is SyncStatus.SUCCESS
        assert result.uploaded == 1
        upload.assert_called_once()
        pull.assert_called_once_with(strict=True, read_only=False)

        reopened = LedgerStore(cache_path)
        try:
            assert reopened.trusted_permissions is True
            assert content_hash not in reopened.processed_hashes()
        finally:
            reopened.close()

        manifest = ManifestStore(mock_config.manifest_path)
        try:
            relpath = normalize_relpath(photo_path, card_root)
            assert manifest.get_entry("linux-uuid:test-card", relpath) is None
        finally:
            manifest.close()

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
            patch("nas_photosync.app.runtime.LedgerClient.append") as append,
            patches[5],
            patches[6],
            patch(
                "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                return_value=True,
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                return_value=[photo],
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.calculate_hashes",
                return_value=[photo],
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.read_exif_from_photos",
                return_value=[photo],
            ),
            patch(
                "nas_photosync.app.runtime.UploadEngine.upload_files_detailed",
                return_value=[result],
            ),
            patch("nas_photosync.app.runtime.SDCardDetector.unmount_sd_card"),
            patch("nas_photosync.app.runtime.Feedback") as feedback,
        ):
            result = run()
            append.assert_not_called()
            feedback.return_value.play_failure.assert_called_once()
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
                "nas_photosync.app.runtime.LedgerClient.pull",
                side_effect=RuntimeError("ledger down"),
            ),
            patches[4],
            patches[5],
            patches[6],
            patch(
                "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                return_value=True,
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                return_value=[photo],
            ),
            patch("nas_photosync.app.runtime.Feedback") as feedback,
        ):
            result = run()
            feedback.return_value.play_failure.assert_called_once()
            assert result.status is SyncStatus.NAS_UNREACHABLE
            assert result.exit_code == 1


def _enter_common_patches(stack: ExitStack, config: Config) -> None:
    """把与具体场景无关的补丁统一压入 ExitStack"""
    stack.enter_context(patch("nas_photosync.app.runner.Config", return_value=config))
    stack.enter_context(
        patch("nas_photosync.app.runtime.SSHConfig.check_known_host", return_value=True)
    )
    stack.enter_context(
        patch("nas_photosync.app.runtime.LedgerClient.flush_outbox", return_value=0)
    )
    stack.enter_context(
        patch("nas_photosync.app.runtime.LedgerClient.pull", return_value=0)
    )
    stack.enter_context(
        patch("nas_photosync.app.runtime.LedgerClient.append", return_value=[])
    )
    stack.enter_context(
        patch.multiple(
            "nas_photosync.app.runtime.UploadEngine",
            test_connection=MagicMock(return_value=True),
            check_target_writable=MagicMock(return_value="writable"),
            cleanup_stale_temp=MagicMock(return_value=0),
            remove_temp_files=MagicMock(return_value=0),
        )
    )
    stack.enter_context(
        patch(
            "nas_photosync.app.runtime.CaptureTimeResolver.resolve_batch",
            side_effect=_resolved_for,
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
                    "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                    return_value=[],
                )
            )
            stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))
            unmount = stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.unmount_sd_card",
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
                patch("nas_photosync.app.runtime.SDCardDetector.find_mount_point")
            )
            detect = stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                    return_value=[],
                )
            )
            stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.unmount_sd_card",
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
                    "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                    return_value=False,
                )
            )
            stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))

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
                    "nas_photosync.app.runtime.UploadEngine.test_connection",
                    return_value=False,
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                    return_value=[photo],
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.calculate_hashes",
                    return_value=[photo],
                )
            )
            stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))
            unmount = stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.unmount_sd_card",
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
                    "nas_photosync.app.runtime.SSHConfig.check_known_host",
                    return_value=False,
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                    return_value=[photo],
                )
            )
            stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))

            result = run()

        assert result.status is SyncStatus.HOST_KEY_MISSING
        assert result.exit_code == 1

    def test_unexpected_exception_returns_error(self, mock_config):
        """未预期异常被记录并转换为 ERROR 结果"""
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                    side_effect=RuntimeError("boom"),
                )
            )
            stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.unmount_sd_card",
                    return_value=True,
                )
            )

            result = run()

        assert result.status is SyncStatus.ERROR
        assert result.exit_code == 1
        assert "boom" in result.message

    def _run_with_eject_policy(self, config: Config, policy: str):
        """在无照片路径上运行一次同步，返回卸载 mock"""
        config._config["source"]["eject"] = policy
        with ExitStack() as stack:
            _enter_common_patches(stack, config)
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                    return_value=[],
                )
            )
            stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))
            unmount = stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.unmount_sd_card",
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
        mock_config._config["source"]["eject"] = "auto"

        with caplog.at_level(logging.WARNING):
            maybe_eject_card(mock_config.eject_after_sync, detector, tmp_path)

        assert "Failed to eject SD card" in caplog.text

    def test_device_name_uses_find_mount_point(self, mock_config, tmp_path):
        """通过设备名查找挂载点并继续同步"""
        card = tmp_path / "by_device"
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            find = stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.find_mount_point",
                    return_value=card,
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                    return_value=[],
                )
            )
            stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.unmount_sd_card",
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
                    "nas_photosync.app.runtime.SDCardDetector.find_mount_point",
                    return_value=None,
                )
            )
            stack.enter_context(
                patch("nas_photosync.sync.pipeline.UDEV_MOUNT_RETRY_TIMEOUT", 0.0)
            )
            stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))

            result = run(device_name="sda1")

        assert result.status is SyncStatus.MOUNT_NOT_FOUND
        assert result.exit_code == 1

    def test_run_accepts_loaded_config(self, mock_config, tmp_path):
        """传入 config 时不再重新读取配置文件"""
        photo = make_photo(tmp_path, "a")
        with (
            patch("nas_photosync.app.runner.Config") as config_cls,
            patch(
                "nas_photosync.app.runtime.SSHConfig.check_known_host",
                return_value=False,
            ),
            patch(
                "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                return_value=True,
            ),
            patch(
                "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                return_value=[photo],
            ),
            patch("nas_photosync.app.runtime.Feedback"),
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
                    "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                    return_value=False,
                )
            )
            check_host = stack.enter_context(
                patch("nas_photosync.app.runtime.SSHConfig.check_known_host")
            )
            pull = stack.enter_context(
                patch("nas_photosync.app.runtime.LedgerClient.pull")
            )
            feedback = stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))

            result = run(mount_point=tmp_path / "usb")

        assert result.status is SyncStatus.NOT_CAMERA_CARD
        assert result.exit_code == 1
        detect.assert_called_once()
        check_host.assert_not_called()
        pull.assert_not_called()
        feedback.return_value.play_failure.assert_called_once()

    def test_udev_non_camera_is_benign_and_silent(self, mock_config, tmp_path):
        """udev 模式非相机卡退出 0 且不响铃"""
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                    return_value=False,
                )
            )
            feedback = stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))

            result = run(mount_point=tmp_path / "usb", udev_mode=True)

        assert result.status is SyncStatus.NOT_CAMERA_CARD
        assert result.exit_code == 0
        feedback.return_value.play_failure.assert_not_called()

    def test_udev_mount_not_found_is_benign(self, mock_config):
        """udev 模式挂载点消失退出 0 且不响铃"""
        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.find_mount_point",
                    return_value=None,
                )
            )
            stack.enter_context(
                patch("nas_photosync.sync.pipeline.UDEV_MOUNT_RETRY_TIMEOUT", 0.0)
            )
            feedback = stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))

            result = run(device_name="sda1", udev_mode=True)

        assert result.status is SyncStatus.MOUNT_NOT_FOUND
        assert result.exit_code == 0
        feedback.return_value.play_failure.assert_not_called()

    def test_run_rejects_config_and_config_path(self, mock_config):
        """config 与 config_path 不能同时指定"""
        with pytest.raises(ValueError):
            run(config=mock_config, config_path="/tmp/other.yaml")

    def test_run_logs_outbox_and_ledger_progress(self, mock_config, tmp_path, caplog):
        """outbox 重试与账本拉取有进展时记录日志"""
        with ExitStack() as stack:
            # 避免 setup_logging 清空 caplog 依赖的根日志 handler
            stack.enter_context(patch("nas_photosync.app.runner.setup_logging"))
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.LedgerClient.flush_outbox",
                    return_value=2,
                )
            )
            stack.enter_context(
                patch("nas_photosync.app.runtime.LedgerClient.pull", return_value=3)
            )
            photo = make_photo(tmp_path, "a")
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                    return_value=[photo],
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.calculate_hashes",
                    return_value=[photo],
                )
            )
            stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))

            with caplog.at_level(logging.INFO):
                run()

        assert "Retried pushing 2 outbox segments" in caplog.text
        assert "Ledger sync complete: 3 new segments" in caplog.text

    def _run_with_local_cache(self, mock_config, tmp_path, stage_result):
        """在本地缓存模式下运行一次同步，返回 staging 替身与调用记录"""
        photo = make_photo(tmp_path, "a")
        mock_config._config["transfer"]["strategy"] = "stage"

        with ExitStack() as stack:
            # 避免 setup_logging 清空 caplog 依赖的根日志 handler
            stack.enter_context(patch("nas_photosync.app.runner.setup_logging"))
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                    return_value=[photo],
                )
            )
            calculate_hashes = stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.calculate_hashes",
                    return_value=[photo],
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.unmount_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))
            stage = stack.enter_context(
                patch(
                    "nas_photosync.sync.pipeline.stage_and_upload",
                    return_value=stage_result,
                )
            )

            result = run()

        return result, stage, calculate_hashes, photo

    def test_run_with_local_cache_uses_staging(self, mock_config, tmp_path):
        """本地缓存模式走暂存流程，不在卡上单独计算哈希"""
        result, stage, calculate_hashes, photo = self._run_with_local_cache(
            mock_config,
            tmp_path,
            SyncResult(
                status=SyncStatus.SUCCESS,
                uploaded=2,
                verified=1,
                size_only=1,
            ),
        )

        assert result.status is SyncStatus.SUCCESS
        assert result.uploaded == 2
        assert result.verified == 1
        assert result.size_only == 1
        stage.assert_called_once()
        calculate_hashes.assert_not_called()
        assert stage.call_args.args[0] == [photo]
        assert stage.call_args.kwargs["udev_mode"] is False
        assert stage.call_args.kwargs["processed"] == set()

    def test_run_with_local_cache_returns_staging_failure(self, mock_config, tmp_path):
        """暂存阶段返回失败时原样作为最终结果"""
        result, stage, _, _ = self._run_with_local_cache(
            mock_config,
            tmp_path,
            SyncResult(status=SyncStatus.UPLOAD_FAILED, uploaded=1, failed=1),
        )

        assert result.status is SyncStatus.UPLOAD_FAILED
        assert result.failed == 1
        stage.assert_called_once()

    def test_direct_mode_does_not_create_cache_dir(self, mock_config, tmp_path):
        """直传模式不创建本地 staging 目录"""
        photo = make_photo(tmp_path, "a")
        cache_dir = tmp_path / "cache"
        mock_config._config["transfer"]["strategy"] = "direct"
        mock_config._config["cache"]["dir"] = str(cache_dir)

        with ExitStack() as stack:
            _enter_common_patches(stack, mock_config)
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.SDCardDetector.detect_camera_sd_card",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.scan_directory",
                    return_value=[photo],
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.calculate_hashes",
                    return_value=[photo],
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.PhotoScanner.read_exif_from_photos",
                    return_value=[photo],
                )
            )
            stack.enter_context(
                patch(
                    "nas_photosync.app.runtime.UploadEngine.upload_files_detailed",
                    return_value=[make_result(photo)],
                )
            )
            stack.enter_context(
                patch("nas_photosync.app.runtime.SDCardDetector.unmount_sd_card")
            )
            stack.enter_context(patch("nas_photosync.app.runtime.Feedback"))

            result = run()

        assert result.status is SyncStatus.SUCCESS
        assert cache_dir.exists() is False


def _set_performance(pipeline, cache_dir: Path, **overrides) -> None:
    """写入真实的 performance 配置字典"""
    performance = {
        "use_local_cache": True,
        "cache_dir": str(cache_dir),
        "max_cache_size_gb": 20.0,
        "cache_min_free_gb": 0.0,
    }
    performance.update(overrides)
    pipeline.deps.config.performance = performance


def test_empty_candidates_and_non_dict_performance(tmp_path):
    """没有候选或配置不可用时保持 staging"""
    pipeline = make_pipeline()
    assert pipeline._cache_can_hold_candidates([]) is True
    pipeline.deps.config.performance = "not-a-dict"
    assert pipeline._cache_can_hold_candidates([make_factory_photo(tmp_path)]) is True


def test_largest_file_exceeding_cache_falls_back(tmp_path):
    """单文件超过有效缓存上限时返回 False"""
    pipeline = make_pipeline()
    _set_performance(
        pipeline,
        tmp_path / "cache",
        max_cache_size_gb=1e-9,
    )
    photo = make_factory_photo(tmp_path)
    photo.size = 10 * 1024**2
    assert pipeline._cache_can_hold_candidates([photo]) is False


def test_reserved_space_exhausts_cache(tmp_path):
    """可用空间减去保留空间不大于 0 时返回 False"""
    pipeline = make_pipeline()
    _set_performance(
        pipeline,
        tmp_path / "cache",
        cache_min_free_gb=10**9,
    )
    assert pipeline._cache_can_hold_candidates([make_factory_photo(tmp_path)]) is False


def test_cache_dir_error_falls_back(tmp_path):
    """缓存目录不可用时自动直传"""
    pipeline = make_pipeline()
    blocker = tmp_path / "blocker"
    blocker.write_text("file", encoding="utf-8")
    _set_performance(pipeline, blocker / "cache")
    assert pipeline._cache_can_hold_candidates([make_factory_photo(tmp_path)]) is False


def test_invalid_numeric_config_uses_defaults(tmp_path):
    """非法缓存数值回退默认，不阻断同步"""
    pipeline = make_pipeline()
    _set_performance(
        pipeline,
        tmp_path / "cache",
        max_cache_size_gb="bad",
        cache_min_free_gb="bad",
    )
    assert pipeline._cache_can_hold_candidates([make_factory_photo(tmp_path)]) is True


def test_run_falls_back_to_direct_when_video_exceeds_cache(tmp_path, monkeypatch):
    """流水线在候选超过缓存时直接走直传分支"""
    from unittest.mock import MagicMock

    from nas_photosync.core.results import SyncResult, SyncStatus
    from nas_photosync.sync.fastskip_models import FastSkipPlan
    from tests.sync.factories import make_card

    pipeline = make_pipeline()
    _set_performance(
        pipeline,
        tmp_path / "cache",
        max_cache_size_gb=1e-9,
    )
    photo = make_factory_photo(tmp_path, "video.mp4")
    photo.size = 10 * 1024**2
    plan = FastSkipPlan.candidates_only([photo], reason="test")
    pipeline._resolve_mount = lambda: (tmp_path, None)
    pipeline.deps.scanner.scan_directory.return_value = [photo]
    pipeline._prepare_ledger = lambda: None
    pipeline._preflight_target = lambda: None
    pipeline._identify_card = lambda _mount: make_card()
    pipeline._build_plan = lambda *_args: plan
    pipeline._verify_samples = lambda *_args: (plan, False)
    pipeline._stage_and_upload = MagicMock()
    pipeline._direct_upload = MagicMock(
        return_value=SyncResult(status=SyncStatus.SUCCESS)
    )
    pipeline._same_card_identity = lambda *_args: True

    result = pipeline._run(pipeline._request)

    assert result.status is SyncStatus.SUCCESS
    pipeline._stage_and_upload.assert_not_called()
    pipeline._direct_upload.assert_called_once()


def make_deps(tmp_path, *, lifecycle_hooks=None) -> SyncDeps:
    """构造一组全部为替身的同步依赖"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    return SyncDeps(
        config=config,
        detector=MagicMock(),
        scanner=MagicMock(),
        uploader=MagicMock(),
        feedback=MagicMock(),
        renamer=MagicMock(),
        resolver=MagicMock(),
        backend=MagicMock(),
        paths=MagicMock(),
        host_id="test-host",
        store_factory=MagicMock(),
        ledger_factory=MagicMock(),
        manifest_factory=MagicMock(return_value=None),
        lifecycle_hooks=lifecycle_hooks,
    )


class RecordingLifecycleSink:
    """记录生命周期事件调用的测试替身"""

    def __init__(self, log: list[str] | None = None) -> None:
        """保存调用日志与事件记录"""
        self.log = log if log is not None else []
        self.started: list[dict[str, object]] = []
        self.ejected: list[dict[str, object]] = []

    def emit_started(self, *, mount_point: Path, device: str | None) -> None:
        """记录 started 事件"""
        self.started.append({"mount_point": mount_point, "device": device})
        self.log.append("started")

    def emit_ejected(self, *, mount_point: Path, device: str | None) -> None:
        """记录 ejected 事件"""
        self.ejected.append({"mount_point": mount_point, "device": device})
        self.log.append("ejected")


class TestSyncPipelineDeps:
    """通过注入依赖测试流水线分支"""

    def test_no_candidate_mount_returns_not_camera(self, tmp_path):
        """没有候选卷时返回非相机卡并播放失败音"""
        deps = make_deps(tmp_path)
        pipeline = SyncPipeline(deps)

        with patch(
            "nas_photosync.sync.discovery.list_candidate_mounts", return_value=[]
        ):
            result = pipeline.run(SyncRequest())

        assert result.status is SyncStatus.NOT_CAMERA_CARD
        deps.feedback.play_failure.assert_called_once()
        deps.feedback.notify_started.assert_not_called()
        deps.store_factory.return_value.close.assert_called_once()

    def test_explicit_mount_rejected_by_detector(self, tmp_path):
        """显式挂载点被检测器拒绝时返回非相机卡"""
        deps = make_deps(tmp_path)
        deps.detector.detect_camera_sd_card.return_value = False
        pipeline = SyncPipeline(deps)

        result = pipeline.run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.NOT_CAMERA_CARD
        assert result.mount_point == tmp_path
        deps.feedback.play_failure.assert_called_once()

    def test_udev_mode_suppresses_failure_sound(self, tmp_path):
        """udev 模式下非相机卡是良性跳过且不响铃"""
        deps = make_deps(tmp_path)
        deps.detector.detect_camera_sd_card.return_value = False
        pipeline = SyncPipeline(deps)

        result = pipeline.run(SyncRequest(mount_point=tmp_path, udev_mode=True))

        assert result.status is SyncStatus.NOT_CAMERA_CARD
        assert result.benign is True
        deps.feedback.play_failure.assert_not_called()

    def test_started_and_ejected_notifications(self, tmp_path):
        """识别到相机卡后发送开始通知，卸载成功后发送卸载通知"""
        deps = make_deps(tmp_path)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []
        pipeline = SyncPipeline(deps)

        result = pipeline.run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.NO_PHOTOS
        deps.feedback.notify_started.assert_called_once_with(tmp_path)
        deps.feedback.notify_ejected.assert_called_once_with(tmp_path)

    def test_eject_notification_skipped_when_unmount_fails(self, tmp_path):
        """卸载失败时不发送卸载通知"""
        deps = make_deps(tmp_path)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []
        deps.detector.unmount_sd_card.return_value = False
        pipeline = SyncPipeline(deps)

        pipeline.run(SyncRequest(mount_point=tmp_path))

        deps.feedback.notify_ejected.assert_not_called()

    def test_dry_run_sends_started_but_not_ejected(self, tmp_path):
        """dry-run 发送开始通知，但不卸载也不发卸载通知"""
        deps = make_deps(tmp_path)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []
        pipeline = SyncPipeline(deps)

        pipeline.run(SyncRequest(mount_point=tmp_path, dry_run=True))

        deps.feedback.notify_started.assert_called_once_with(tmp_path)
        deps.feedback.notify_ejected.assert_not_called()
        deps.detector.unmount_sd_card.assert_not_called()

    def test_never_policy_sends_started_but_not_ejected(self, tmp_path):
        """never 策略下不卸载，也不发送卸载通知"""
        deps = make_deps(tmp_path)
        deps.config._config["source"]["eject"] = "never"
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []
        pipeline = SyncPipeline(deps)

        pipeline.run(SyncRequest(mount_point=tmp_path))

        deps.feedback.notify_started.assert_called_once_with(tmp_path)
        deps.feedback.notify_ejected.assert_not_called()
        deps.detector.unmount_sd_card.assert_not_called()

    def test_card_id_off_skips_platform_identity(self, tmp_path):
        """source.card_id: off 时不调用平台卡片标识"""
        deps = make_deps(tmp_path)
        deps.config._config["source"]["card_id"] = "off"
        pipeline = SyncPipeline(deps)

        card = pipeline._identify_card(tmp_path)

        assert card.card_id is None
        assert card.source == "disabled"


class TestLifecycleEvents:
    """started / ejected 生命周期事件触发矩阵"""

    def test_non_camera_card_triggers_no_lifecycle_events(self, tmp_path):
        """非相机卡不触发 started/ejected"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.detect_camera_sd_card.return_value = False

        result = SyncPipeline(deps).run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.NOT_CAMERA_CARD
        assert result.ejected is False
        assert sink.started == []
        assert sink.ejected == []

    def test_mount_not_found_triggers_no_lifecycle_events(self, tmp_path):
        """设备名找不到挂载点时不触发生命周期事件"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.find_mount_point.return_value = None

        result = SyncPipeline(deps).run(SyncRequest(device_name="sda1"))

        assert result.status is SyncStatus.MOUNT_NOT_FOUND
        assert result.ejected is False
        assert sink.started == []
        assert sink.ejected == []

    def test_dry_run_triggers_no_lifecycle_events(self, tmp_path):
        """dry-run 只产生结果事件，不触发 started/ejected 也不卸载"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []

        result = SyncPipeline(deps).run(SyncRequest(mount_point=tmp_path, dry_run=True))

        assert result.status is SyncStatus.NO_PHOTOS
        assert result.ejected is False
        assert sink.started == []
        assert sink.ejected == []
        deps.feedback.notify_started.assert_called_once_with(tmp_path)
        deps.feedback.notify_ejected.assert_not_called()
        deps.detector.unmount_sd_card.assert_not_called()

    def test_empty_card_emits_started_before_scan_and_marks_ejected(self, tmp_path):
        """空卡在扫描前触发 started，卸载成功后标记 ejected"""
        log: list[str] = []
        sink = RecordingLifecycleSink(log)
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.side_effect = lambda _mount: (
            log.append("scan") or []
        )
        deps.feedback.notify_started.side_effect = lambda _mount: log.append(
            "notify_started"
        )

        result = SyncPipeline(deps).run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.NO_PHOTOS
        assert result.ejected is True
        assert sink.started == [{"mount_point": tmp_path, "device": None}]
        assert sink.ejected == []
        assert log == ["started", "notify_started", "scan"]
        deps.feedback.notify_ejected.assert_called_once_with(tmp_path)

    def test_started_hook_receives_explicit_device_name(self, tmp_path):
        """请求显式提供设备名时 started 载荷携带该设备名"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.find_mount_point.return_value = tmp_path
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []

        result = SyncPipeline(deps).run(SyncRequest(device_name="sda1"))

        assert result.status is SyncStatus.NO_PHOTOS
        assert sink.started == [{"mount_point": tmp_path, "device": "sda1"}]
        assert result.ejected is True

    def test_normal_sync_marks_ejected(self, tmp_path):
        """正常同步路径同样触发 started 并在卸载成功后标记 ejected"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.config._config["transfer"]["strategy"] = "direct"
        deps.detector.detect_camera_sd_card.return_value = True
        photo = make_factory_photo(tmp_path)
        deps.scanner.scan_directory.return_value = [photo]
        pipeline = SyncPipeline(deps)
        pipeline._prepare_ledger = MagicMock(return_value=None)
        pipeline._preflight_target = MagicMock(return_value=None)
        pipeline._identify_card = MagicMock(return_value=make_card())
        pipeline._build_plan = MagicMock(return_value=FastSkipPlan())
        pipeline._verify_samples = MagicMock(return_value=(FastSkipPlan(), False))
        pipeline._direct_upload = MagicMock(
            return_value=SyncResult(
                status=SyncStatus.SUCCESS,
                uploaded=1,
                mount_point=tmp_path,
            )
        )

        result = pipeline.run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.SUCCESS
        assert result.uploaded == 1
        assert result.ejected is True
        assert len(sink.started) == 1
        deps.feedback.notify_ejected.assert_called_once_with(tmp_path)

    def test_failure_after_unmount_success_marks_ejected(self, tmp_path):
        """传递阶段异常转为 ERROR 后仍可在卸载成功时标记 ejected"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.side_effect = RuntimeError("scan broke")

        result = SyncPipeline(deps).run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.ERROR
        assert result.ejected is True
        assert len(sink.started) == 1
        deps.feedback.notify_ejected.assert_called_once_with(tmp_path)

    def test_unmount_failure_does_not_mark_ejected(self, tmp_path):
        """卸载失败时不标记 ejected，也不发送卸载通知"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []
        deps.detector.unmount_sd_card.return_value = False

        result = SyncPipeline(deps).run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.NO_PHOTOS
        assert result.ejected is False
        assert len(sink.started) == 1
        deps.feedback.notify_ejected.assert_not_called()

    def test_eject_never_does_not_mark_ejected(self, tmp_path):
        """source.eject: never 不卸载、不标记 ejected"""
        sink = RecordingLifecycleSink()
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.config._config["source"]["eject"] = "never"
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []

        result = SyncPipeline(deps).run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.NO_PHOTOS
        assert result.ejected is False
        assert len(sink.started) == 1
        deps.detector.unmount_sd_card.assert_not_called()
        deps.feedback.notify_ejected.assert_not_called()

    def test_started_hook_exception_is_isolated(self, tmp_path, caplog):
        """started 钩子异常只记录 warning，不影响同步结果与卸载"""
        sink = MagicMock()
        sink.emit_started.side_effect = RuntimeError("hook boom")
        deps = make_deps(tmp_path, lifecycle_hooks=sink)
        deps.detector.detect_camera_sd_card.return_value = True
        deps.scanner.scan_directory.return_value = []

        with caplog.at_level(logging.WARNING):
            result = SyncPipeline(deps).run(SyncRequest(mount_point=tmp_path))

        assert result.status is SyncStatus.NO_PHOTOS
        assert result.ejected is True
        deps.feedback.notify_started.assert_called_once_with(tmp_path)
        assert "Failed to emit started hook event: hook boom" in caplog.text


class TestPrepareLedger:
    """账本准备阶段测试"""

    def test_prepare_ledger_warns_when_other_hosts_share_ledger(self, caplog):
        """发现其他主机共享账本时记录多主机告警"""
        pipeline = make_pipeline()
        pipeline._store = MagicMock()
        pipeline._ledger = MagicMock()
        pipeline.deps.backend.check_known_host.return_value = True
        pipeline._ledger.flush_outbox.return_value = 0
        pipeline._ledger.pull.return_value = 0
        pipeline._ledger.known_host_ids.return_value = {"host-1", "host-2"}
        pipeline._store.processed_hashes.return_value = set()
        pipeline._store.processed_metadata.return_value = []

        with caplog.at_level("WARNING"):
            result = pipeline._prepare_ledger()

        assert result is None
        assert "Multiple hosts share this ledger" in caplog.text

    def test_prepare_ledger_silent_with_single_host(self, caplog):
        """只有本机主机时不输出多主机告警"""
        pipeline = make_pipeline()
        pipeline._store = MagicMock()
        pipeline._ledger = MagicMock()
        pipeline.deps.backend.check_known_host.return_value = True
        pipeline._ledger.flush_outbox.return_value = 0
        pipeline._ledger.pull.return_value = 0
        pipeline._ledger.known_host_ids.return_value = {"host-1"}
        pipeline._store.processed_hashes.return_value = set()
        pipeline._store.processed_metadata.return_value = []

        with caplog.at_level("WARNING"):
            result = pipeline._prepare_ledger()

        assert result is None
        assert "Multiple hosts share this ledger" not in caplog.text

    def test_host_key_missing_keeps_detected_mount_point(self):
        """上传前失败时 JSON 仍应报告已识别的挂载点"""
        pipeline = make_pipeline()
        pipeline._store = MagicMock()
        pipeline._ledger = MagicMock()
        pipeline._detected_mount = Path("/media/card")
        pipeline.deps.backend.check_known_host.return_value = False

        result = pipeline._prepare_ledger()

        assert result is not None
        assert result.status is SyncStatus.HOST_KEY_MISSING
        assert result.mount_point == Path("/media/card")

    def test_nas_unreachable_keeps_detected_mount_point(self):
        """账本拉取失败时保留已识别挂载点"""
        pipeline = make_pipeline()
        pipeline._store = MagicMock()
        pipeline._ledger = MagicMock()
        pipeline._detected_mount = Path("/media/card")
        pipeline.deps.backend.check_known_host.return_value = True
        pipeline._ledger.flush_outbox.return_value = 0
        pipeline._ledger.pull.side_effect = RuntimeError("offline")

        result = pipeline._prepare_ledger()

        assert result is not None
        assert result.status is SyncStatus.NAS_UNREACHABLE
        assert result.mount_point == Path("/media/card")


class TestPreflightTarget:
    """NAS 目标可写性预检测试"""

    def test_unwritable_target_fails(self):
        """明确不可写时返回失败并播放失败音"""
        pipeline = make_pipeline()
        pipeline._detected_mount = Path("/media/card")
        pipeline.deps.uploader.check_target_writable.return_value = "unwritable"

        result = pipeline._preflight_target()

        assert result is not None
        assert result.status is SyncStatus.TARGET_UNWRITABLE
        assert result.exit_code == 1
        assert result.benign is False
        assert result.mount_point == Path("/media/card")
        pipeline.deps.feedback.play_failure.assert_called_once()

    def test_atomic_requirement_unsupported_fails(self):
        """后端缺少强制要求的原子不覆盖能力时在预检阶段拒绝上传"""
        pipeline = make_pipeline()
        pipeline._detected_mount = Path("/media/card")
        pipeline.deps.uploader.check_atomic_requirement.return_value = False

        result = pipeline._preflight_target()

        assert result is not None
        assert result.status is SyncStatus.TARGET_UNSUPPORTED
        assert result.exit_code == 1
        assert result.benign is False
        assert "atomic no-overwrite" in result.message
        assert "transfer.require_atomic_rename" in result.detail
        assert result.mount_point == Path("/media/card")
        pipeline.deps.uploader.check_target_writable.assert_not_called()
        pipeline.deps.feedback.play_failure.assert_called_once()

    def test_writable_target_continues(self):
        """可写时继续同步"""
        pipeline = make_pipeline()
        pipeline.deps.uploader.check_atomic_requirement.return_value = True
        pipeline.deps.uploader.check_target_writable.return_value = "writable"

        assert pipeline._preflight_target() is None
        pipeline.deps.feedback.play_failure.assert_not_called()

    def test_unknown_target_logs_warning(self, caplog):
        """无法判断时只告警并继续"""
        pipeline = make_pipeline()
        pipeline.deps.uploader.check_target_writable.return_value = "unknown"

        with caplog.at_level("WARNING"):
            assert pipeline._preflight_target() is None

        assert "Could not determine whether the NAS target is writable" in caplog.text


class TestCardIdentity:
    """卡片身份比较测试"""

    def test_same_card_id(self):
        """稳定卡标识一致时视为未变化"""
        pipeline = make_pipeline()
        assert pipeline._same_card_identity(make_card(), make_card()) is True

    def test_different_card_id(self):
        """稳定卡标识不同时视为变化"""
        pipeline = make_pipeline()
        assert (
            pipeline._same_card_identity(make_card("card-a"), make_card("card-b"))
            is False
        )

    def test_lost_card_id_is_treated_as_changed(self):
        """之前有稳定卡标识、之后读不到时按变化处理"""
        pipeline = make_pipeline()
        current = CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            label="SD",
            total_bytes=100,
        )
        assert pipeline._same_card_identity(make_card("card-a"), current) is False

    def test_fallback_to_capacity_and_label(self):
        """卡标识不可用时比较容量和卷标"""
        pipeline = make_pipeline()
        first = CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            label="SD",
            total_bytes=100,
        )
        same = CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            label="SD",
            total_bytes=100,
        )
        changed = CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            label="SD",
            total_bytes=200,
        )
        assert pipeline._same_card_identity(first, same) is True
        assert pipeline._same_card_identity(first, changed) is False

    def test_check_before_upload_rejects_changed_card(self):
        """上传前发现换卡时返回 SOURCE_CHANGED"""
        pipeline = make_pipeline()
        pipeline._detected_mount = None
        with patch.object(
            pipeline,
            "_identify_card",
            return_value=make_card("card-b"),
        ):
            result = pipeline._check_card_before_upload(
                Path("/media/sd"), make_card("card-a")
            )

        assert result is not None
        assert result.status is SyncStatus.SOURCE_CHANGED
        assert result.exit_code == 1
        pipeline.deps.feedback.play_failure.assert_called_once()

    def test_direct_upload_stops_when_card_changed_after_hash(self):
        """直传模式在哈希后、上传前发现换卡时不执行上传"""
        pipeline = make_pipeline()
        pipeline._store = MagicMock()
        pipeline._ledger = MagicMock()
        photo = make_factory_photo(Path("/tmp"), "a.JPG")
        early = SyncResult(status=SyncStatus.SOURCE_CHANGED, message="changed")

        with (
            patch.object(pipeline, "_hash_candidates", return_value=([photo], None)),
            patch.object(pipeline, "_check_card_before_upload", return_value=early),
            patch.object(pipeline, "_upload") as upload,
        ):
            result = pipeline._direct_upload(
                Path("/media/sd"),
                make_card(),
                FastSkipPlan(),
                [photo],
                False,
            )

        assert result is early
        upload.assert_not_called()

    def test_check_before_upload_accepts_same_card(self):
        """上传前卡片未变化时继续"""
        pipeline = make_pipeline()
        with patch.object(
            pipeline,
            "_identify_card",
            return_value=make_card(),
        ):
            assert (
                pipeline._check_card_before_upload(Path("/media/sd"), make_card())
                is None
            )

    def test_unknown_identity_is_treated_as_same(self):
        """容量和标识都不可用时不做误报"""
        pipeline = make_pipeline()
        first = CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            label=None,
            total_bytes=None,
        )
        second = CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            label=None,
            total_bytes=None,
        )
        assert pipeline._same_card_identity(first, second) is True


class TestBuildPlan:
    """分类计划测试"""

    def test_build_plan_without_manifest(self, tmp_path):
        """清单不可用时全部作为候选"""
        pipeline = make_pipeline()
        pipeline._manifest = None
        photo = make_factory_photo(tmp_path)
        pipeline._request = SyncRequest(verify_sample=-5)

        plan = pipeline._build_plan(tmp_path, make_card(), [photo])

        assert plan.candidates == [photo]
        assert plan.reasons.get("manifest_unavailable") == 1

    def test_build_plan_with_reasonless_result(self, tmp_path):
        """分类结果没有原因统计时不写 debug 日志"""
        pipeline = make_pipeline()
        pipeline._manifest = MagicMock()
        photo = make_factory_photo(tmp_path)
        expected = FastSkipPlan(candidates=[photo])

        with patch(
            "nas_photosync.sync.planning.classify_photos",
            return_value=expected,
        ):
            plan = pipeline._build_plan(tmp_path, make_card(), [photo])

        assert plan is expected


class TestDryRunPreview:
    """dry-run 目标路径预览测试"""

    def test_empty_plan_logs_no_preview(self, caplog):
        """没有候选照片时不输出逐项预览"""
        pipeline = make_pipeline()
        with caplog.at_level("INFO"):
            pipeline._preview_dry_run(FastSkipPlan())
        assert "no new photos to preview" in caplog.text

    def test_monthly_preview_uses_exif_and_summary(self, tmp_path, caplog):
        """按 EXIF 时间预览月份目录并输出汇总"""
        pipeline = make_pipeline()
        pipeline.deps.renamer = PhotoRenamer(layout="monthly")
        pipeline.deps.uploader.remote_path = "/photos"
        pipeline.deps.scanner.read_exif_datetime.return_value = datetime(
            2026, 12, 1, 17, 12, 30
        )
        photo = make_factory_photo(tmp_path, "DSC_0001.JPG")

        with caplog.at_level("INFO"):
            pipeline._preview_dry_run(FastSkipPlan(candidates=[photo]))

        assert (
            "dry-run: " in caplog.text
            and "-> /photos/2026-12/20261201_171230_000_DSC_0001.JPG" in caplog.text
        )
        assert "target directories: 2026-12: 1" in caplog.text

    def test_exif_failure_falls_back_to_mtime(self, tmp_path, caplog):
        """EXIF 读取失败时回退 mtime，不中断预览"""
        pipeline = make_pipeline()
        pipeline.deps.renamer = PhotoRenamer(layout="monthly")
        pipeline.deps.uploader.remote_path = "/photos"
        pipeline.deps.scanner.read_exif_datetime.side_effect = RuntimeError("bad exif")
        photo = make_factory_photo(tmp_path, "DSC_0001.JPG")

        with caplog.at_level("DEBUG"):
            pipeline._preview_dry_run(FastSkipPlan(candidates=[photo]))

        assert "failed to read EXIF" in caplog.text
        assert "target directories:" in caplog.text

    def test_rename_failure_skips_item(self, tmp_path, caplog):
        """生成目标名失败时跳过该文件并告警"""
        pipeline = make_pipeline()
        pipeline.deps.renamer.rename_photo.side_effect = ValueError("bad name")
        pipeline.deps.scanner.read_exif_datetime.return_value = None
        photo = make_factory_photo(tmp_path, "DSC_0001.JPG")

        with caplog.at_level("INFO"):
            pipeline._preview_dry_run(FastSkipPlan(candidates=[photo]))

        assert "cannot preview target" in caplog.text

    def test_preview_is_truncated(self, tmp_path, caplog):
        """候选超过上限时只输出前 N 条并说明剩余数量"""
        pipeline = make_pipeline()
        pipeline.deps.renamer = PhotoRenamer(layout="flat")
        pipeline.deps.uploader.remote_path = "/photos"
        pipeline.deps.scanner.read_exif_datetime.return_value = datetime(
            2026, 12, 1, 17, 12, 30
        )
        photos = [
            make_factory_photo(tmp_path, f"DSC_{index:04d}.JPG") for index in range(101)
        ]

        with caplog.at_level("INFO"):
            pipeline._preview_dry_run(FastSkipPlan(candidates=photos))

        assert "... and 1 more candidate(s) not shown" in caplog.text


class TestRunCleanup:
    """run 清理阶段异常测试"""

    def test_dry_run_udev_is_silent(self, tmp_path):
        """udev dry-run 不播放成功提示音"""
        pipeline = make_pipeline()
        request = SyncRequest(dry_run=True, udev_mode=True)
        pipeline._request = request
        pipeline._resolve_mount = MagicMock(return_value=(tmp_path, None))
        pipeline.deps.scanner.scan_directory.return_value = [
            make_factory_photo(tmp_path)
        ]
        pipeline._prepare_ledger = MagicMock(return_value=None)
        pipeline._identify_card = MagicMock(return_value=make_card())
        pipeline._build_plan = MagicMock(return_value=FastSkipPlan())

        result = pipeline._run(request)

        assert result.status is SyncStatus.SUCCESS
        assert result.message.startswith("dry-run:")
        pipeline.deps.feedback.play_success.assert_not_called()

    def test_manifest_close_failure_is_logged(self, caplog):
        """清单关闭失败不掩盖主结果"""
        import logging

        pipeline = make_pipeline()
        pipeline.deps.config.fast_skip_known = "auto"
        pipeline.deps.store_factory.return_value = MagicMock()
        manifest = MagicMock()
        manifest.close.side_effect = RuntimeError("close failed")
        pipeline.deps.manifest_factory.return_value = manifest
        pipeline.deps.ledger_factory.return_value = MagicMock()
        expected = SyncResult(status=SyncStatus.SUCCESS)

        with patch.object(pipeline, "_run", return_value=expected):
            with caplog.at_level(logging.WARNING):
                result = pipeline.run(SyncRequest())

        assert result is expected
        assert "Failed to close the manifest" in caplog.text
        pipeline.deps.store_factory.return_value.close.assert_called_once()


def test_prepare_ledger_dry_run_skips_outbox_and_reads_only():
    """dry-run 不 flush outbox，且 pull 使用 read_only=True"""
    pipeline = make_pipeline()
    pipeline._request = SyncRequest(dry_run=True)
    pipeline._store = make_pipeline().deps.store_factory.return_value
    pipeline._ledger = make_pipeline().deps.ledger_factory.return_value
    pipeline._store.processed_hashes.return_value = set()
    pipeline._store.processed_metadata.return_value = []
    pipeline.deps.backend.check_known_host.return_value = True
    pipeline._ledger.pull.return_value = 0
    pipeline._ledger.known_host_ids.return_value = {"host-1"}

    result = pipeline._prepare_ledger()

    assert result is None
    pipeline._ledger.flush_outbox.assert_not_called()
    pipeline._ledger.pull.assert_called_once_with(read_only=True)


def test_prepare_ledger_dry_run_host_key_missing_hints_preview(caplog):
    """dry-run 缺少主机密钥时提示可使用 preview"""
    pipeline = make_pipeline()
    pipeline._request = SyncRequest(dry_run=True)
    pipeline._store = make_pipeline().deps.store_factory.return_value
    pipeline._ledger = make_pipeline().deps.ledger_factory.return_value
    pipeline._detected_mount = Path("/media/card")
    pipeline.deps.backend.check_known_host.return_value = False

    with caplog.at_level(logging.INFO):
        result = pipeline._prepare_ledger()

    assert result is not None
    assert result.status is SyncStatus.HOST_KEY_MISSING
    assert "nasphotosync preview" in caplog.text


def test_prepare_ledger_dry_run_pull_failure_hints_preview(caplog):
    """dry-run 拉取账本失败时提示可使用 preview"""
    pipeline = make_pipeline()
    pipeline._request = SyncRequest(dry_run=True)
    pipeline._store = make_pipeline().deps.store_factory.return_value
    pipeline._ledger = make_pipeline().deps.ledger_factory.return_value
    pipeline._detected_mount = Path("/media/card")
    pipeline.deps.backend.check_known_host.return_value = True
    pipeline._ledger.pull.side_effect = RuntimeError("offline")

    with caplog.at_level(logging.INFO):
        result = pipeline._prepare_ledger()

    assert result is not None
    assert result.status is SyncStatus.NAS_UNREACHABLE
    assert "nasphotosync preview" in caplog.text


def test_prepare_ledger_normal_run_pushes_outbox():
    """非 dry-run 正常推送 outbox 并使用普通 pull"""
    pipeline = make_pipeline()
    pipeline._request = SyncRequest(dry_run=False)
    pipeline._store = make_pipeline().deps.store_factory.return_value
    pipeline._ledger = make_pipeline().deps.ledger_factory.return_value
    pipeline._store.processed_hashes.return_value = set()
    pipeline._store.processed_metadata.return_value = []
    pipeline.deps.backend.check_known_host.return_value = True
    pipeline._ledger.flush_outbox.return_value = 1
    pipeline._ledger.pull.return_value = 0
    pipeline._ledger.known_host_ids.return_value = {"host-1"}

    assert pipeline._prepare_ledger() is None
    pipeline._ledger.flush_outbox.assert_called_once_with()
    pipeline._ledger.pull.assert_called_once_with(read_only=False)
