"""
上传阶段编排测试

覆盖上次中断残留的临时文件清理和 journal 过期裁剪。
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from nas_photosync.core.photo import PhotoFile
from nas_photosync.core.results import SyncStatus
from nas_photosync.storage.journal import JournalItem, UploadJournal
from nas_photosync.sync.batch import BatchStats
from nas_photosync.sync.upload import (
    _cleanup_previous_uploads,
    _source_unchanged,
    upload_direct,
)


def make_journal(tmp_path: Path) -> UploadJournal:
    """创建测试 journal"""
    return UploadJournal(tmp_path / "journal", "host-1")


def make_item(name: str = "a.JPG") -> JournalItem:
    """构造一个 journal 文件项"""
    return JournalItem(0, "DSC_0001.JPG", name, 100)


class TestCleanupPreviousUploads:
    """上次中断残留清理测试"""

    def test_removes_pending_temp_names(self, tmp_path):
        """有未完成项时按名称删除远端临时文件"""
        journal = make_journal(tmp_path)
        journal.begin([make_item()], "/photos")
        uploader = MagicMock()
        uploader.remove_temp_files.return_value = 1

        _cleanup_previous_uploads(journal, uploader)

        uploader.remove_temp_files.assert_called_once_with(["a.JPG"])
        uploader.cleanup_stale_temp.assert_called_once()

    def test_no_log_when_nothing_removed(self, tmp_path, caplog):
        """待清理项已不存在时不记录“已清理”日志"""
        journal = make_journal(tmp_path)
        journal.begin([make_item()], "/photos")
        uploader = MagicMock()
        uploader.remove_temp_files.return_value = 0

        _cleanup_previous_uploads(journal, uploader)

        uploader.remove_temp_files.assert_called_once_with(["a.JPG"])
        assert not any("Cleaned" in record.message for record in caplog.records)

    def test_skips_removal_without_pending(self, tmp_path):
        """没有未完成项时不执行按名称删除"""
        journal = make_journal(tmp_path)
        batch_id = journal.begin([make_item()], "/photos")
        journal.record(batch_id, 0, success=True)
        journal.finish(batch_id, uploaded=1, failed=0)
        uploader = MagicMock()

        _cleanup_previous_uploads(journal, uploader)

        uploader.remove_temp_files.assert_not_called()
        uploader.cleanup_stale_temp.assert_called_once()

    def test_prunes_expired_journals(self, tmp_path):
        """清理流程同时裁剪过期 journal"""
        journal = make_journal(tmp_path)
        uploader = MagicMock()

        _cleanup_previous_uploads(journal, uploader)

        assert journal.host_dir.exists() is False

    def test_cleanup_failure_does_not_raise(self, tmp_path):
        """清理过程异常只告警，不影响同步"""
        journal = make_journal(tmp_path)
        uploader = MagicMock()
        journal.pending_temp_names = MagicMock(side_effect=RuntimeError("boom"))

        _cleanup_previous_uploads(journal, uploader)

        uploader.cleanup_stale_temp.assert_not_called()


class TestUploadPhotosJournalDisabled:
    """未配置 journal 目录时的行为测试"""

    def test_no_cleanup_without_journal_dir(self, tmp_path):
        """journal_dir 为 None 时不执行远端清理"""
        uploader = MagicMock()
        uploader.test_connection.return_value = True
        uploader.verify_mode = "size"
        uploader.remote_path = "/photos"
        feedback = MagicMock()
        scanner = MagicMock()

        with patch(
            "nas_photosync.sync.upload._process_batch",
            return_value=BatchStats(success=0, failed=0, verified=0, size_only=0),
        ) as process:
            result = upload_direct(
                [],
                uploader=uploader,
                renamer=MagicMock(),
                resolver=MagicMock(),
                store=MagicMock(),
                ledger=MagicMock(),
                host_id="host-1",
                scanner=scanner,
                feedback=feedback,
                detected_mount=None,
                journal_dir=None,
            )

        assert result.status is SyncStatus.SUCCESS
        uploader.cleanup_stale_temp.assert_not_called()
        uploader.remove_temp_files.assert_not_called()
        assert process.call_args.kwargs["journal"] is None


class TestSourceUnchanged:
    """直传源文件快照检查测试"""

    def test_matching_size_and_mtime_is_unchanged(self, tmp_path):
        """大小和 mtime 一致时认为未变化"""
        source = tmp_path / "a.JPG"
        source.write_bytes(b"data")
        stat = source.stat()
        photo = PhotoFile(
            path=source,
            filename=source.name,
            size=stat.st_size,
            modification_time=stat.st_mtime,
            modification_time_ns=stat.st_mtime_ns,
        )
        assert _source_unchanged(photo) is True

    def test_size_change_is_detected(self, tmp_path):
        """大小变化时认为已变化"""
        source = tmp_path / "a.JPG"
        source.write_bytes(b"data")
        photo = PhotoFile(
            path=source,
            filename=source.name,
            size=999,
            modification_time=1.0,
        )
        assert _source_unchanged(photo) is False

    def test_missing_file_is_changed(self, tmp_path):
        """文件不存在时认为已变化"""
        photo = PhotoFile(
            path=tmp_path / "missing.JPG",
            filename="missing.JPG",
            size=4,
            modification_time=1.0,
        )
        assert _source_unchanged(photo) is False

    def test_mtime_change_is_detected(self, tmp_path):
        """mtime 变化时认为已变化"""
        source = tmp_path / "a.JPG"
        source.write_bytes(b"data")
        stat = source.stat()
        photo = PhotoFile(
            path=source,
            filename=source.name,
            size=stat.st_size,
            modification_time=stat.st_mtime,
            modification_time_ns=stat.st_mtime_ns + 1,
        )
        assert _source_unchanged(photo) is False


class TestDirectUploadSourceChange:
    """直传模式下源文件变化测试"""

    def test_changed_source_is_counted_as_failure(self, tmp_path):
        """直传前源文件变化时不进入上传并计入失败"""
        source = tmp_path / "a.JPG"
        source.write_bytes(b"data")
        photo = PhotoFile(
            path=source,
            filename=source.name,
            size=4,
            modification_time=1.0,
            modification_time_ns=1_000_000_000,
        )
        uploader = MagicMock()
        uploader.test_connection.return_value = True
        uploader.verify_mode = "size"
        feedback = MagicMock()
        scanner = MagicMock()
        scanner.read_exif_from_photos.side_effect = lambda photos: photos

        with (
            patch(
                "nas_photosync.sync.upload._source_unchanged",
                return_value=False,
            ),
            patch(
                "nas_photosync.sync.upload._process_batch",
                return_value=BatchStats(success=0, failed=0, verified=0, size_only=0),
            ) as process,
        ):
            result = upload_direct(
                [photo],
                uploader=uploader,
                renamer=MagicMock(),
                resolver=MagicMock(),
                store=MagicMock(),
                ledger=MagicMock(),
                host_id="host-1",
                scanner=scanner,
                feedback=feedback,
                detected_mount=None,
                journal_dir=None,
            )

        assert result.status is SyncStatus.UPLOAD_FAILED
        assert result.failed == 1
        assert "source file" in result.detail
        assert process.call_args.args[0] == []
        feedback.play_failure.assert_called_once()


class TestDirectSourceSafety:
    """直传源文件符号链接与 inode/device 快照校验"""

    @pytest.mark.parametrize("field", ["inode", "device"])
    def test_inode_or_device_change_detected(self, tmp_path, field):
        """扫描快照 inode/device 不一致时拒绝直传"""
        source = tmp_path / "a.JPG"
        source.write_bytes(b"data")
        stat = source.stat()
        values = {
            "path": source,
            "filename": source.name,
            "size": stat.st_size,
            "modification_time": stat.st_mtime,
            "modification_time_ns": stat.st_mtime_ns,
            "inode": stat.st_ino,
            "device": stat.st_dev,
        }
        values[field] = int(values[field]) + 1
        photo = PhotoFile(**values)
        assert _source_unchanged(photo) is False

    @pytest.mark.skipif(os.name != "posix", reason="POSIX symlink semantics")
    def test_symlink_source_is_rejected(self, tmp_path):
        """源路径被替换为符号链接时拒绝直传且不读取目标"""
        real = tmp_path / "real.JPG"
        real.write_bytes(b"data")
        link = tmp_path / "link.JPG"
        link.symlink_to(real)
        stat = real.stat()
        photo = PhotoFile(
            path=link,
            filename=link.name,
            size=stat.st_size,
            modification_time=stat.st_mtime,
            modification_time_ns=stat.st_mtime_ns,
            inode=stat.st_ino,
            device=stat.st_dev,
        )
        assert _source_unchanged(photo) is False


def test_source_fstat_error_is_changed(tmp_path, monkeypatch):
    """打开后 fstat 失败时按源文件变化处理"""
    import nas_photosync.sync.upload as upload_module

    source = tmp_path / "a.JPG"
    source.write_bytes(b"data")
    stat = source.stat()
    photo = PhotoFile(
        path=source,
        filename=source.name,
        size=stat.st_size,
        modification_time=stat.st_mtime,
        modification_time_ns=stat.st_mtime_ns,
    )
    real_fstat = upload_module.os.fstat
    calls = 0

    def fail_second_fstat(fd: int):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("fstat failed")
        return real_fstat(fd)

    monkeypatch.setattr(upload_module.os, "fstat", fail_second_fstat)
    assert _source_unchanged(photo) is False
