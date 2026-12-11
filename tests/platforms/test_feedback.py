"""
用户反馈门面测试
"""

from __future__ import annotations

from unittest.mock import MagicMock

from snapsync.core.results import SyncResult, SyncStatus
from snapsync.platforms.feedback import Feedback
from snapsync.platforms.notify import Notification


def make_feedback(**kwargs) -> tuple[Feedback, MagicMock, MagicMock]:
    """构造带替身后端与通知器的反馈门面"""
    sound = MagicMock()
    notifier = MagicMock()
    options = {
        "sound": sound,
        "notifier": notifier,
        "notify_no_photos": True,
        "show_mount_point": True,
        "log_path": "/tmp/snapsync.log",
    }
    options.update(kwargs)
    return Feedback(**options), sound, notifier


def sent_notification(notifier: MagicMock) -> Notification:
    """取出通知器收到的通知"""
    notifier.notify.assert_called_once()
    return notifier.notify.call_args.args[0]


class TestFeedbackSound:
    """声音委托测试"""

    def test_play_success_delegates(self):
        """成功音委托给声音后端"""
        feedback, sound, _ = make_feedback()
        feedback.play_success()
        sound.play_success.assert_called_once()

    def test_play_failure_delegates(self):
        """失败音委托给声音后端"""
        feedback, sound, _ = make_feedback()
        feedback.play_failure()
        sound.play_failure.assert_called_once()


class TestNotifyResult:
    """同步结果通知测试"""

    def test_success_with_uploads(self, tmp_path):
        """上传成功时通知数量与挂载点"""
        feedback, _, notifier = make_feedback()
        result = SyncResult(
            status=SyncStatus.SUCCESS,
            uploaded=42,
            mount_point=tmp_path,
        )

        feedback.notify_result(result)

        notification = sent_notification(notifier)
        assert notification.title == "SnapSync：同步完成"
        assert "已上传 42 张照片" in notification.body
        assert f"挂载点: {tmp_path}" in notification.body
        assert notification.urgency == "normal"

    def test_no_photos_notification_can_be_disabled(self):
        """关闭无照片通知后不发送"""
        feedback, _, notifier = make_feedback(notify_no_photos=False)
        result = SyncResult(status=SyncStatus.SUCCESS, uploaded=0)

        feedback.notify_result(result)

        notifier.notify.assert_not_called()

    def test_no_photos_notification(self):
        """无新照片时发送普通通知"""
        feedback, _, notifier = make_feedback()
        result = SyncResult(status=SyncStatus.NO_PHOTOS, message="SD 卡中没有照片")

        feedback.notify_result(result)

        notification = sent_notification(notifier)
        assert notification.title == "SnapSync：没有新照片"
        assert "SD 卡中没有照片" in notification.body

    def test_failure_is_critical(self):
        """失败通知带原因、部分上传数量与日志路径"""
        feedback, _, notifier = make_feedback()
        result = SyncResult(
            status=SyncStatus.UPLOAD_FAILED,
            uploaded=3,
            failed=2,
            message="上传失败 2 张照片",
        )

        feedback.notify_result(result)

        notification = sent_notification(notifier)
        assert notification.title == "SnapSync：同步失败"
        assert "上传失败 2 张照片" in notification.body
        assert "已上传 3 张" in notification.body
        assert "日志: /tmp/snapsync.log" in notification.body
        assert notification.urgency == "critical"

    def test_benign_result_is_not_notified(self):
        """良性跳过不通知"""
        feedback, _, notifier = make_feedback()
        result = SyncResult(
            status=SyncStatus.NOT_CAMERA_CARD,
            message="未检测到相机 SD 卡",
            benign=True,
        )

        feedback.notify_result(result)

        notifier.notify.assert_not_called()

    def test_dry_run_has_prefix(self, tmp_path):
        """dry-run 通知带前缀与扫描统计"""
        feedback, _, notifier = make_feedback()
        result = SyncResult(
            status=SyncStatus.SUCCESS,
            message="dry-run: trusted=10, candidate=2",
            mount_point=tmp_path,
        )

        feedback.notify_result(result, dry_run=True)

        notification = sent_notification(notifier)
        assert notification.title == "SnapSync：[dry-run] 扫描完成"
        assert "trusted=10" in notification.body

    def test_mount_point_can_be_hidden(self, tmp_path):
        """关闭挂载点显示后正文不包含路径"""
        feedback, _, notifier = make_feedback(show_mount_point=False)
        result = SyncResult(
            status=SyncStatus.SUCCESS,
            uploaded=1,
            mount_point=tmp_path,
        )

        feedback.notify_result(result)

        notification = sent_notification(notifier)
        assert "挂载点" not in notification.body

    def test_notifier_exception_is_silent(self):
        """通知器异常不影响主流程"""
        feedback, _, notifier = make_feedback()
        notifier.notify.side_effect = RuntimeError("dbus down")
        result = SyncResult(status=SyncStatus.SUCCESS, uploaded=1)

        feedback.notify_result(result)

    def test_unknown_failure_message_uses_status(self):
        """失败信息为空时使用状态值"""
        feedback, _, notifier = make_feedback()
        result = SyncResult(status=SyncStatus.ERROR)

        feedback.notify_result(result)

        notification = sent_notification(notifier)
        assert notification.body.startswith("error")
