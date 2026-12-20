"""
用户反馈门面

把同步结果映射为声音提示与桌面通知。声音仍由同步流水线在结果边界调用，
通知只在一次同步结束后发送一次，避免失败分支重复弹窗。
"""

from __future__ import annotations

import logging
from pathlib import Path

from nas_photosync.core.feedback import (
    CHANNEL_NOTIFICATIONS,
    CHANNEL_SOUND,
    FeedbackBackendResult,
    FeedbackChannelResult,
    FeedbackChannelStatus,
    FeedbackTestResult,
)
from nas_photosync.core.i18n import tr, trn
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.platforms.notify import DesktopNotifier, Notification
from nas_photosync.platforms.sound import SoundPlayer

logger = logging.getLogger(__name__)


class Feedback:
    """组合声音与桌面通知的用户反馈"""

    def __init__(
        self,
        *,
        sound: SoundPlayer,
        notifier: DesktopNotifier,
        notify_no_photos: bool = True,
        notify_started: bool = True,
        notify_ejected: bool = True,
        show_mount_point: bool = True,
        log_path: str = "",
    ) -> None:
        """
        初始化反馈门面

        Args:
            sound: 声音播放器
            notifier: 桌面通知器
            notify_no_photos: 无新照片时是否通知
            notify_started: 开始同步时是否通知
            notify_ejected: 自动卸载 SD 卡后是否通知
            show_mount_point: 通知正文是否显示挂载点
            log_path: 日志文件路径，失败通知中提示
        """
        self.sound = sound
        self.notifier = notifier
        self.notify_no_photos = notify_no_photos
        self._notify_started = notify_started
        self._notify_ejected = notify_ejected
        self.show_mount_point = show_mount_point
        self.log_path = log_path

    def play_success(self) -> None:
        """播放成功提示音"""
        self.sound.play_success()

    def play_failure(self) -> None:
        """播放失败提示音"""
        self.sound.play_failure()

    def notify_started(self, mount_point: Path) -> None:
        """
        通知用户同步已经开始

        Args:
            mount_point: 已识别的相机卡挂载点
        """
        if not self._notify_started:
            return
        body = tr(
            "Camera card detected. Scanning and uploading new photos; "
            "you will be notified when it finishes."
        )
        if self.show_mount_point:
            body = f"{body}\n{tr('Mount point: %(path)s', path=mount_point)}"
        self._send(
            Notification(
                title=tr("NAS PhotoSync: %(title)s", title=tr("sync started")),
                body=body,
            )
        )

    def notify_ejected(self, mount_point: Path) -> None:
        """
        通知用户 SD 卡已被自动卸载，并说明如何调整策略

        Args:
            mount_point: 已卸载的挂载点
        """
        if not self._notify_ejected:
            return
        body = tr(
            "Sync finished and NAS PhotoSync ejected the SD card.\n"
            'To keep the card mounted, set source.eject to "never", '
            "or pass --no-eject."
        )
        if self.show_mount_point:
            body = f"{body}\n{tr('Mount point: %(path)s', path=mount_point)}"
        self._send(
            Notification(
                title=tr("NAS PhotoSync: %(title)s", title=tr("SD card ejected")),
                body=body,
            )
        )

    def notify_result(self, result: SyncResult, *, dry_run: bool = False) -> None:
        """
        根据同步结果发送一次桌面通知

        Args:
            result: 同步结果
            dry_run: 是否为只扫描不上传的 dry-run
        """
        try:
            notification = self._build_notification(result, dry_run=dry_run)
        except Exception as exc:  # noqa: BLE001 - 通知不得影响主流程
            logger.debug("Failed to build notification: %s", exc)
            return
        if notification is not None:
            self._send(notification)

    def _send(self, notification: Notification) -> None:
        """
        发送通知，异常不外抛

        Args:
            notification: 待发送通知
        """
        try:
            self.notifier.notify(notification)
        except Exception as exc:  # noqa: BLE001 - 通知不得影响主流程
            logger.debug("Failed to send notification: %s", exc)

    def _build_notification(
        self,
        result: SyncResult,
        *,
        dry_run: bool,
    ) -> Notification | None:
        """
        根据结果构造通知

        Args:
            result: 同步结果
            dry_run: 是否为 dry-run

        Returns:
            通知对象；按配置应跳过时返回 ``None``
        """
        if result.benign:
            return None

        if dry_run:
            body = tr("Scan complete")
            if result.message:
                body = f"{body}\n{result.message}"
            return Notification(
                title=tr(
                    "NAS PhotoSync: %(title)s",
                    title=tr("[dry-run] scan complete"),
                ),
                body=self._with_details(body, result),
            )

        if result.status in {SyncStatus.SUCCESS, SyncStatus.NO_PHOTOS}:
            if result.status is SyncStatus.SUCCESS and result.uploaded > 0:
                return Notification(
                    title=tr("NAS PhotoSync: %(title)s", title=tr("sync complete")),
                    body=self._with_details(self._uploaded_body(result), result),
                )
            if not self.notify_no_photos:
                return None
            return Notification(
                title=tr("NAS PhotoSync: %(title)s", title=tr("no new photos")),
                body=self._with_details(self._no_photos_body(result), result),
            )

        body = self._failure_body(result)
        if result.uploaded > 0:
            body = f"{body}\n{self._uploaded_body(result)}"
        if result.detail and result.detail not in body:
            body = f"{body}\n{result.detail}"
        if self.log_path:
            body = f"{body}\n{tr('Log: %(path)s', path=self.log_path)}"
        return Notification(
            title=tr("NAS PhotoSync: %(title)s", title=tr("sync failed")),
            body=self._with_details(body, result),
            urgency="critical",
        )

    def _uploaded_body(self, result: SyncResult) -> str:
        """
        构造“已上传 N 张照片”的文案

        Args:
            result: 同步结果

        Returns:
            已本地化的上传数量文案
        """
        return trn(
            "Uploaded %(n)d photo",
            "Uploaded %(n)d photos",
            result.uploaded,
        )

    def _no_photos_body(self, result: SyncResult) -> str:
        """
        构造“无照片”类文案

        Args:
            result: 同步结果

        Returns:
            空卡与“没有新照片”使用不同措辞
        """
        if result.status is SyncStatus.NO_PHOTOS:
            return tr("No photos on the SD card")
        return tr("No new photos to upload")

    def _failure_body(self, result: SyncResult) -> str:
        """
        按状态码构造失败通知正文

        只使用结构化字段，不依赖可能仍是中文的 ``message``，这样英文用户
        也能得到完整英文文案。

        Args:
            result: 同步结果

        Returns:
            已本地化的失败原因
        """
        if result.status is SyncStatus.MOUNT_NOT_FOUND:
            return tr(
                "Could not find the mount point for device %(device)s",
                device=result.device or "-",
            )
        if result.status is SyncStatus.NOT_CAMERA_CARD:
            return tr("No camera SD card detected")
        if result.status is SyncStatus.NAS_UNREACHABLE:
            return tr("Cannot reach the NAS")
        if result.status is SyncStatus.HOST_KEY_MISSING:
            return tr("The NAS host key is missing from known_hosts")
        if result.status is SyncStatus.TARGET_UNWRITABLE:
            return tr("Cannot write to the NAS target directory")
        if result.status is SyncStatus.TARGET_UNSUPPORTED:
            return tr("The NAS target does not support atomic no-overwrite placement")
        if result.status is SyncStatus.LOCAL_CACHE_FULL:
            return tr("Not enough free space for the local cache")
        if result.status is SyncStatus.SOURCE_CHANGED:
            return tr("The source card changed during sync")
        if result.status is SyncStatus.UPLOAD_FAILED:
            return trn(
                "Upload failed for %(n)d photo",
                "Upload failed for %(n)d photos",
                result.failed,
            )
        return tr("Sync failed")

    def _with_details(self, body: str, result: SyncResult) -> str:
        """
        在正文后附加挂载点

        Args:
            body: 原始正文
            result: 同步结果

        Returns:
            需要显示挂载点时追加一行
        """
        if not self.show_mount_point or result.mount_point is None:
            return body
        return f"{body}\n{tr('Mount point: %(path)s', path=result.mount_point)}"


def diagnose_feedback_channels(
    *,
    sound: SoundPlayer,
    notifier: DesktopNotifier,
    test_sound: bool,
    test_notifications: bool,
    check_only: bool,
) -> FeedbackTestResult:
    """
    编排声音与桌面通知通道的诊断测试

    每个通道独立捕获异常，保证一个后端故障不会阻止另一个通道报告结果；
    未选中的通道保留配置模式并标记为 ``not_tested``。

    Args:
        sound: 已装配的声音播放器
        notifier: 已装配的桌面通知器
        test_sound: 是否测试声音通道
        test_notifications: 是否测试桌面通知通道
        check_only: 是否只探测而不实际播放/发送

    Returns:
        :class:`FeedbackTestResult`
    """
    sound_result = _test_sound_channel(
        sound,
        selected=test_sound,
        check_only=check_only,
    )
    notification_result = _test_notification_channel(
        notifier,
        selected=test_notifications,
        check_only=check_only,
    )
    return FeedbackTestResult(
        sound=sound_result,
        notifications=notification_result,
        check_only=check_only,
    )


def _test_sound_channel(
    sound: SoundPlayer,
    *,
    selected: bool,
    check_only: bool,
) -> FeedbackChannelResult:
    """
    执行声音通道探测或实际测试

    Args:
        sound: 声音播放器
        selected: 是否选择该通道
        check_only: 是否只探测

    Returns:
        声音通道结果
    """
    if not selected:
        return FeedbackChannelResult(
            channel=CHANNEL_SOUND,
            selected=False,
            mode=sound.mode,
            status=FeedbackChannelStatus.NOT_TESTED,
        )
    try:
        backend_result = sound.probe() if check_only else sound.test_pattern()
    except Exception as exc:  # noqa: BLE001 - 诊断异常转为结构化失败
        backend_result = FeedbackBackendResult(
            status=FeedbackChannelStatus.FAILED,
            detail=f"sound test failed: {exc}",
        )
    return FeedbackChannelResult(
        channel=CHANNEL_SOUND,
        selected=True,
        mode=sound.mode,
        status=backend_result.status,
        backend=backend_result.backend,
        detail=backend_result.detail,
    )


def _test_notification_channel(
    notifier: DesktopNotifier,
    *,
    selected: bool,
    check_only: bool,
) -> FeedbackChannelResult:
    """
    执行桌面通知通道探测或实际测试

    Args:
        notifier: 桌面通知器
        selected: 是否选择该通道
        check_only: 是否只探测

    Returns:
        桌面通知通道结果
    """
    if not selected:
        return FeedbackChannelResult(
            channel=CHANNEL_NOTIFICATIONS,
            selected=False,
            mode=notifier.mode,
            status=FeedbackChannelStatus.NOT_TESTED,
        )
    try:
        if check_only:
            backend_result = notifier.probe()
        else:
            backend_result = notifier.test_notification(
                Notification(
                    title=tr(
                        "NAS PhotoSync: %(title)s",
                        title=tr("feedback test"),
                    ),
                    body=tr("Test notification from NAS PhotoSync"),
                )
            )
    except Exception as exc:  # noqa: BLE001 - 诊断异常转为结构化失败
        backend_result = FeedbackBackendResult(
            status=FeedbackChannelStatus.FAILED,
            detail=f"notification test failed: {exc}",
        )
    return FeedbackChannelResult(
        channel=CHANNEL_NOTIFICATIONS,
        selected=True,
        mode=notifier.mode,
        status=backend_result.status,
        backend=backend_result.backend,
        detail=backend_result.detail,
    )
