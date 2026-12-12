"""
用户反馈门面

把同步结果映射为声音提示与桌面通知。声音仍由同步流水线在结果边界调用，
通知只在一次同步结束后发送一次，避免失败分支重复弹窗。
"""

from __future__ import annotations

import logging
from pathlib import Path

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
        body = "已检测到相机卡，正在扫描并上传新照片，完成后会再通知。"
        if self.show_mount_point:
            body = f"{body}\n挂载点: {Path(mount_point)}"
        self._send(Notification(title="NAS PhotoSync：开始同步", body=body))

    def notify_ejected(self, mount_point: Path) -> None:
        """
        通知用户 SD 卡已被自动卸载，并说明如何调整策略

        Args:
            mount_point: 已卸载的挂载点
        """
        if not self._notify_ejected:
            return
        body = (
            "同步结束，已由 NAS PhotoSync 自动卸载 SD 卡。"
            "\n如需保留卡片以便手动操作，请将配置 "
            'storage.eject_after_sync 设为 "never"，或运行时加 --no-eject。'
        )
        if self.show_mount_point:
            body = f"{body}\n挂载点: {Path(mount_point)}"
        self._send(Notification(title="NAS PhotoSync：SD 卡已自动卸载", body=body))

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
            logger.debug("构造通知失败: %s", exc)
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
            logger.debug("发送通知失败: %s", exc)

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
            title = "NAS PhotoSync：[dry-run] 扫描完成"
            body = result.message or "扫描完成"
            return Notification(title=title, body=self._with_details(body, result))

        if result.status in {SyncStatus.SUCCESS, SyncStatus.NO_PHOTOS}:
            if result.status is SyncStatus.SUCCESS and result.uploaded > 0:
                title = "NAS PhotoSync：同步完成"
                body = f"已上传 {result.uploaded} 张照片"
                return Notification(title=title, body=self._with_details(body, result))
            if not self.notify_no_photos:
                return None
            title = "NAS PhotoSync：没有新照片"
            body = result.message or "没有新照片需要上传"
            return Notification(title=title, body=self._with_details(body, result))

        title = "NAS PhotoSync：同步失败"
        body = result.message or result.status.value
        if result.uploaded > 0:
            body = f"{body}\n已上传 {result.uploaded} 张"
        if self.log_path:
            body = f"{body}\n日志: {self.log_path}"
        return Notification(
            title=title,
            body=self._with_details(body, result),
            urgency="critical",
        )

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
        return f"{body}\n挂载点: {Path(result.mount_point)}"
