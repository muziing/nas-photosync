"""同步结果汇总测试"""

from __future__ import annotations

from unittest.mock import MagicMock

from nas_photosync.core.results import SyncStatus
from nas_photosync.sync.outcome import no_new_photos_result, upload_result


def test_no_new_photos_result_udev_suppresses_chime(tmp_path) -> None:
    """udev 模式不播放成功提示音，普通运行播放一次"""
    mount = tmp_path / "card"
    udev_feedback = MagicMock()
    result = no_new_photos_result(
        udev_mode=True,
        feedback=udev_feedback,
        mount_point=mount,
    )
    assert result.status is SyncStatus.SUCCESS
    assert result.mount_point == mount
    udev_feedback.play_success.assert_not_called()

    normal_feedback = MagicMock()
    no_new_photos_result(
        udev_mode=False,
        feedback=normal_feedback,
        mount_point=mount,
    )
    normal_feedback.play_success.assert_called_once()


def test_upload_result_success_and_failure_counts(tmp_path) -> None:
    """上传汇总成功/失败状态、计数与提示音分支"""
    mount = tmp_path / "card"
    success_feedback = MagicMock()
    success = upload_result(
        success_count=3,
        fail_count=0,
        verified_count=2,
        size_only_count=1,
        source_changed_count=0,
        verify_mode="size",
        feedback=success_feedback,
        mount_point=mount,
    )
    assert success.status is SyncStatus.SUCCESS
    assert success.uploaded == 3
    assert success.verified == 2
    assert success.size_only == 1
    success_feedback.play_success.assert_called_once()

    fail_feedback = MagicMock()
    failed = upload_result(
        success_count=1,
        fail_count=2,
        verified_count=0,
        size_only_count=1,
        source_changed_count=1,
        verify_mode="size",
        feedback=fail_feedback,
        mount_point=mount,
    )
    assert failed.status is SyncStatus.UPLOAD_FAILED
    assert failed.failed == 2
    assert "1 source file(s) changed during sync" in failed.detail
    fail_feedback.play_failure.assert_called_once()
