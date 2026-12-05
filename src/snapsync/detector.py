"""
SD卡检测模块

负责检测和识别相机SD卡。

平台差异：

- POSIX：容量通过 :func:`shutil.disk_usage` 读取；卸载优先 ``udisksctl``，
  再回退到 ``sudo umount``；挂载点查找使用 ``findmnt``；
- Windows：不支持 ``mount`` / ``umount`` / ``findmnt``，相关方法只记录
  明确提示并返回失败，不抛出异常。
"""

import logging
import shutil
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"


class SDCardDetector:
    """SD卡检测器"""

    def __init__(self, min_size_gb: float = 30, max_size_gb: float = 256) -> None:
        """
        初始化检测器

        Args:
            min_size_gb: SD卡最小容量（GB）
            max_size_gb: SD卡最大容量（GB）
        """
        self.min_size_gb = min_size_gb
        self.max_size_gb = max_size_gb

    def detect_camera_sd_card(
        self,
        mount_point: Path,
        require_photos: bool = True,
    ) -> bool:
        """
        检测挂载点是否为相机SD卡

        检测条件：
        1. 挂载点存在
        2. 包含DCIM目录
        3. 容量在合理范围内
        4. ``require_photos=True`` 时，DCIM 目录下还需存在 ``DSC_*.JPG``

        ``require_photos`` 用于区分两种语义：

        - ``True``（默认）：保留 udev / systemd 模式原有行为，必须至少
          有一张匹配照片；
        - ``False``：watch 模式使用，只要求 ``DCIM`` 与容量，空卡也会被
          识别并进入同步流程，由扫描阶段报告“无照片”。

        Args:
            mount_point: 挂载点路径
            require_photos: 是否要求卡内至少有一张匹配照片

        Returns:
            是否为相机SD卡
        """
        if not mount_point.exists():
            logger.warning(f"挂载点不存在: {mount_point}")
            return False

        # 检查DCIM目录
        dcim_dir = mount_point / "DCIM"
        if not dcim_dir.exists():
            logger.debug(f"未找到DCIM目录: {dcim_dir}")
            return False

        # 检查容量
        is_valid_size, size_gb = self._check_capacity(mount_point)
        if not is_valid_size:
            logger.debug(f"SD卡容量不符合要求: {size_gb:.1f}GB")
            return False

        # watch 语义下不要求照片，避免完整遍历空卡
        if require_photos:
            # 短路：只要找到第一张匹配照片即可，不再遍历整张卡
            first_photo = next(dcim_dir.rglob("DSC_*.JPG"), None)
            if first_photo is None:
                logger.debug("未找到相机照片文件")
                return False

            logger.info(
                f"检测到相机SD卡: {mount_point}, 容量: {size_gb:.1f}GB, "
                f"照片: {first_photo.name}"
            )
            return True

        logger.info(
            f"检测到相机SD卡: {mount_point}, 容量: {size_gb:.1f}GB（不要求照片）"
        )
        return True

    def _check_capacity(self, mount_point: Path) -> tuple[bool, float]:
        """
        检查挂载点容量

        使用跨平台的 :func:`shutil.disk_usage` 读取总容量，避免依赖
        POSIX 专属的 ``df`` 命令。

        Args:
            mount_point: 挂载点路径

        Returns:
            (是否符合要求, 容量GB)；读取失败时返回 ``(False, 0.0)``
        """
        try:
            total_bytes = shutil.disk_usage(mount_point).total
            size_gb = total_bytes / (1024**3)

            is_valid = self.min_size_gb <= size_gb <= self.max_size_gb
            return is_valid, size_gb

        except Exception as e:
            logger.error(f"检查容量失败: {e}")
            return False, 0.0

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

        # 优先尝试 udisksctl（无需 sudo）
        try:
            subprocess.run(
                ["udisksctl", "unmount", "-p", str(mount_point)],
                check=True,
                capture_output=True,
            )

            logger.info(f"已卸载 {mount_point}（使用 udisksctl）")
            return True

        except subprocess.CalledProcessError as e:
            logger.debug(f"udisksctl 卸载失败: {e.stderr.decode()}，尝试 sudo umount")
        except (FileNotFoundError, OSError) as e:
            logger.debug(f"udisksctl 不可用: {e}，尝试 sudo umount")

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
            else:
                logger.warning(f"设备 {device_name} 未挂载")
                return None

        except subprocess.CalledProcessError as e:
            logger.error(f"查找挂载点失败: {e}")
            return None
        except (FileNotFoundError, OSError) as e:
            logger.error(f"查找挂载点失败（命令不可用）: {e}")
            return None
