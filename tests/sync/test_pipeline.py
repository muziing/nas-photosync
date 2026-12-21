"""
主程序模块测试
"""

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
from nas_photosync.core.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.media.scanner import PhotoFile
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.source.lifecycle import maybe_eject_card
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.storage.manifest import CardRecord, ManifestEntry, ManifestStore
from nas_photosync.sync.fastskip import normalize_relpath
from nas_photosync.target.uploader import UploadResult


def h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def make_photo(tmp_path, value: str = "a") -> PhotoFile:
    path = tmp_path / f"{value}.JPG"
    path.write_bytes(b"x" * 100)
    return PhotoFile(
        path=path,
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
                "nas_photosync.app.runtime.TimezoneResolver.batch_resolve_timezones",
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
                    exif_time="2026-12-01T17:12:30",
                    tz="Asia/Shanghai",
                    taken_at="2026-12-01T09:12:30Z",
                    time_source="exif",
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
            "nas_photosync.app.runtime.TimezoneResolver.batch_resolve_timezones",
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
