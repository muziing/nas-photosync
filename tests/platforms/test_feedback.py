"""
用户反馈门面测试
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.platforms.feedback import Feedback
from nas_photosync.platforms.notify import Notification


def make_feedback(**kwargs) -> tuple[Feedback, MagicMock, MagicMock]:
    """构造带替身后端与通知器的反馈门面"""
    sound = MagicMock()
    notifier = MagicMock()
    options = {
        "sound": sound,
        "notifier": notifier,
        "notify_no_photos": True,
        "show_mount_point": True,
        "log_path": "/tmp/nasphotosync.log",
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


class TestLifecycleNotifications:
    """开始与卸载通知测试"""

    def test_started_notification(self, tmp_path):
        """开始同步时通知挂载点"""
        feedback, _, notifier = make_feedback()
        feedback.notify_started(tmp_path)

        notification = sent_notification(notifier)
        assert notification.title == "NAS PhotoSync：开始同步"
        assert "正在扫描并上传" in notification.body
        assert f"挂载点: {tmp_path}" in notification.body

    def test_started_notification_can_be_disabled(self, tmp_path):
        """可以关闭开始通知"""
        feedback, _, notifier = make_feedback(notify_started=False)
        feedback.notify_started(tmp_path)
        notifier.notify.assert_not_called()

    def test_ejected_notification_includes_how_to_change(self, tmp_path):
        """卸载通知说明配置项与命令行参数"""
        feedback, _, notifier = make_feedback()
        feedback.notify_ejected(tmp_path)

        notification = sent_notification(notifier)
        assert notification.title == "NAS PhotoSync：SD 卡已自动卸载"
        assert "storage.eject_after_sync" in notification.body
        assert "--no-eject" in notification.body
        assert f"挂载点: {tmp_path}" in notification.body

    def test_ejected_notification_can_be_disabled(self, tmp_path):
        """可以关闭卸载通知"""
        feedback, _, notifier = make_feedback(notify_ejected=False)
        feedback.notify_ejected(tmp_path)
        notifier.notify.assert_not_called()

    def test_started_notifier_exception_is_silent(self, tmp_path):
        """开始通知发送失败不影响主流程"""
        feedback, _, notifier = make_feedback()
        notifier.notify.side_effect = RuntimeError("dbus down")
        feedback.notify_started(tmp_path)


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
        assert notification.title == "NAS PhotoSync：同步完成"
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
        assert notification.title == "NAS PhotoSync：没有新照片"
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
        assert notification.title == "NAS PhotoSync：同步失败"
        assert "上传失败 2 张照片" in notification.body
        assert "已上传 3 张" in notification.body
        assert "日志: /tmp/nasphotosync.log" in notification.body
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
        assert notification.title == "NAS PhotoSync：[dry-run] 扫描完成"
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

    def test_build_exception_is_silent(self):
        """构造通知异常不影响主流程"""
        feedback, _, _ = make_feedback()
        result = SyncResult(status=SyncStatus.SUCCESS, uploaded=1)

        with patch.object(
            feedback,
            "_build_notification",
            side_effect=RuntimeError("bad result"),
        ):
            feedback.notify_result(result)

    def test_unknown_failure_message_uses_status(self):
        """失败信息为空时使用状态值"""
        feedback, _, notifier = make_feedback()
        result = SyncResult(status=SyncStatus.ERROR)

        feedback.notify_result(result)

        notification = sent_notification(notifier)
        assert notification.body.startswith("error")
