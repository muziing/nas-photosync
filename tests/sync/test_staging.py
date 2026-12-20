"""
本地暂存与内联哈希阶段测试

覆盖“候选照片只读一遍源卡”、已处理/重复内容过滤、失败计数、缓存保留策略
和清单写入。
"""

from __future__ import annotations

import hashlib
import logging
import os
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from nas_photosync.core.photo import PhotoFile
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.storage.manifest import ManifestStore
from nas_photosync.sync.batch import BatchStats
from nas_photosync.sync.cache import LocalCache
from nas_photosync.sync.fastskip import FastSkipPlan
from nas_photosync.sync.fastskip_models import normalize_relpath
from nas_photosync.sync.staging import StagingDeps, stage_and_upload

CARD_ID = "linux-uuid:test-card"


def make_card() -> CardIdentity:
    """构造可靠卡片标识"""
    return CardIdentity(
        card_id=CARD_ID,
        source="linux_uuid",
        reliable=True,
        total_bytes=1024,
    )


def make_photo(path: Path) -> PhotoFile:
    """按文件当前状态构造照片对象"""
    stat = path.stat()
    return PhotoFile(
        path=path,
        filename=path.name,
        size=stat.st_size,
        modification_time=stat.st_mtime,
        modification_time_ns=stat.st_mtime_ns,
    )


def write_photo(root: Path, name: str, content: bytes) -> PhotoFile:
    """在卡内写入一张照片并返回照片对象"""
    path = root / "DCIM" / "100CANON" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return make_photo(path)


def make_deps(
    tmp_path: Path,
    *,
    manifest: Any = None,
    cleanup_on_success: bool = True,
    max_cache_size_gb: float = 10.0,
    uploader: Any = None,
) -> StagingDeps:
    """构造暂存阶段依赖"""
    scanner = MagicMock()
    scanner.read_exif_from_photos.side_effect = lambda photos: photos
    if uploader is None:
        uploader = MagicMock()
        uploader.test_connection.return_value = True
        uploader.verify_mode = "size"
    return StagingDeps(
        uploader=uploader,
        renamer=MagicMock(),
        resolver=MagicMock(),
        store=MagicMock(),
        ledger=MagicMock(),
        host_id="host-1",
        scanner=scanner,
        feedback=MagicMock(),
        manifest=manifest,
        journal_dir=None,
        performance={
            "use_local_cache": True,
            "cache_dir": str(tmp_path / "cache"),
            "max_cache_size_gb": max_cache_size_gb,
            "cache_min_free_gb": 0,
            "cache_retention_days": 0,
            "cleanup_on_success": cleanup_on_success,
        },
    )


def run_staging(
    candidates: list[PhotoFile],
    deps: StagingDeps,
    *,
    plan: FastSkipPlan | None = None,
    processed: set[str] | None = None,
    mount_point: Path | None = None,
    udev_mode: bool = False,
    before_upload: Any = None,
    record_manifest_hashes: bool = True,
) -> SyncResult:
    """执行一次暂存与上传，默认把上传阶段替换成空统计"""
    active_plan = plan or FastSkipPlan.candidates_only(
        candidates, reason="test", card=make_card()
    )

    def fake_process(photos, *args, **kwargs):
        """按实际进入上传阶段的照片数返回统计（默认按 size 校验成功）"""
        return BatchStats(
            success=len(photos),
            failed=0,
            verified=0,
            size_only=len(photos),
        )

    with patch(
        "nas_photosync.sync.staging._process_batch", side_effect=fake_process
    ) as process:
        result = stage_and_upload(
            candidates,
            deps=deps,
            plan=active_plan,
            card=make_card(),
            mount_point=mount_point or Path("/card"),
            processed=processed or set(),
            full_hash_effective=False,
            detected_mount=mount_point,
            udev_mode=udev_mode,
            before_upload=before_upload or (lambda: None),
            record_manifest_hashes=record_manifest_hashes,
        )
    result.process = process  # type: ignore[attr-defined]
    return result


def uploaded_names(result: SyncResult) -> list[str]:
    """取出上传阶段收到的文件名"""
    process = result.process  # type: ignore[attr-defined]
    if not process.called:
        return []
    return [photo.filename for photo in process.call_args.args[0]]


class TestStagingReadCount:
    """候选照片只读一遍源卡"""

    def test_each_candidate_read_once_and_hash_matches(self, tmp_path, monkeypatch):
        """每张候选照片只完整读取一次，哈希与内容一致"""
        card = tmp_path / "card"
        first = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        second = write_photo(card, "IMG_0002.JPG", b"B" * 200)
        deps = make_deps(tmp_path)
        monkeypatch.setattr("nas_photosync.sync.cache.disk.is_ssd", lambda path: True)

        reads: Counter[str] = Counter()
        import nas_photosync.sync.cache as cache_module

        real_open_regular = cache_module.open_regular_file

        def counting_open_regular(path, flags, **kwargs):
            if isinstance(path, Path) and card in path.parents:
                reads[path.name] += 1
            return real_open_regular(path, flags, **kwargs)

        monkeypatch.setattr(cache_module, "open_regular_file", counting_open_regular)

        result = run_staging([first, second], deps, mount_point=card)

        assert result.status is SyncStatus.SUCCESS
        assert reads == {"IMG_0001.JPG": 1, "IMG_0002.JPG": 1}
        hashes = [
            photo.content_hash
            for photo in result.process.call_args.args[0]  # type: ignore[attr-defined]
        ]
        assert hashes == [
            hashlib.sha256(b"A" * 100).hexdigest(),
            hashlib.sha256(b"B" * 200).hexdigest(),
        ]

    def test_upload_photo_points_to_cache_copy(self, tmp_path):
        """上传阶段读取 SSD 上的暂存副本，并保留源卡路径"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        deps = make_deps(tmp_path, cleanup_on_success=False)

        result = run_staging([photo], deps, mount_point=card)

        uploaded = result.process.call_args.args[0][0]  # type: ignore[attr-defined]
        assert uploaded.path.is_relative_to(tmp_path / "cache")
        assert uploaded.path.read_bytes() == b"A" * 100
        assert uploaded.source_path == photo.path


class TestStagingFiltering:
    """已处理与重复内容过滤"""

    def test_already_processed_photo_is_discarded(self, tmp_path):
        """已处理照片不落盘、不上传"""
        card = tmp_path / "card"
        old = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        new = write_photo(card, "IMG_0002.JPG", b"B" * 200)
        deps = make_deps(tmp_path, cleanup_on_success=False)
        old_hash = hashlib.sha256(b"A" * 100).hexdigest()

        result = run_staging(
            [old, new],
            deps,
            mount_point=card,
            processed={old_hash},
        )

        assert result.status is SyncStatus.SUCCESS
        assert uploaded_names(result) == ["IMG_0002.JPG"]
        cache_files = list((tmp_path / "cache").rglob("*"))
        remaining = [path.name for path in cache_files if path.is_file()]
        assert len(remaining) == 1
        assert remaining[0].endswith("-IMG_0002.JPG")

    def test_duplicate_content_in_batch_uploaded_once(self, tmp_path):
        """同批次内相同内容只上传一次"""
        card = tmp_path / "card"
        first = write_photo(card, "IMG_0001.JPG", b"same" * 10)
        second = write_photo(card, "IMG_0002.JPG", b"same" * 10)
        deps = make_deps(tmp_path)

        result = run_staging([first, second], deps, mount_point=card)

        assert uploaded_names(result) == ["IMG_0001.JPG"]

    def test_duplicate_content_across_batches_uploaded_once(self, tmp_path):
        """跨批次相同内容只上传一次"""
        card = tmp_path / "card"
        first = write_photo(card, "IMG_0001.JPG", b"same" * 10)
        second = write_photo(card, "IMG_0002.JPG", b"same" * 10)
        deps = make_deps(tmp_path, max_cache_size_gb=1e-9)

        result = run_staging([first, second], deps, mount_point=card)

        assert uploaded_names(result) == ["IMG_0001.JPG"]

    def test_no_new_photos_skips_upload(self, tmp_path):
        """全部已处理时不上传，也不播放成功提示音（udev）"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        deps = make_deps(tmp_path)
        processed = {hashlib.sha256(b"A" * 100).hexdigest()}

        result = run_staging(
            [photo],
            deps,
            mount_point=card,
            processed=processed,
            udev_mode=True,
        )

        assert result.status is SyncStatus.SUCCESS
        assert result.message == "No new photos to upload"
        assert not result.process.called  # type: ignore[attr-defined]
        deps.feedback.play_success.assert_not_called()

    def test_no_new_photos_plays_sound_outside_udev(self, tmp_path):
        """非 udev 模式下没有新照片仍播放成功提示音"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        deps = make_deps(tmp_path)
        processed = {hashlib.sha256(b"A" * 100).hexdigest()}

        run_staging([photo], deps, mount_point=card, processed=processed)

        deps.feedback.play_success.assert_called_once()


class TestStagingFailures:
    """暂存、提交与上传失败"""

    def test_source_changed_counts_as_failure(self, tmp_path, caplog):
        """源文件大小变化计入失败并保留缓存"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        photo.size += 1
        deps = make_deps(tmp_path)

        with caplog.at_level(logging.INFO):
            result = run_staging([photo], deps, mount_point=card)

        assert result.status is SyncStatus.UPLOAD_FAILED
        assert result.failed == 1
        assert "source file" in result.detail
        assert "Keeping cache directory" in caplog.text
        deps.feedback.play_failure.assert_called_once()

    def test_unreadable_source_counts_as_failure(self, tmp_path):
        """源文件缺失时计为失败而不是中断整批"""
        photo = PhotoFile(
            path=tmp_path / "card" / "missing.JPG",
            filename="missing.JPG",
            size=4,
            modification_time=1.0,
        )
        deps = make_deps(tmp_path)

        result = run_staging([photo], deps)

        assert result.status is SyncStatus.UPLOAD_FAILED
        assert result.failed == 1
        assert not result.process.called  # type: ignore[attr-defined]

    def test_commit_failure_counts_as_failure(self, tmp_path, monkeypatch):
        """落盘校验失败时该照片计为失败"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        deps = make_deps(tmp_path)

        def fail_commit(self, staged):
            raise OSError("disk error")

        monkeypatch.setattr(LocalCache, "commit_staged", fail_commit)

        result = run_staging([photo], deps, mount_point=card)

        assert result.status is SyncStatus.UPLOAD_FAILED
        assert result.failed == 1
        assert not result.process.called  # type: ignore[attr-defined]

    def test_duplicate_retried_when_first_commit_fails(self, tmp_path, monkeypatch):
        """首个副本落盘失败时，相同内容的第二个副本仍会尝试上传"""
        card = tmp_path / "card"
        first = write_photo(card, "IMG_0001.JPG", b"same" * 10)
        second = write_photo(card, "IMG_0002.JPG", b"same" * 10)
        deps = make_deps(tmp_path)
        real_commit = LocalCache.commit_staged
        failed_once = False

        def flaky_commit(cache, staged):
            nonlocal failed_once
            if not failed_once:
                failed_once = True
                raise OSError("disk error")
            return real_commit(cache, staged)

        monkeypatch.setattr(LocalCache, "commit_staged", flaky_commit)

        result = run_staging([first, second], deps, mount_point=card)

        assert result.status is SyncStatus.UPLOAD_FAILED
        assert result.failed == 1
        assert uploaded_names(result) == ["IMG_0002.JPG"]

    def test_upload_failure_keeps_cache(self, tmp_path, caplog):
        """上传失败时保留暂存文件便于排查"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        deps = make_deps(tmp_path)
        plan = FastSkipPlan.candidates_only([photo], reason="test", card=make_card())

        with (
            caplog.at_level(logging.INFO),
            patch(
                "nas_photosync.sync.staging._process_batch",
                return_value=BatchStats(success=0, failed=1, verified=0, size_only=0),
            ),
        ):
            result = stage_and_upload(
                [photo],
                deps=deps,
                plan=plan,
                card=make_card(),
                mount_point=card,
                processed=set(),
                full_hash_effective=False,
                detected_mount=card,
                udev_mode=False,
                before_upload=lambda: None,
            )

        assert result.status is SyncStatus.UPLOAD_FAILED
        assert result.failed == 1
        assert "Keeping cache directory" in caplog.text
        assert any((tmp_path / "cache").rglob("*-IMG_0001.JPG"))

    def test_success_cleans_cache(self, tmp_path):
        """全部成功后删除本次暂存"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        deps = make_deps(tmp_path)

        run_staging([photo], deps, mount_point=card)

        assert list((tmp_path / "cache").iterdir()) == []

    def test_connection_failure_skips_staging(self, tmp_path):
        """NAS 不可达时不复制任何照片"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        uploader = MagicMock()
        uploader.test_connection.return_value = False
        deps = make_deps(tmp_path, uploader=uploader)

        result = run_staging([photo], deps, mount_point=card)

        assert result.status is SyncStatus.NAS_UNREACHABLE
        assert not (tmp_path / "cache").exists()
        deps.feedback.play_failure.assert_called_once()

    def test_abort_before_upload_returns_guard_result(self, tmp_path):
        """上传前检查返回结果时中止并带上已完成计数"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        deps = make_deps(tmp_path)
        abort = SyncResult(
            status=SyncStatus.SOURCE_CHANGED,
            message="The source card changed during sync",
            mount_point=card,
        )

        result = run_staging(
            [photo],
            deps,
            mount_point=card,
            before_upload=lambda: abort,
        )

        assert result.status is SyncStatus.SOURCE_CHANGED
        assert result.message == abort.message
        assert not result.process.called  # type: ignore[attr-defined]


class TestStagingJournal:
    """批次 journal 集成"""

    def test_configured_journal_cleans_stale_state(self, tmp_path):
        """配置 journal 目录时清理上次中断残留的远端临时文件"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        deps = replace(make_deps(tmp_path), journal_dir=tmp_path / "journal")

        result = run_staging([photo], deps, mount_point=card)

        assert result.status is SyncStatus.SUCCESS
        deps.uploader.cleanup_stale_temp.assert_called_once()


class TestStagingManifest:
    """清单写入"""

    def test_records_hashes_and_marks_initialized(self, tmp_path):
        """真实清单记录哈希、相对路径并标记初始化"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        manifest = ManifestStore(tmp_path / "manifest.db")
        deps = make_deps(tmp_path, manifest=manifest)

        result = run_staging([photo], deps, mount_point=card)

        assert result.status is SyncStatus.SUCCESS
        entries = manifest.entries_for_card(CARD_ID)
        # Windows 下清单键统一小写，用 normalize_relpath 得到平台期望值
        relpath = normalize_relpath(photo.path, card)
        assert list(entries) == [relpath]
        assert entries[relpath].content_hash == (hashlib.sha256(b"A" * 100).hexdigest())
        record = manifest.get_card(CARD_ID)
        assert record is not None and record.initialized is True
        manifest.close()

    def test_untrusted_manifest_skips_manifest_updates(self, tmp_path):
        """清单不可信时即使未传 flag 也不写哈希或初始化状态"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        manifest = MagicMock()
        manifest.trusted_permissions = False
        deps = make_deps(tmp_path, manifest=manifest)

        result = run_staging([photo], deps, mount_point=card)

        assert result.status is SyncStatus.SUCCESS
        assert uploaded_names(result) == ["IMG_0001.JPG"]
        manifest.upsert_entry.assert_not_called()
        manifest.mark_initialized.assert_not_called()

    def test_record_manifest_hashes_false_skips_verified_entries(self, tmp_path):
        """缓存不可信时不把本轮 staged.hashed 写成已验证清单条目"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        manifest = ManifestStore(tmp_path / "manifest.db")
        deps = make_deps(tmp_path, manifest=manifest)

        result = run_staging(
            [photo],
            deps,
            mount_point=card,
            record_manifest_hashes=False,
        )

        assert result.status is SyncStatus.SUCCESS
        assert uploaded_names(result) == ["IMG_0001.JPG"]
        assert manifest.entries_for_card(CARD_ID) == {}
        manifest.close()

    def test_manifest_failures_do_not_block_sync(self, tmp_path, caplog):
        """清单写入失败只告警，照片仍正常上传"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        manifest = MagicMock()
        manifest.get_card.side_effect = RuntimeError("boom")
        manifest.upsert_entry.side_effect = RuntimeError("boom")
        manifest.mark_initialized.side_effect = RuntimeError("boom")
        deps = make_deps(tmp_path, manifest=manifest)

        with caplog.at_level(logging.WARNING):
            result = run_staging([photo], deps, mount_point=card)

        assert result.status is SyncStatus.SUCCESS
        assert uploaded_names(result) == ["IMG_0001.JPG"]
        assert "Failed to update the manifest" in caplog.text

    def test_empty_candidates_returns_success(self, tmp_path):
        """没有候选时直接返回成功，不创建缓存目录"""
        deps = make_deps(tmp_path)

        result = run_staging([], deps, udev_mode=True)

        assert result.status is SyncStatus.SUCCESS
        assert result.message == "No new photos to upload"
        assert not (tmp_path / "cache").exists()


class TestStagingCachePolicy:
    """缓存空间、保留天数与清理时机"""

    def test_insufficient_space_returns_local_cache_full(self, tmp_path):
        """可用空间不足时在复制前失败"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        deps = make_deps(tmp_path)
        deps = replace(
            deps,
            performance={**deps.performance, "cache_min_free_gb": 1e9},
        )

        result = run_staging([photo], deps, mount_point=card)

        assert result.status is SyncStatus.LOCAL_CACHE_FULL
        assert result.message == "Not enough free space for the local cache"
        assert "cache_min_free_gb" in result.detail
        assert not result.process.called  # type: ignore[attr-defined]
        deps.feedback.play_failure.assert_called_once()
        assert list((tmp_path / "cache").iterdir()) == []

    def test_prunes_expired_sessions_before_staging(self, tmp_path):
        """启动时清理超过保留天数的旧会话"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        deps = make_deps(tmp_path)
        deps = replace(
            deps,
            performance={**deps.performance, "cache_retention_days": 7},
        )
        old = tmp_path / "cache" / "20240101_000000-22222222-batch001"
        old.mkdir(parents=True)
        (old / "IMG_0000.JPG").write_bytes(b"old")
        stale = time.time() - 30 * 86400
        os.utime(old, (stale, stale))

        result = run_staging([photo], deps, mount_point=card)

        assert result.status is SyncStatus.SUCCESS
        assert old.exists() is False

    def test_unverified_upload_keeps_cache(self, tmp_path, caplog):
        """未通过 size/hash 校验的上传不清理缓存"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        deps = make_deps(tmp_path)
        plan = FastSkipPlan.candidates_only([photo], reason="test", card=make_card())

        with (
            caplog.at_level(logging.INFO),
            patch(
                "nas_photosync.sync.staging._process_batch",
                return_value=BatchStats(success=1, failed=0, verified=0, size_only=0),
            ),
        ):
            result = stage_and_upload(
                [photo],
                deps=deps,
                plan=plan,
                card=make_card(),
                mount_point=card,
                processed=set(),
                full_hash_effective=False,
                detected_mount=card,
                udev_mode=False,
                before_upload=lambda: None,
            )

        assert result.status is SyncStatus.SUCCESS
        assert "unverified upload(s)" in caplog.text
        assert any((tmp_path / "cache").rglob("*-IMG_0001.JPG"))

    def test_cleanup_disabled_keeps_cache(self, tmp_path, caplog):
        """cleanup_on_success=false 时保留缓存并记录原因"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        deps = make_deps(tmp_path, cleanup_on_success=False)

        with caplog.at_level(logging.INFO):
            result = run_staging([photo], deps, mount_point=card)

        assert result.status is SyncStatus.SUCCESS
        assert "cleanup_on_success is disabled" in caplog.text
        assert any((tmp_path / "cache").rglob("*-IMG_0001.JPG"))

    def test_prune_failure_does_not_block_sync(self, tmp_path, monkeypatch, caplog):
        """旧会话清理失败只告警，不影响同步"""
        card = tmp_path / "card"
        photo = write_photo(card, "IMG_0001.JPG", b"A" * 100)
        deps = make_deps(tmp_path)
        deps = replace(
            deps,
            performance={**deps.performance, "cache_retention_days": 7},
        )

        def fail(self, retention_days):
            raise OSError("permission denied")

        monkeypatch.setattr(LocalCache, "prune_expired_sessions", fail)

        with caplog.at_level(logging.WARNING):
            result = run_staging([photo], deps, mount_point=card)

        assert result.status is SyncStatus.SUCCESS
        assert "Failed to prune expired cache sessions" in caplog.text
