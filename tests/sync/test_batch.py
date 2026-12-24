"""
同步批次处理测试
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

from nas_photosync.core.capture import ResolvedCapture
from nas_photosync.core.events import EVENT_UPLOADED, RevisionLimitError
from nas_photosync.ledger.client import LedgerPushError
from nas_photosync.media.scanner import PhotoFile
from nas_photosync.storage.journal import UploadJournal
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.sync.batch import (
    BatchStats,
    _events_from_results,
    _process_batch,
    select_new_photos,
)
from nas_photosync.target.uploader import UploadResult


def h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def make_photo(tmp_path, value: str = "a") -> PhotoFile:
    return PhotoFile(
        path=tmp_path / f"{value}.JPG",
        filename=f"{value}.JPG",
        size=100,
        modification_time=1000.0,
        content_hash=h(value),
        capture_local=datetime(2026, 12, 1, 17, 12, 30),
        time_source="exif",
    )


def make_result(
    photo: PhotoFile,
    success: bool = True,
    verified: bool = True,
    verification: str | None = "none",
) -> UploadResult:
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
        verified=verified,
        verification=verification,
    )


class TestBatchHelpers:
    """批次辅助函数测试"""

    def test_select_new_photos_dedupes_content(self, tmp_path):
        """同一内容只保留第一次出现"""
        first = make_photo(tmp_path, "a")
        duplicate = make_photo(tmp_path, "a")
        other = make_photo(tmp_path, "b")

        kept, processed, duplicated = select_new_photos(
            [first, duplicate, other], processed=set()
        )

        assert kept == [first, other]
        assert processed == 0
        assert duplicated == 1

    def test_select_new_photos_skips_processed(self, tmp_path):
        """已在账本中的内容不再上传"""
        photo = make_photo(tmp_path, "a")

        kept, processed, duplicated = select_new_photos(
            [photo], processed={photo.content_hash}
        )

        assert kept == []
        assert processed == 1
        assert duplicated == 0

    def test_select_new_photos_shares_seen_across_batches(self, tmp_path):
        """跨批次去重复用同一个 seen 集合"""
        first = make_photo(tmp_path, "a")
        duplicate = make_photo(tmp_path, "a")
        seen: set[str] = set()

        kept_first, _, _ = select_new_photos([first], processed=set(), seen=seen)
        kept_second, _, duplicated = select_new_photos(
            [duplicate], processed=set(), seen=seen
        )

        assert kept_first == [first]
        assert kept_second == []
        assert duplicated == 1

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
        assert event.utc_offset_minutes == 480
        assert event.captured_at_utc == "2026-12-01T09:12:30Z"
        assert event.time_source == "exif"
        assert event.offset_source == "exif_offset"
        store.close()

    def test_events_from_results_keep_relative_name(self, tmp_path):
        """月度布局的账本 name 保留相对路径"""
        store = LedgerStore(tmp_path / "cache.db")
        photo = make_photo(tmp_path, "a")
        result = make_result(photo)
        result.remote_name = "2026-12/20261201_171230_000_a.JPG"
        events = _events_from_results([result], store, "host-1")
        assert events[0].name == "2026-12/20261201_171230_000_a.JPG"
        store.close()

    def test_events_from_results_skips_failure(self, tmp_path):
        """失败结果不生成事件"""
        store = LedgerStore(tmp_path / "cache.db")
        photo = make_photo(tmp_path, "a")
        result = make_result(photo, success=False)
        assert _events_from_results([result], store, "host-1") == []
        store.close()

    def test_select_new_photos_skips_photo_without_hash(self, tmp_path):
        """缺少内容哈希的照片在筛选阶段被跳过"""
        photo = make_photo(tmp_path, "a")
        photo.content_hash = None
        kept, _, _ = select_new_photos([photo], processed=set())
        assert kept == []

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
            {"capture": None},
        ],
    )
    def test_events_from_results_skips_incomplete_metadata(self, tmp_path, overrides):
        """远程名或拍摄时间缺失时不生成事件"""
        store = LedgerStore(tmp_path / "cache.db")
        photo = make_photo(tmp_path, "a")
        result = replace(make_result(photo), **overrides)
        assert _events_from_results([result], store, "host-1") == []
        store.close()

    def test_process_batch_handles_ledger_push_error(self, tmp_path):
        """账本推送失败时仍返回上传统计"""
        photo = make_photo(tmp_path, "a")
        uploader = MagicMock()
        uploader.upload_files_detailed.return_value = [make_result(photo)]
        resolver = MagicMock()
        resolver.resolve_batch.return_value = [
            ResolvedCapture(
                captured_local=datetime(2026, 12, 1, 17, 12, 30),
                captured_at_utc=datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC),
                utc_offset_minutes=480,
                time_source="exif",
                offset_source="exif_offset",
            )
        ]
        store = LedgerStore(tmp_path / "cache.db")
        ledger = MagicMock()
        ledger.append.side_effect = LedgerPushError("ledger down")

        stats = _process_batch(
            [photo],
            uploader,
            MagicMock(),
            resolver,
            store,
            ledger,
            "host-1",
        )

        assert (stats.success, stats.failed) == (1, 0)
        store.close()

    def test_events_from_results_skips_rev_limit(self, tmp_path, caplog):
        """rev 达到上限时记录错误并跳过事件，不向上抛出"""
        store = MagicMock()
        store.next_rev.side_effect = RevisionLimitError("limit reached")
        photo = make_photo(tmp_path, "a")
        with caplog.at_level("ERROR"):
            assert _events_from_results([make_result(photo)], store, "host-1") == []
        assert "revision limit reached" in caplog.text

    def test_events_from_results_skips_unverified(self, tmp_path):
        """未通过校验的成功结果不生成账本事件"""
        store = LedgerStore(tmp_path / "cache.db")
        photo = make_photo(tmp_path, "a")
        result = make_result(photo, verified=False)
        assert _events_from_results([result], store, "host-1") == []
        store.close()

    @pytest.mark.parametrize(
        ("verification", "expected_verified", "expected_size_only"),
        [
            ("hash", 1, 0),
            ("size", 0, 1),
            ("none", 0, 0),
        ],
    )
    def test_process_batch_counts_verification(
        self, tmp_path, verification, expected_verified, expected_size_only
    ):
        """按校验方式分别统计 hash 与 size-only"""
        photo = make_photo(tmp_path, "a")
        uploader = MagicMock()
        uploader.upload_files_detailed.return_value = [
            make_result(photo, verification=verification)
        ]
        resolver = MagicMock()
        resolver.resolve_batch.return_value = [
            ResolvedCapture(
                captured_local=datetime(2026, 12, 1, 17, 12, 30),
                captured_at_utc=datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC),
                utc_offset_minutes=480,
                time_source="exif",
                offset_source="exif_offset",
            )
        ]
        store = LedgerStore(tmp_path / "cache.db")
        ledger = MagicMock()

        stats = _process_batch(
            [photo],
            uploader,
            MagicMock(),
            resolver,
            store,
            ledger,
            "host-1",
        )

        assert isinstance(stats, BatchStats)
        assert stats.verified == expected_verified
        assert stats.size_only == expected_size_only
        store.close()

    def test_process_batch_counts_unverified_as_failure(self, tmp_path):
        """校验失败计入失败数且不写账本"""
        photo = make_photo(tmp_path, "a")
        uploader = MagicMock()
        uploader.upload_files_detailed.return_value = [
            make_result(photo, success=False, verified=False)
        ]
        resolver = MagicMock()
        resolver.resolve_batch.return_value = [
            ResolvedCapture(
                captured_local=datetime(2026, 12, 1, 17, 12, 30),
                captured_at_utc=datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC),
                utc_offset_minutes=480,
                time_source="exif",
                offset_source="exif_offset",
            )
        ]
        store = LedgerStore(tmp_path / "cache.db")
        ledger = MagicMock()

        stats = _process_batch(
            [photo],
            uploader,
            MagicMock(),
            resolver,
            store,
            ledger,
            "host-1",
        )

        assert stats.success == 0
        assert stats.failed == 1
        ledger.append.assert_not_called()
        store.close()


class TestBatchJournal:
    """批次 journal 集成测试"""

    def _make_uploader(self, photo: PhotoFile, success: bool) -> MagicMock:
        """构造带命名与上传结果的替身上传器"""
        uploader = MagicMock()
        uploader.remote_path = "/photos"
        uploader.temp_name.side_effect = lambda name: name.rsplit("/", 1)[-1]

        def fake_upload(files, rename_func, **kwargs):
            callback = kwargs.get("planned_callback")
            if callback is not None:
                callback([(item, f"planned_{item.filename}") for item in files])
            return [make_result(photo, success=success)]

        uploader.upload_files_detailed.side_effect = fake_upload
        return uploader

    def test_success_batch_removes_journal(self, tmp_path):
        """全部成功时删除 journal"""
        journal = UploadJournal(tmp_path / "journal", "host-1")
        photo = make_photo(tmp_path, "a")
        uploader = self._make_uploader(photo, success=True)
        resolver = MagicMock()
        resolver.resolve_batch.return_value = [
            ResolvedCapture(
                captured_local=datetime(2026, 12, 1, 17, 12, 30),
                captured_at_utc=datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC),
                utc_offset_minutes=480,
                time_source="exif",
                offset_source="exif_offset",
            )
        ]
        store = LedgerStore(tmp_path / "cache.db")
        ledger = MagicMock()

        stats = _process_batch(
            [photo],
            uploader,
            MagicMock(),
            resolver,
            store,
            ledger,
            "host-1",
            journal=journal,
        )

        assert stats.success == 1
        assert journal.pending_temp_names() == []
        assert list(journal.host_dir.glob("*.jsonl")) == []
        store.close()

    def test_failure_batch_keeps_pending_temp_name(self, tmp_path):
        """失败时保留 journal 并记录待清理的临时文件名"""
        journal = UploadJournal(tmp_path / "journal", "host-1")
        photo = make_photo(tmp_path, "a")
        uploader = self._make_uploader(photo, success=False)
        resolver = MagicMock()
        resolver.resolve_batch.return_value = [
            ResolvedCapture(
                captured_local=datetime(2026, 12, 1, 17, 12, 30),
                captured_at_utc=datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC),
                utc_offset_minutes=480,
                time_source="exif",
                offset_source="exif_offset",
            )
        ]
        store = LedgerStore(tmp_path / "cache.db")
        ledger = MagicMock()

        stats = _process_batch(
            [photo],
            uploader,
            MagicMock(),
            resolver,
            store,
            ledger,
            "host-1",
            journal=journal,
        )

        assert stats.failed == 1
        assert journal.pending_temp_names() == ["planned_a.JPG"]
        store.close()

    def test_upload_crash_keeps_pending_journal(self, tmp_path):
        """上传过程抛异常时 journal 留下待清理项"""
        journal = UploadJournal(tmp_path / "journal", "host-1")
        photo = make_photo(tmp_path, "a")
        uploader = self._make_uploader(photo, success=True)

        def crashing_upload(files, rename_func, **kwargs):
            callback = kwargs.get("planned_callback")
            if callback is not None:
                callback([(item, f"planned_{item.filename}") for item in files])
            raise RuntimeError("crashed")

        uploader.upload_files_detailed.side_effect = crashing_upload
        resolver = MagicMock()
        resolver.resolve_batch.return_value = [
            ResolvedCapture(
                captured_local=datetime(2026, 12, 1, 17, 12, 30),
                captured_at_utc=datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC),
                utc_offset_minutes=480,
                time_source="exif",
                offset_source="exif_offset",
            )
        ]
        store = LedgerStore(tmp_path / "cache.db")

        with pytest.raises(RuntimeError, match="crashed"):
            _process_batch(
                [photo],
                uploader,
                MagicMock(),
                resolver,
                store,
                MagicMock(),
                "host-1",
                journal=journal,
            )

        assert journal.pending_temp_names() == ["planned_a.JPG"]
        store.close()
