"""
SD卡检测模块

负责检测和识别相机SD卡。识别核心位于 :mod:`nas_photosync.source.cardcheck`：
本模块只保留平台相关的挂载/卸载/挂载点查找逻辑。

平台差异：

- POSIX：卸载优先 ``udisksctl``，再回退到 ``sudo umount``；
  挂载点查找使用 ``findmnt``；
- Windows：不支持 ``mount`` / ``umount`` / ``findmnt``，相关方法只记录
  明确提示并返回失败，不抛出异常。
"""

import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

from nas_photosync.core.filenames import contains_control_character
from nas_photosync.source.cardcheck import POLICY_BALANCED, CardVerdict, inspect_card

logger = logging.getLogger(__name__)

# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"

# 只接受简单的 /dev 设备路径和内核设备名，拒绝选项注入、路径穿越与控制字符
_DEVICE_PATH_RE = re.compile(r"^/dev/[A-Za-z0-9][A-Za-z0-9._-]*$")
_DEVICE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _validate_mount_point(mount_point: Path) -> str | None:
    """
    校验挂载点路径可供外部命令安全使用

    Args:
        mount_point: 待校验的挂载点

    Returns:
        合法的绝对路径字符串；路径为空、非绝对、以 ``-`` 开头或含控制字符时
        返回 ``None``
    """
    raw = str(mount_point)
    if not raw or raw.startswith("-") or contains_control_character(raw):
        return None
    if not Path(raw).is_absolute():
        return None
    return raw


def _validate_device_path(device: str) -> str | None:
    """
    校验 ``/dev`` 下的块设备路径

    Args:
        device: 设备路径

    Returns:
        合法的设备路径；不是简单 ``/dev/...`` 路径或含控制字符时返回 ``None``
    """
    if contains_control_character(device):
        return None
    if _DEVICE_PATH_RE.fullmatch(device) is None:
        return None
    return device


def _as_bool(value: object) -> bool:
    """
    将 ``lsblk --json`` 布尔字段转换为布尔值

    Args:
        value: JSON 字段值

    Returns:
        对应的布尔值
    """
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true"}
    return value is True or value == 1


def _is_candidate_device(device: str) -> bool:
    """
    校验块设备属于可移动/热插拔/USB 或 mmc 相机卡候选卷

    通过 ``lsblk --json --nodeps`` 读取传输类型与可移动/热插拔属性；任何
    查询失败或输出结构异常都按非候选设备处理（fail-closed），避免对系统盘
    执行卸载。

    Args:
        device: 已验证的 ``/dev/...`` 设备路径

    Returns:
        属于 USB/mmc、可移动或热插拔设备时返回 ``True``
    """
    try:
        result = subprocess.run(
            [
                "lsblk",
                "--json",
                "--nodeps",
                "--output",
                "TRAN,RM,HOTPLUG",
                device,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return False
    try:
        payload = json.loads(result.stdout or "")
    except (json.JSONDecodeError, TypeError):
        return False
    rows = payload.get("blockdevices") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return False
    row = rows[0]
    transport = str(row.get("tran") or "").strip().lower()
    return (
        transport in {"usb", "mmc"}
        or _as_bool(row.get("rm"))
        or _as_bool(row.get("hotplug"))
    )


class SDCardDetector:
    """SD卡检测器"""

    def __init__(self) -> None:
        """初始化检测器"""
        # findmnt 缺失只提示一次，避免 udev 重试期间重复刷屏
        self._mount_command_error_logged = False

    def detect_camera_sd_card(
        self,
        mount_point: Path,
        *,
        policy: str = POLICY_BALANCED,
        log: bool = True,
        include_videos: bool = True,
    ) -> bool:
        """
        检测挂载点是否为相机SD卡

        识别基于卡内容，不再检查容量或固定文件名模式：

        1. 挂载点存在；
        2. 根目录存在 ``DCIM``；
        3. ``DCIM`` 下存在 DCF 子目录和 JPG/RAW/HEIF 或视频媒体文件；
        4. ``strict`` 模式还要求完整相机 EXIF，或有效的 HEIF/视频文件头。

        Args:
            mount_point: 挂载点路径
            policy: 识别策略（strict/balanced/manual）
            log: 命中时是否以 INFO 记录。轮询场景（例如等待卡移除）每秒调用
                一次，应传 ``False`` 降为 DEBUG，避免日志刷屏
            include_videos: 视频是否参与识别

        Returns:
            是否为相机SD卡
        """
        verdict: CardVerdict = inspect_card(
            mount_point,
            policy=policy,
            include_videos=include_videos,
        )
        if verdict.is_camera:
            if log:
                logger.info(
                    "Camera SD card detected: %s (%s, %s, media=%s)",
                    mount_point,
                    verdict.policy,
                    verdict.reason,
                    verdict.media_total,
                )
            else:
                logger.debug(
                    "Camera SD card still present: %s (media=%s)",
                    mount_point,
                    verdict.media_total,
                )
        else:
            logger.debug("Not a camera SD card: %s (%s)", mount_point, verdict.reason)
        return verdict.is_camera

    def inspect(
        self,
        mount_point: Path,
        *,
        policy: str = POLICY_BALANCED,
        include_videos: bool = True,
    ) -> CardVerdict:
        """
        返回完整识别结果，供诊断命令使用

        Args:
            mount_point: 挂载点路径
            policy: 识别策略
            include_videos: 视频是否参与识别

        Returns:
            :class:`CardVerdict` 识别结果
        """
        return inspect_card(
            mount_point,
            policy=policy,
            include_videos=include_videos,
        )

    def mount_sd_card(self, device: str, mount_point: Path) -> bool:
        """
        挂载SD卡（仅 POSIX）

        Args:
            device: 设备路径，如 /dev/sda1
            mount_point: 挂载点

        Returns:
            是否成功；Windows 或命令缺失时返回 False
        """
        if IS_WINDOWS:
            logger.warning(
                "Windows does not support mounting via the mount command; "
                "rely on system automount: %s",
                device,
            )
            return False

        safe_device = _validate_device_path(device)
        safe_mount_point = _validate_mount_point(mount_point)
        if safe_device is None or safe_mount_point is None:
            logger.warning(
                "Refusing unsafe mount request: device=%r mount_point=%r",
                device,
                mount_point,
            )
            return False

        try:
            # 创建挂载点
            mount_point.mkdir(parents=True, exist_ok=True)

            # 挂载：-- 结束 mount 选项解析，避免路径被当作选项
            subprocess.run(
                ["sudo", "mount", "--", safe_device, safe_mount_point],
                check=True,
                capture_output=True,
            )

            logger.info("Mounted %s at %s", device, mount_point)
            return True

        except subprocess.CalledProcessError as e:
            logger.error("Mount failed: %s", e.stderr.decode())
            return False
        except (FileNotFoundError, OSError) as e:
            logger.error("Mount failed (command unavailable): %s", e)
            return False

    def _find_mount_source(self, mount_point: Path) -> str | None:
        """
        查找挂载点对应的块设备路径

        Args:
            mount_point: 挂载点

        Returns:
            ``/dev/...`` 路径；无法确定时返回 ``None``
        """
        safe_mount_point = _validate_mount_point(mount_point)
        if safe_mount_point is None:
            logger.warning("Refusing to inspect unsafe mount point: %r", mount_point)
            return None
        try:
            result = subprocess.run(
                [
                    "findmnt",
                    "--noheadings",
                    "--output",
                    "SOURCE,TARGET",
                    "--mountpoint",
                    safe_mount_point,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=True,
            )
        except (subprocess.CalledProcessError, FileNotFoundError, OSError):
            return None
        lines = result.stdout.strip().splitlines()
        if len(lines) != 1:
            return None
        parts = lines[0].strip().split(None, 1)
        if len(parts) != 2:
            return None
        source, target = parts
        device = _validate_device_path(source)
        if device is None:
            return None
        raw_target = target.strip()
        if (
            not raw_target
            or raw_target.startswith("-")
            or contains_control_character(raw_target)
            or not Path(raw_target).is_absolute()
        ):
            return None
        if os.path.realpath(raw_target) != os.path.realpath(safe_mount_point):
            logger.warning(
                "Refusing to inspect %s: findmnt target %s does not match mount point",
                mount_point,
                raw_target,
            )
            return None
        if not _is_candidate_device(device):
            logger.warning(
                "Refusing to unmount %s: device %s is not a removable camera-card "
                "candidate",
                mount_point,
                device,
            )
            return None
        return device

    def unmount_sd_card(self, mount_point: Path, *, allow_sudo: bool = True) -> bool:
        """
        卸载SD卡

        POSIX 下优先使用 udisksctl（无需 sudo）。``allow_sudo`` 为 ``True``
        时，udisksctl 失败会回退到 ``sudo umount``；为 ``False`` 时只尝试
        udisksctl，适合 watch 的 ``auto`` 策略，避免在普通用户会话里触发
        sudo 交互。Windows 不支持自动卸载，只记录提示并返回 False，不抛出
        异常。

        Args:
            mount_point: 挂载点
            allow_sudo: 是否允许回退到 ``sudo umount``

        Returns:
            是否成功；Windows、命令缺失或不允许 sudo 且 udisksctl 失败时
            返回 False
        """
        if IS_WINDOWS:
            logger.info(
                "Windows does not support ejecting the SD card: %s", mount_point
            )
            return False

        safe_mount_point = _validate_mount_point(mount_point)
        if safe_mount_point is None:
            logger.warning("Refusing to unmount unsafe mount point: %r", mount_point)
            return False

        # 优先尝试 udisksctl（无需 sudo）。注意 udisksctl unmount -p
        # 接收的是 D-Bus object path，不是挂载点；这里使用 -b 块设备。
        # 必须先确认挂载点来自 /dev 块设备，避免对任意目录执行 sudo umount。
        device = self._find_mount_source(mount_point)
        if device is None:
            logger.warning(
                "Refusing to unmount %s: cannot verify a /dev block device source",
                mount_point,
            )
            return False

        try:
            subprocess.run(
                ["udisksctl", "unmount", "-b", device],
                check=True,
                capture_output=True,
            )

            logger.info("Unmounted %s (via udisksctl)", mount_point)
            return True

        except subprocess.CalledProcessError as e:
            logger.debug(
                "udisksctl unmount failed: %s; trying sudo umount",
                e.stderr.decode(),
            )
        except (FileNotFoundError, OSError) as e:
            logger.debug("udisksctl unavailable: %s; trying sudo umount", e)

        if not allow_sudo:
            logger.info("sudo fallback disabled; skipping eject: %s", mount_point)
            return False

        # 回退到 sudo umount；-- 结束选项解析
        try:
            subprocess.run(
                ["sudo", "umount", "--", safe_mount_point],
                check=True,
                capture_output=True,
            )

            logger.info("Unmounted %s (via sudo umount)", mount_point)
            return True

        except subprocess.CalledProcessError as e:
            logger.error("Eject failed: %s", e.stderr.decode())
            return False
        except (FileNotFoundError, OSError) as e:
            logger.error("Eject failed (command unavailable): %s", e)
            return False

    def find_mount_point(self, device_name: str) -> Path | None:
        """
        根据设备名称查找挂载点（仅 POSIX）

        Args:
            device_name: 设备名称，如 sda1

        Returns:
            挂载点路径，如果未找到或平台不支持则返回 None
        """
        if IS_WINDOWS:
            logger.warning(
                "Windows does not support finding mount points via findmnt: %s",
                device_name,
            )
            return None

        if _DEVICE_NAME_RE.fullmatch(device_name) is None:
            logger.warning(
                "Refusing to find mount point for invalid device: %r", device_name
            )
            return None

        try:
            # 使用 findmnt 命令查找挂载点；-- 防止设备路径被当作选项
            result = subprocess.run(
                ["findmnt", "-n", "-o", "TARGET", "--", f"/dev/{device_name}"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=True,
            )

            mount_point = result.stdout.strip()
            if mount_point:
                if (
                    mount_point.startswith("-")
                    or contains_control_character(mount_point)
                    or not Path(mount_point).is_absolute()
                ):
                    logger.warning(
                        "Ignoring unexpected mount point for device %s: %r",
                        device_name,
                        mount_point,
                    )
                    return None
                logger.info(
                    "Found mount point for device %s: %s", device_name, mount_point
                )
                return Path(mount_point)

            # 设备尚未挂载是 udev 等待期间的正常状态，重试时只记 debug
            logger.debug("Device %s is not mounted", device_name)
            return None

        except subprocess.CalledProcessError as e:
            # findmnt 在设备未挂载时返回非零，属于正常情况，避免重试刷屏
            logger.debug("Device %s is not mounted: %s", device_name, e)
            return None
        except (FileNotFoundError, OSError) as e:
            if not self._mount_command_error_logged:
                logger.error("Failed to find mount point (command unavailable): %s", e)
                self._mount_command_error_logged = True
            else:
                logger.debug("Mount-point command still unavailable: %s", e)
            return None
