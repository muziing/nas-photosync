"""
用户反馈门面测试
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from nas_photosync.app import i18n as app_i18n
from nas_photosync.core.feedback import (
    FeedbackBackendResult,
    FeedbackChannelStatus,
)
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.platforms.feedback import Feedback, diagnose_feedback_channels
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
        assert "source.eject" in notification.body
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
        """失败且无细节时使用通用失败文案"""
        feedback, _, notifier = make_feedback()
        result = SyncResult(status=SyncStatus.ERROR)

        feedback.notify_result(result)

        notification = sent_notification(notifier)
        assert notification.body.startswith("同步失败")


class TestEnglishNotifications:
    """英文文案与状态渲染"""

    def test_started_and_ejected(self, tmp_path):
        """开始与卸载通知使用英文并保留挂载点"""
        app_i18n.activate("en")
        feedback, _, notifier = make_feedback()

        feedback.notify_started(tmp_path)
        started = sent_notification(notifier)
        assert started.title == "NAS PhotoSync: sync started"
        assert "Camera card detected" in started.body
        assert f"Mount point: {tmp_path}" in started.body

        notifier.reset_mock()
        feedback.notify_ejected(tmp_path)
        ejected = sent_notification(notifier)
        assert ejected.title == "NAS PhotoSync: SD card ejected"
        assert "source.eject" in ejected.body
        assert "storage.eject_after_sync" not in ejected.body

    def test_success_notification(self, tmp_path):
        """成功后通知上传数量"""
        app_i18n.activate("en")
        feedback, _, notifier = make_feedback()
        result = SyncResult(
            status=SyncStatus.SUCCESS,
            uploaded=3,
            mount_point=tmp_path,
        )

        feedback.notify_result(result)

        notification = sent_notification(notifier)
        assert notification.title == "NAS PhotoSync: sync complete"
        assert "Uploaded 3 photos" in notification.body

    def test_upload_failure_notification(self, tmp_path):
        """上传失败按数量渲染"""
        app_i18n.activate("en")
        feedback, _, notifier = make_feedback()
        result = SyncResult(
            status=SyncStatus.UPLOAD_FAILED,
            uploaded=3,
            failed=2,
            mount_point=tmp_path,
        )

        feedback.notify_result(result)

        notification = sent_notification(notifier)
        assert "Upload failed for 2 photos" in notification.body
        assert "Uploaded 3 photos" in notification.body
        assert "Log: /tmp/nasphotosync.log" in notification.body

    def test_mount_not_found_uses_device(self):
        """找不到挂载点时显示设备名"""
        app_i18n.activate("en")
        feedback, _, notifier = make_feedback()
        result = SyncResult(status=SyncStatus.MOUNT_NOT_FOUND, device="sda1")

        feedback.notify_result(result)

        notification = sent_notification(notifier)
        assert "Could not find the mount point for device sda1" in notification.body

    def test_no_photos_uses_empty_card_wording(self):
        """空卡与没有新照片使用不同措辞"""
        app_i18n.activate("en")
        feedback, _, notifier = make_feedback()
        result = SyncResult(status=SyncStatus.NO_PHOTOS)

        feedback.notify_result(result)

        notification = sent_notification(notifier)
        assert notification.title == "NAS PhotoSync: no new photos"
        assert notification.body.startswith("No photos on the SD card")

    def test_failure_statuses_are_translated(self):
        """各类失败状态都有英文文案"""
        expected = {
            SyncStatus.NOT_CAMERA_CARD: "No camera SD card detected",
            SyncStatus.NAS_UNREACHABLE: "Cannot reach the NAS",
            SyncStatus.HOST_KEY_MISSING: "The NAS host key is missing",
            SyncStatus.TARGET_UNWRITABLE: ("Cannot write to the NAS target directory"),
            SyncStatus.TARGET_UNSUPPORTED: (
                "The NAS target does not support atomic no-overwrite placement"
            ),
            SyncStatus.SOURCE_CHANGED: "The source card changed during sync",
        }
        for status, text in expected.items():
            app_i18n.activate("en")
            feedback, _, notifier = make_feedback()
            feedback.notify_result(SyncResult(status=status))
            notification = sent_notification(notifier)
            assert text in notification.body

    def test_mount_point_can_be_hidden(self, tmp_path):
        """关闭挂载点显示时不追加该行"""
        app_i18n.activate("en")
        feedback, _, notifier = make_feedback(show_mount_point=False)
        feedback.notify_started(tmp_path)
        assert "Mount point" not in sent_notification(notifier).body

        notifier.reset_mock()
        feedback.notify_ejected(tmp_path)
        assert "Mount point" not in sent_notification(notifier).body

    def test_dry_run_without_message(self):
        """dry-run 没有统计信息时只显示扫描完成"""
        app_i18n.activate("en")
        feedback, _, notifier = make_feedback()
        feedback.notify_result(SyncResult(status=SyncStatus.SUCCESS), dry_run=True)
        notification = sent_notification(notifier)
        assert notification.title == "NAS PhotoSync: [dry-run] scan complete"
        assert notification.body == "Scan complete"

    def test_error_detail_is_appended(self):
        """错误详情追加到正文"""
        app_i18n.activate("en")
        feedback, _, notifier = make_feedback()
        result = SyncResult(
            status=SyncStatus.ERROR,
            message="boom",
            detail="boom",
        )
        feedback.notify_result(result)
        assert "boom" in sent_notification(notifier).body

    def test_failure_without_log_path(self):
        """没有日志路径时不追加日志行"""
        app_i18n.activate("en")
        feedback, _, notifier = make_feedback(log_path="")
        feedback.notify_result(SyncResult(status=SyncStatus.ERROR))
        assert "Log:" not in sent_notification(notifier).body

    def test_no_new_photos_success_wording(self):
        """成功但无新照片时使用对应措辞"""
        app_i18n.activate("en")
        feedback, _, notifier = make_feedback()
        feedback.notify_result(SyncResult(status=SyncStatus.SUCCESS))
        assert sent_notification(notifier).body.startswith("No new photos to upload")


class TestFeedbackDiagnostics:
    """反馈诊断编排测试"""

    @staticmethod
    def _players(mode: str = "auto") -> tuple[MagicMock, MagicMock]:
        """构造带模式与结果方法的替身后端"""
        sound = MagicMock()
        sound.mode = mode
        notifier = MagicMock()
        notifier.mode = mode
        return sound, notifier

    def test_selected_and_unselected_channels(self):
        """未选通道标记 not_tested，选中通道调用测试方法"""
        sound, notifier = self._players()
        sound.test_pattern.return_value = FeedbackBackendResult(
            FeedbackChannelStatus.OK,
            "buzzer:beep",
        )
        notifier.test_notification.return_value = FeedbackBackendResult(
            FeedbackChannelStatus.DISABLED,
            None,
            "notification mode is off",
        )

        result = diagnose_feedback_channels(
            sound=sound,
            notifier=notifier,
            test_sound=True,
            test_notifications=False,
            check_only=False,
        )

        assert result.sound.selected is True
        assert result.sound.status is FeedbackChannelStatus.OK
        assert result.sound.backend == "buzzer:beep"
        assert result.notifications.selected is False
        assert result.notifications.status is FeedbackChannelStatus.NOT_TESTED
        assert result.notifications.mode == "auto"
        assert result.notifications.backend is None
        assert result.status == "ok"
        assert result.exit_code == 0
        sound.test_pattern.assert_called_once_with()
        sound.probe.assert_not_called()
        notifier.test_notification.assert_not_called()

    def test_check_only_uses_probe_without_sending_notification(self):
        """check-only 使用 probe，不构造或发送通知"""
        sound, notifier = self._players()
        sound.probe.return_value = FeedbackBackendResult(
            FeedbackChannelStatus.OK,
            "desktop:pw-play",
        )
        notifier.probe.return_value = FeedbackBackendResult(
            FeedbackChannelStatus.UNAVAILABLE,
            None,
            "no desktop session",
        )

        result = diagnose_feedback_channels(
            sound=sound,
            notifier=notifier,
            test_sound=True,
            test_notifications=True,
            check_only=True,
        )

        assert result.check_only is True
        assert result.sound.status is FeedbackChannelStatus.OK
        assert result.notifications.status is FeedbackChannelStatus.UNAVAILABLE
        assert result.status == "failed"
        assert result.exit_code == 1
        sound.probe.assert_called_once_with()
        sound.test_pattern.assert_not_called()
        notifier.probe.assert_called_once_with()
        notifier.test_notification.assert_not_called()

    def test_channel_exceptions_are_isolated(self):
        """单通道异常转为 failed，不影响另一通道结果"""
        sound, notifier = self._players()
        sound.test_pattern.side_effect = RuntimeError("boom")
        notifier.test_notification.return_value = FeedbackBackendResult(
            FeedbackChannelStatus.OK,
            "notify-send",
        )

        result = diagnose_feedback_channels(
            sound=sound,
            notifier=notifier,
            test_sound=True,
            test_notifications=True,
            check_only=False,
        )

        assert result.sound.status is FeedbackChannelStatus.FAILED
        assert result.sound.backend is None
        assert result.sound.detail == "sound test failed: boom"
        assert result.notifications.status is FeedbackChannelStatus.OK
        assert result.exit_code == 1

        sound2, notifier2 = self._players()
        sound2.probe.return_value = FeedbackBackendResult(
            FeedbackChannelStatus.OK,
            "buzzer:beep",
        )
        notifier2.probe.side_effect = RuntimeError("dbus down")
        check = diagnose_feedback_channels(
            sound=sound2,
            notifier=notifier2,
            test_sound=True,
            test_notifications=True,
            check_only=True,
        )
        assert check.notifications.status is FeedbackChannelStatus.FAILED
        assert check.notifications.detail == "notification test failed: dbus down"
        assert check.sound.status is FeedbackChannelStatus.OK

    def test_test_notification_title_uses_prefix_and_no_mount_point(self):
        """测试通知标题带项目前缀且不含挂载点等隐私信息"""
        app_i18n.activate("en")
        sound, notifier = self._players()
        sound.test_pattern.return_value = FeedbackBackendResult(
            FeedbackChannelStatus.OK,
            "buzzer:beep",
        )
        notifier.test_notification.return_value = FeedbackBackendResult(
            FeedbackChannelStatus.OK,
            "notify-send",
        )

        diagnose_feedback_channels(
            sound=sound,
            notifier=notifier,
            test_sound=False,
            test_notifications=True,
            check_only=False,
        )

        notification = notifier.test_notification.call_args.args[0]
        assert notification.title == "NAS PhotoSync: feedback test"
        assert notification.body == "Test notification from NAS PhotoSync"
        assert "Mount point" not in notification.body
