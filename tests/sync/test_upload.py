"""
上传阶段编排测试

覆盖上次中断残留的临时文件清理和 journal 过期裁剪。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from nas_photosync.core.results import SyncStatus
from nas_photosync.storage.journal import JournalItem, UploadJournal
from nas_photosync.sync.batch import BatchStats
from nas_photosync.sync.upload import _cleanup_previous_uploads, upload_photos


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
            result = upload_photos(
                [],
                uploader=uploader,
                renamer=MagicMock(),
                resolver=MagicMock(),
                store=MagicMock(),
                ledger=MagicMock(),
                host_id="host-1",
                scanner=scanner,
                feedback=feedback,
                performance={"use_local_cache": False},
                detected_mount=None,
                journal_dir=None,
            )

        assert result.status is SyncStatus.SUCCESS
        uploader.cleanup_stale_temp.assert_not_called()
        uploader.remove_temp_files.assert_not_called()
        assert process.call_args.kwargs["journal"] is None
