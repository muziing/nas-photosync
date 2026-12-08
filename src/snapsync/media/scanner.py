"""
文件扫描模块

负责扫描SD卡中的照片文件，计算文件哈希，读取EXIF信息
"""

import hashlib
import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import exifread

from snapsync.device.cardcheck import MEDIA_EXTENSIONS

logger = logging.getLogger(__name__)

# 扫描时跳过的系统/回收站目录（大小写不敏感）
SKIP_DIR_NAMES = frozenset(
    {
        "system volume information",
        "$recycle.bin",
        ".trashes",
        ".trash",
        "lost.dir",
        "found.000",
    }
)

# 从 DCIM 起最多递归层数
DEFAULT_MAX_DEPTH = 3


@dataclass
class PhotoFile:
    """照片文件信息"""

    path: Path
    filename: str
    size: int
    modification_time: float
    content_hash: str | None = None  # SHA-256
    exif_datetime: datetime | None = None  # EXIF 拍摄时间
    gps_latitude: float | None = None  # GPS 纬度
    gps_longitude: float | None = None  # GPS 经度
    gps_datetime: datetime | None = None  # GPS 时间（UTC）
    modification_time_ns: int | None = None  # 纳秒级修改时间（清单匹配用）
    source_path: Path | None = None  # 缓存照片对应的原始 SD 卡路径


def _find_casefold_child(parent: Path, name: str) -> Path | None:
    """
    按大小写不敏感方式查找直接子项

    Args:
        parent: 父目录
        name: 目标名称

    Returns:
        匹配路径；不存在或读取失败时返回 ``None``
    """
    target = name.casefold()
    try:
        with os.scandir(parent) as entries:
            for entry in entries:
                if entry.name.casefold() == target:
                    return Path(entry.path)
    except OSError:
        return None
    return None


class PhotoScanner:
    """照片扫描器"""

    def __init__(self, *, max_depth: int = DEFAULT_MAX_DEPTH) -> None:
        """
        初始化扫描器

        Args:
            max_depth: 从扫描根目录起最大递归层数
        """
        self.max_depth = max(0, int(max_depth))

    def scan_directory(self, directory: Path) -> list[PhotoFile]:
        """
        扫描目录中的 JPG/RAW 照片文件（仅获取文件列表，不读取内容）

        如果传入的目录下存在 ``DCIM``，生产语义会从 ``DCIM`` 开始扫描；
        否则按传入目录本身扫描，保留测试/内部 API 的兼容行为。

        为了最小化 SD 卡读取次数，此方法只获取文件元数据，不读取文件内容
        或 EXIF 信息。EXIF 信息将在文件复制到 SSD 后读取。

        Args:
            directory: 挂载点或照片目录

        Returns:
            照片文件列表（不含 EXIF 信息）
        """
        scan_root = directory
        dcim = _find_casefold_child(directory, "DCIM")
        if dcim is not None and dcim.is_dir() and not dcim.is_symlink():
            scan_root = dcim

        photos: list[PhotoFile] = []
        self._scan_dir(scan_root, photos, depth=0)
        photos.sort(key=lambda item: str(item.path))
        logger.info(f"扫描完成，发现 {len(photos)} 张照片")
        return photos

    def _scan_dir(
        self,
        directory: Path,
        photos: list[PhotoFile],
        *,
        depth: int,
    ) -> None:
        """
        递归扫描一个目录

        Args:
            directory: 当前目录
            photos: 输出列表
            depth: 当前相对扫描根的深度
        """
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if depth >= self.max_depth:
                                continue
                            if entry.name.casefold() in SKIP_DIR_NAMES:
                                continue
                            self._scan_dir(
                                Path(entry.path),
                                photos,
                                depth=depth + 1,
                            )
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        continue

                    ext = os.path.splitext(entry.name)[1].lower()
                    if ext not in MEDIA_EXTENSIONS:
                        continue

                    path = Path(entry.path)
                    try:
                        stat = entry.stat(follow_symlinks=False)
                        if stat.st_size <= 0:
                            continue
                        photos.append(
                            PhotoFile(
                                path=path,
                                filename=entry.name,
                                size=stat.st_size,
                                modification_time=stat.st_mtime,
                                modification_time_ns=stat.st_mtime_ns,
                            )
                        )
                        logger.debug(f"发现照片: {path}")
                    except OSError as exc:
                        logger.error(f"无法读取文件 {path}: {exc}")
        except OSError as exc:
            logger.error(f"无法读取目录 {directory}: {exc}")

    def read_exif_from_photos(self, photos: list[PhotoFile]) -> list[PhotoFile]:
        """
        从照片文件中读取 EXIF 信息（在 SSD 上执行）

        此方法应在文件复制到 SSD 后调用，避免在 SD 卡上读取 EXIF。

        Args:
            photos: 照片文件列表

        Returns:
            包含 EXIF 信息的照片文件列表
        """
        total = len(photos)

        for i, photo in enumerate(photos, 1):
            try:
                # 读取 EXIF 信息
                exif_datetime, gps_latitude, gps_longitude, gps_datetime = (
                    self._read_exif_info(photo.path)
                )
                photo.exif_datetime = exif_datetime
                photo.gps_latitude = gps_latitude
                photo.gps_longitude = gps_longitude
                photo.gps_datetime = gps_datetime

                if exif_datetime:
                    logger.debug(f"照片 {i}/{total}: EXIF拍摄时间: {exif_datetime}")
                if gps_latitude is not None and gps_longitude is not None:
                    # 不记录坐标，避免日志泄露精确位置
                    logger.debug(f"照片 {i}/{total}: 已读取 GPS 信息")

                if i % 100 == 0 or i == total:
                    logger.info(f"读取EXIF进度: {i}/{total}")
            except Exception as e:
                logger.error(f"读取EXIF失败 {photo.path}: {e}")

        return photos

    def read_exif_datetime(self, file_path: Path) -> datetime | None:
        """
        只读取 EXIF 拍摄时间

        用于快速跳过 L1：只解析 JPEG 头部 EXIF，不读取 GPS，不提取缩略图，
        避免完整读取大文件。读取失败时返回 ``None``，调用方应回退全量哈希。

        Args:
            file_path: 照片路径

        Returns:
            EXIF 拍摄时间；无法读取时返回 ``None``
        """
        try:
            with open(file_path, "rb") as handle:
                tags = exifread.process_file(
                    handle,
                    details=False,
                    extract_thumbnail=False,
                )
            return self._read_exif_datetime_from_tags(tags)
        except Exception as exc:  # noqa: BLE001 - 第三方解析异常类型较多
            logger.debug("快速读取 EXIF 时间失败 %s: %s", file_path, exc)
            return None

    def _read_exif_info(
        self, file_path: Path
    ) -> tuple[datetime | None, float | None, float | None, datetime | None]:
        """
        从照片文件中读取EXIF信息

        Args:
            file_path: 照片文件路径

        Returns:
            (拍摄时间, GPS纬度, GPS经度, GPS时间) 元组
        """
        exif_datetime = None
        gps_latitude = None
        gps_longitude = None
        gps_datetime = None

        try:
            with open(file_path, "rb") as f:
                tags = exifread.process_file(f, details=False)

            # 读取拍摄时间
            exif_datetime = self._read_exif_datetime_from_tags(tags)

            # 读取 GPS 信息
            gps_latitude, gps_longitude = self._read_gps_coordinates(tags)
            gps_datetime = self._read_gps_datetime(tags)

            return exif_datetime, gps_latitude, gps_longitude, gps_datetime

        except Exception as e:
            logger.warning(f"读取EXIF失败 {file_path}: {e}")
            return None, None, None, None

    def _read_exif_datetime_from_tags(self, tags: dict[str, Any]) -> datetime | None:
        """
        从EXIF标签中读取拍摄时间

        优先读取 DateTimeOriginal（拍摄时间），
        如果不存在则尝试 DateTimeDigitized（数字化时间），
        最后回退到 DateTime（文件修改时间）。

        Args:
            tags: EXIF标签字典

        Returns:
            拍摄时间的datetime对象，如果无法读取则返回None
        """
        # 按优先级尝试不同的时间标签
        time_tags = [
            "EXIF DateTimeOriginal",  # 拍摄时间（最优先）
            "EXIF DateTimeDigitized",  # 数字化时间
            "Image DateTime",  # 文件修改时间
        ]

        for tag_name in time_tags:
            if tag_name in tags:
                time_str = str(tags[tag_name])
                dt = self._parse_exif_datetime(time_str)
                if dt is not None:
                    return dt

        logger.debug("未找到EXIF时间信息")
        return None

    def _read_gps_coordinates(
        self, tags: dict[str, Any]
    ) -> tuple[float | None, float | None]:
        """
        从EXIF标签中读取GPS坐标

        Args:
            tags: EXIF标签字典

        Returns:
            (纬度, 经度) 元组，无法读取时返回 (None, None)
        """
        try:
            # 读取纬度
            if "GPS GPSLatitude" not in tags or "GPS GPSLatitudeRef" not in tags:
                return None, None

            lat_values = tags["GPS GPSLatitude"].values
            lat_ref = str(tags["GPS GPSLatitudeRef"])

            latitude = self._convert_gps_coordinate(lat_values, lat_ref)

            # 读取经度
            if "GPS GPSLongitude" not in tags or "GPS GPSLongitudeRef" not in tags:
                return latitude, None

            lon_values = tags["GPS GPSLongitude"].values
            lon_ref = str(tags["GPS GPSLongitudeRef"])

            longitude = self._convert_gps_coordinate(lon_values, lon_ref)

            return latitude, longitude

        except Exception as e:
            logger.warning(f"读取GPS坐标失败: {e}")
            return None, None

    def _convert_gps_coordinate(self, values: list[Any], ref: str) -> float | None:
        """
        将GPS坐标从度分秒格式转换为十进制度数

        Args:
            values: [度, 分, 秒] 列表，每个元素可能是分数
            ref: 方向参考 ('N', 'S', 'E', 'W')

        Returns:
            十进制度数，转换失败返回 None
        """
        try:
            # 提取度、分、秒
            degrees = float(values[0].num) / float(values[0].den)
            minutes = float(values[1].num) / float(values[1].den)
            seconds = float(values[2].num) / float(values[2].den)

            # 转换为十进制
            decimal = degrees + minutes / 60 + seconds / 3600

            # 根据方向调整符号
            if ref in ["S", "W"]:
                decimal = -decimal

            return decimal

        except Exception as e:
            logger.warning(f"GPS坐标转换失败: {e}")
            return None

    def _read_gps_datetime(self, tags: dict[str, Any]) -> datetime | None:
        """
        从EXIF标签中读取GPS时间

        Args:
            tags: EXIF标签字典

        Returns:
            GPS时间的datetime对象（UTC），无法读取时返回 None
        """
        try:
            if "GPS GPSDate" not in tags or "GPS GPSTimeStamp" not in tags:
                return None

            # 读取日期
            date_str = str(tags["GPS GPSDate"])
            # 格式: "2024:01:15"
            date_parts = date_str.split(":")
            if len(date_parts) != 3:
                return None

            year, month, day = (
                int(date_parts[0]),
                int(date_parts[1]),
                int(date_parts[2]),
            )

            # 读取时间
            time_values = tags["GPS GPSTimeStamp"].values
            hour = int(float(time_values[0].num) / float(time_values[0].den))
            minute = int(float(time_values[1].num) / float(time_values[1].den))
            second = int(float(time_values[2].num) / float(time_values[2].den))

            # 构建datetime（GPS时间是UTC）
            gps_time = datetime(year, month, day, hour, minute, second, tzinfo=UTC)

            return gps_time

        except Exception as e:
            logger.warning(f"读取GPS时间失败: {e}")
            return None

    def _parse_exif_datetime(self, time_str: str) -> datetime | None:
        """
        解析EXIF时间字符串

        EXIF时间格式通常为: "2024:01:15 10:30:01"

        Args:
            time_str: EXIF时间字符串

        Returns:
            datetime对象，解析失败返回None
        """
        # EXIF标准格式
        formats = [
            "%Y:%m:%d %H:%M:%S",  # 标准格式: 2024:01:15 10:30:01
            "%Y-%m-%d %H:%M:%S",  # 备选格式: 2024-01-15 10:30:01
            "%Y:%m:%d %H:%M",  # 无秒格式
        ]

        for fmt in formats:
            try:
                return datetime.strptime(time_str.strip(), fmt)
            except ValueError:
                continue

        logger.warning(f"无法解析EXIF时间: {time_str}")
        return None

    def calculate_sha256(self, file_path: Path, chunk_size: int = 1024 * 1024) -> str:
        """
        计算文件的 SHA-256 哈希值

        Args:
            file_path: 文件路径
            chunk_size: 读取块大小（默认 1 MiB）

        Returns:
            64 位小写 hex 哈希字符串
        """
        digest = hashlib.sha256()

        with open(file_path, "rb") as handle:
            while chunk := handle.read(chunk_size):
                digest.update(chunk)

        return digest.hexdigest()

    def calculate_hashes(self, photos: list[PhotoFile]) -> list[PhotoFile]:
        """
        批量计算照片的 SHA-256 哈希

        Args:
            photos: 照片文件列表

        Returns:
            包含哈希值的照片文件列表
        """
        total = len(photos)

        for i, photo in enumerate(photos, 1):
            try:
                photo.content_hash = self.calculate_sha256(photo.path)
                if i % 100 == 0 or i == total:
                    logger.info(f"计算哈希进度: {i}/{total}")
            except Exception as e:
                logger.error(f"计算哈希失败 {photo.path}: {e}")

        return photos
