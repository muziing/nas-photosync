"""
SD卡检测模块

负责检测和识别相机SD卡。识别核心位于 :mod:`nas_photosync.device.cardcheck`：
本模块只保留平台相关的挂载/卸载/挂载点查找逻辑。

平台差异：

- POSIX：卸载优先 ``udisksctl``，再回退到 ``sudo umount``；
  挂载点查找使用 ``findmnt``；
- Windows：不支持 ``mount`` / ``umount`` / ``findmnt``，相关方法只记录
  明确提示并返回失败，不抛出异常。
"""

import logging
import subprocess
import sys
from pathlib import Path

from nas_photosync.device.cardcheck import POLICY_BALANCED, CardVerdict, inspect_card

logger = logging.getLogger(__name__)

# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"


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
    ) -> bool:
        """
        检测挂载点是否为相机SD卡

        识别基于卡内容，不再检查容量或固定文件名模式：

        1. 挂载点存在；
        2. 根目录存在 ``DCIM``；
        3. ``DCIM`` 下存在 DCF 子目录和 JPG/RAW 媒体文件；
        4. ``strict`` 模式还要求媒体文件具备完整相机 EXIF。

        Args:
            mount_point: 挂载点路径
            policy: 识别策略（strict/balanced/manual）

        Returns:
            是否为相机SD卡
        """
        verdict: CardVerdict = inspect_card(
            mount_point,
            policy=policy,
        )
        if verdict.is_camera:
            logger.info(
                "检测到相机SD卡: %s (%s, %s, 媒体文件=%s)",
                mount_point,
                verdict.policy,
                verdict.reason,
                verdict.media_total,
            )
        else:
            logger.debug("不是相机SD卡: %s (%s)", mount_point, verdict.reason)
        return verdict.is_camera

    def inspect(
        self, mount_point: Path, *, policy: str = POLICY_BALANCED
    ) -> CardVerdict:
        """
        返回完整识别结果，供诊断命令使用

        Args:
            mount_point: 挂载点路径
            policy: 识别策略

        Returns:
            :class:`CardVerdict` 识别结果
        """
        return inspect_card(mount_point, policy=policy)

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
                "Windows 不支持通过 mount 命令挂载，请依赖系统自动挂载: %s",
                device,
            )
            return False

        try:
            # 创建挂载点
            mount_point.mkdir(parents=True, exist_ok=True)

            # 挂载
            subprocess.run(
                ["sudo", "mount", device, str(mount_point)],
                check=True,
                capture_output=True,
            )

            logger.info(f"已挂载 {device} 到 {mount_point}")
            return True

        except subprocess.CalledProcessError as e:
            logger.error(f"挂载失败: {e.stderr.decode()}")
            return False
        except (FileNotFoundError, OSError) as e:
            logger.error(f"挂载失败（命令不可用）: {e}")
            return False

    def _find_mount_source(self, mount_point: Path) -> str | None:
        """
        查找挂载点对应的块设备路径

        Args:
            mount_point: 挂载点

        Returns:
            ``/dev/...`` 路径；无法确定时返回 ``None``
        """
        try:
            result = subprocess.run(
                [
                    "findmnt",
                    "-n",
                    "-o",
                    "SOURCE",
                    "-T",
                    str(mount_point),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
        except subprocess.CalledProcessError, FileNotFoundError, OSError:
            return None
        source = result.stdout.strip().splitlines()
        if not source:
            return None
        device = source[0].strip()
        return device if device.startswith("/dev/") else None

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
            logger.info("Windows 不支持自动卸载 SD 卡: %s", mount_point)
            return False

        # 优先尝试 udisksctl（无需 sudo）。注意 udisksctl unmount -p
        # 接收的是 D-Bus object path，不是挂载点；这里使用 -b 块设备。
        device = self._find_mount_source(mount_point)
        if device is not None:
            try:
                subprocess.run(
                    ["udisksctl", "unmount", "-b", device],
                    check=True,
                    capture_output=True,
                )

                logger.info(f"已卸载 {mount_point}（使用 udisksctl）")
                return True

            except subprocess.CalledProcessError as e:
                logger.debug(
                    f"udisksctl 卸载失败: {e.stderr.decode()}，尝试 sudo umount"
                )
            except (FileNotFoundError, OSError) as e:
                logger.debug(f"udisksctl 不可用: {e}，尝试 sudo umount")
        else:
            logger.debug("无法确定 %s 的块设备，跳过 udisksctl", mount_point)

        if not allow_sudo:
            logger.info("未启用 sudo 回退，跳过卸载: %s", mount_point)
            return False

        # 回退到 sudo umount
        try:
            subprocess.run(
                ["sudo", "umount", str(mount_point)], check=True, capture_output=True
            )

            logger.info(f"已卸载 {mount_point}（使用 sudo umount）")
            return True

        except subprocess.CalledProcessError as e:
            logger.error(f"卸载失败: {e.stderr.decode()}")
            return False
        except (FileNotFoundError, OSError) as e:
            logger.error(f"卸载失败（命令不可用）: {e}")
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
                "Windows 不支持通过 findmnt 查找挂载点: %s",
                device_name,
            )
            return None

        try:
            # 使用 findmnt 命令查找挂载点
            result = subprocess.run(
                ["findmnt", "-n", "-o", "TARGET", f"/dev/{device_name}"],
                capture_output=True,
                text=True,
                check=True,
            )

            mount_point = result.stdout.strip()
            if mount_point:
                logger.info(f"找到设备 {device_name} 的挂载点: {mount_point}")
                return Path(mount_point)

            # 设备尚未挂载是 udev 等待期间的正常状态，重试时只记 debug
            logger.debug(f"设备 {device_name} 尚未挂载")
            return None

        except subprocess.CalledProcessError as e:
            # findmnt 在设备未挂载时返回非零，属于正常情况，避免重试刷屏
            logger.debug(f"设备 {device_name} 尚未挂载: {e}")
            return None
        except (FileNotFoundError, OSError) as e:
            if not self._mount_command_error_logged:
                logger.error(f"查找挂载点失败（命令不可用）: {e}")
                self._mount_command_error_logged = True
            else:
                logger.debug(f"查找挂载点命令仍不可用: {e}")
            return None
