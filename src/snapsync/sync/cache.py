"""
本地缓存模块

负责将 SD 卡照片批量复制到本地 SSD，提高上传性能
支持 SSD 检测和分批处理
"""

import hashlib
import logging
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from snapsync.media.scanner import PhotoFile

logger = logging.getLogger(__name__)

# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"


@dataclass
class CachedPhoto:
    """缓存的照片信息"""

    original_path: Path
    cached_path: Path
    filename: str
    size: int
    modification_time: float
    content_hash: str | None = None
    exif_datetime: datetime | None = None
    gps_latitude: float | None = None
    gps_longitude: float | None = None
    gps_datetime: datetime | None = None
    modification_time_ns: int | None = None


@dataclass
class StorageInfo:
    """存储设备信息"""

    path: Path
    is_ssd: bool
    available_bytes: int
    total_bytes: int

    @property
    def available_gb(self) -> float:
        """可用空间（GB）"""
        return self.available_bytes / (1024**3)

    @property
    def total_gb(self) -> float:
        """总空间（GB）"""
        return self.total_bytes / (1024**3)


class LocalCache:
    """本地缓存管理器"""

    def __init__(
        self,
        cache_dir: str,
        max_cache_size_gb: float = 20.0,
        check_ssd: bool = True,
    ) -> None:
        """
        初始化缓存管理器

        Args:
            cache_dir: 缓存目录路径
            max_cache_size_gb: 最大缓存大小（GB）
            check_ssd: 是否检查 SSD
        """
        self.cache_dir = Path(cache_dir).expanduser()
        self.max_cache_size_gb = max_cache_size_gb
        self.check_ssd = check_ssd
        self._session_dir: Path | None = None
        self._storage_info: StorageInfo | None = None
        self._effective_cache_size_gb: float = max_cache_size_gb

    def check_storage(self) -> StorageInfo:
        """
        检查缓存目录的存储设备信息

        Returns:
            StorageInfo 对象
        """
        # 确保缓存目录存在
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        # 获取磁盘使用情况
        stat = shutil.disk_usage(self.cache_dir)
        available_bytes = stat.free
        total_bytes = stat.total

        # 检测是否为 SSD
        is_ssd = self._detect_ssd()

        self._storage_info = StorageInfo(
            path=self.cache_dir,
            is_ssd=is_ssd,
            available_bytes=available_bytes,
            total_bytes=total_bytes,
        )

        # 计算实际可用缓存大小
        available_gb = self._storage_info.available_gb
        if available_gb < self.max_cache_size_gb:
            logger.warning(
                f"磁盘剩余空间 ({available_gb:.1f}GB) 小于配置的缓存上限 "
                f"({self.max_cache_size_gb:.1f}GB)，将使用 {available_gb:.1f}GB"
            )
            self._effective_cache_size_gb = available_gb * 0.95  # 保留 5% 余量
        else:
            self._effective_cache_size_gb = self.max_cache_size_gb

        # SSD 警告
        if self.check_ssd and not is_ssd:
            logger.warning(
                f"缓存目录 {self.cache_dir} 位于 HDD 而非 SSD，"
                "可能影响性能。建议将 cache_dir 配置为 SSD 路径。"
            )

        return self._storage_info

    def _detect_ssd(self) -> bool:
        """
        检测缓存目录是否位于 SSD

        Windows 暂不提供无依赖的物理介质类型检测，保守返回 ``True``，
        避免误报 HDD 警告。POSIX 通过 ``findmnt`` 与
        ``/sys/block/<dev>/queue/rotational`` 判断。

        Returns:
            True 如果是 SSD 或无法检测，False 如果是 HDD
        """
        if IS_WINDOWS:
            logger.debug("Windows 暂不支持 SSD 检测，假设为 SSD")
            return True

        try:
            # 查找缓存目录所在的块设备
            result = subprocess.run(
                ["findmnt", "-n", "-o", "SOURCE", str(self.cache_dir)],
                capture_output=True,
                text=True,
                timeout=5,
            )

            if result.returncode != 0:
                logger.debug("无法检测存储设备类型，假设为 SSD")
                return True

            device = result.stdout.strip()
            # 提取设备名（如 /dev/sda1 -> sda）
            device_name = Path(device).name.rstrip("0123456789")

            # 检查 rotational 属性
            rotational_path = Path(f"/sys/block/{device_name}/queue/rotational")
            if rotational_path.exists():
                rotational = rotational_path.read_text().strip()
                return rotational == "0"  # 0 = SSD, 1 = HDD

            logger.debug("无法读取 rotational 属性，假设为 SSD")
            return True

        except FileNotFoundError:
            # findmnt 不存在时不应产生误导性警告
            logger.debug("findmnt 不可用，假设为 SSD")
            return True
        except Exception as e:
            logger.debug(f"SSD 检测失败: {e}，假设为 SSD")
            return True

    def get_effective_cache_size_gb(self) -> float:
        """
        获取实际可用的缓存大小

        Returns:
            实际可用缓存大小（GB）
        """
        if self._storage_info is None:
            self.check_storage()
        return self._effective_cache_size_gb

    def create_session(self, session_id: str) -> Path:
        """
        创建一个新的缓存会话目录

        Args:
            session_id: 会话标识符（通常使用时间戳）

        Returns:
            会话目录路径
        """
        self._session_dir = self.cache_dir / session_id
        self._session_dir.mkdir(parents=True, exist_ok=True)
        logger.info(f"创建缓存会话: {self._session_dir}")
        return self._session_dir

    def calculate_batches(self, photos: list[PhotoFile]) -> list[list[PhotoFile]]:
        """
        计算分批策略

        Args:
            photos: 照片文件列表

        Returns:
            分批后的照片列表
        """
        if not photos:
            return []

        # 计算总大小
        total_size = sum(photo.size for photo in photos)
        total_size_gb = total_size / (1024**3)

        effective_size_gb = self.get_effective_cache_size_gb()

        # 如果总大小小于缓存限制，单批处理
        if total_size_gb <= effective_size_gb:
            logger.info(
                f"照片总大小 {total_size_gb:.1f}GB <= 缓存限制 "
                f"{effective_size_gb:.1f}GB，单批处理"
            )
            return [photos]

        # 分批处理
        batches: list[list[PhotoFile]] = []
        current_batch: list[PhotoFile] = []
        current_batch_size = 0
        max_batch_size = int(effective_size_gb * 1024**3 * 0.9)  # 保留 10% 余量

        for photo in photos:
            if current_batch_size + photo.size > max_batch_size and current_batch:
                batches.append(current_batch)
                current_batch = []
                current_batch_size = 0

            current_batch.append(photo)
            current_batch_size += photo.size

        if current_batch:
            batches.append(current_batch)

        logger.info(
            f"照片总大小 {total_size_gb:.1f}GB > 缓存限制 {effective_size_gb:.1f}GB，"
            f"分为 {len(batches)} 批处理"
        )

        return batches

    def cache_photos(self, photos: list[PhotoFile]) -> list[CachedPhoto]:
        """
        批量复制照片到本地缓存，同时计算 SHA-256 哈希

        在复制文件的过程中同时计算 SHA-256，避免在 SSD 上再次读取文件。
        这样可以最小化 SSD 的读取次数，延长 SSD 寿命。

        Args:
            photos: 照片文件列表

        Returns:
            缓存后的照片列表（包含 SHA-256 哈希）
        """
        if self._session_dir is None:
            raise RuntimeError("未创建缓存会话，请先调用 create_session()")

        cached_photos: list[CachedPhoto] = []
        total = len(photos)

        logger.info(f"开始缓存 {total} 张照片到本地（同时计算 SHA-256）...")

        for i, photo in enumerate(photos, 1):
            try:
                # 生成缓存文件路径
                cached_path = self._session_dir / photo.filename

                # 复制文件并同时计算 SHA-256
                content_hash = self._copy_and_hash(photo.path, cached_path)

                # 创建缓存照片对象
                cached_photo = CachedPhoto(
                    original_path=photo.path,
                    cached_path=cached_path,
                    filename=photo.filename,
                    size=photo.size,
                    modification_time=photo.modification_time,
                    content_hash=content_hash,  # 复制时计算的 SHA-256
                    exif_datetime=photo.exif_datetime,
                    gps_latitude=photo.gps_latitude,
                    gps_longitude=photo.gps_longitude,
                    gps_datetime=photo.gps_datetime,
                    modification_time_ns=photo.modification_time_ns,
                )
                cached_photos.append(cached_photo)

                # 显示进度
                if i % 100 == 0 or i == total:
                    logger.info(f"缓存进度: {i}/{total}")

            except Exception as e:
                logger.error(f"缓存照片失败 {photo.path}: {e}")

        logger.info(f"缓存完成: 成功 {len(cached_photos)}/{total}")
        return cached_photos

    def _copy_and_hash(
        self, src_path: Path, dst_path: Path, chunk_size: int = 1024 * 1024
    ) -> str:
        """
        复制文件并计算 SHA-256 哈希

        在一次读取过程中同时完成复制和哈希计算，
        避免多次读取文件，提高效率。

        Args:
            src_path: 源文件路径
            dst_path: 目标文件路径
            chunk_size: 读取块大小

        Returns:
            SHA-256 哈希字符串
        """
        digest = hashlib.sha256()

        with open(src_path, "rb") as src, open(dst_path, "wb") as dst:
            while chunk := src.read(chunk_size):
                dst.write(chunk)
                digest.update(chunk)

        return digest.hexdigest()

    def cleanup(self) -> bool:
        """
        清理缓存目录

        Returns:
            是否成功
        """
        if self._session_dir is None:
            logger.warning("没有活动的缓存会话")
            return True

        try:
            shutil.rmtree(self._session_dir)
            logger.info(f"已清理缓存: {self._session_dir}")
            self._session_dir = None
            return True
        except Exception as e:
            logger.error(f"清理缓存失败: {e}")
            return False

    def get_cache_size(self) -> int:
        """
        获取当前缓存大小（字节）

        Returns:
            缓存大小
        """
        if self._session_dir is None or not self._session_dir.exists():
            return 0

        total_size = 0
        for file_path in self._session_dir.iterdir():
            if file_path.is_file():
                total_size += file_path.stat().st_size

        return total_size

    def get_cache_file_count(self) -> int:
        """
        获取当前缓存文件数量

        Returns:
            文件数量
        """
        if self._session_dir is None or not self._session_dir.exists():
            return 0

        return len(list(self._session_dir.iterdir()))

    @property
    def session_dir(self) -> Path | None:
        """获取当前会话目录"""
        return self._session_dir

    @property
    def storage_info(self) -> StorageInfo | None:
        """获取存储设备信息"""
        return self._storage_info
