"""
文件扫描模块

负责扫描SD卡中的照片文件，计算文件哈希，读取EXIF信息
"""

import hashlib
import logging
import os
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from nas_photosync.core.photo import PhotoFile
from nas_photosync.media import exif
from nas_photosync.media.formats import AUXILIARY_EXTENSIONS, MEDIA_EXTENSIONS
from nas_photosync.media.paths import find_casefold_child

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


class PhotoScanner:
    """照片扫描器"""

    def __init__(self, *, max_depth: int = DEFAULT_MAX_DEPTH) -> None:
        """
        初始化扫描器

        Args:
            max_depth: 从扫描根目录起最大递归层数
        """
        self.max_depth = max(0, int(max_depth))
        # 单次扫描中遇到的非媒体扩展名计数；扫描结束时汇总告警。
        self._unknown_extensions: Counter[str] = Counter()

    def scan_directory(self, directory: Path) -> list[PhotoFile]:
        """
        扫描目录中的 JPG/RAW 照片文件（仅获取文件列表，不读取内容）

        如果传入的目录下存在 ``DCIM``，生产语义会从 ``DCIM`` 开始扫描；
        否则按传入目录本身扫描。

        为了最小化 SD 卡读取次数，此方法只获取文件元数据，不读取文件内容
        或 EXIF 信息。EXIF 信息将在文件复制到 SSD 后读取。

        Args:
            directory: 挂载点或照片目录

        Returns:
            照片文件列表（不含 EXIF 信息）
        """
        scan_root = directory
        dcim = find_casefold_child(directory, "DCIM")
        if dcim is not None and dcim.is_dir() and not dcim.is_symlink():
            scan_root = dcim

        photos: list[PhotoFile] = []
        self._unknown_extensions.clear()
        self._scan_dir(scan_root, photos, depth=0)
        photos.sort(key=lambda item: str(item.path))
        if self._unknown_extensions:
            summary = ", ".join(
                f"{extension or '<none>'} x{count}"
                for extension, count in self._unknown_extensions.most_common(8)
            )
            logger.warning(
                "Ignored %s unsupported file(s) under the scan root: %s",
                sum(self._unknown_extensions.values()),
                summary,
            )
        logger.info("Scan complete; found %s photos", len(photos))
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
                    path = Path(entry.path)
                    try:
                        stat = entry.stat(follow_symlinks=False)
                    except OSError as exc:
                        logger.error("Cannot read file %s: %s", path, exc)
                        continue

                    if ext not in MEDIA_EXTENSIONS:
                        if ext not in AUXILIARY_EXTENSIONS and stat.st_size > 0:
                            self._unknown_extensions[ext] += 1
                        continue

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
                    logger.debug("Found photo: %s", path)
        except OSError as exc:
            logger.error("Cannot read directory %s: %s", directory, exc)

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
                    logger.debug(
                        "Photo %s/%s: EXIF taken time: %s", i, total, exif_datetime
                    )
                if gps_latitude is not None and gps_longitude is not None:
                    # 不记录坐标，避免日志泄露精确位置
                    logger.debug("Photo %s/%s: GPS info read", i, total)

                if i % 100 == 0 or i == total:
                    logger.info("EXIF progress: %s/%s", i, total)
            except Exception as e:
                logger.error("Failed to read EXIF %s: %s", photo.path, e)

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
        return exif.read_exif_datetime(file_path)

    def _read_exif_info(
        self, file_path: Path
    ) -> tuple[datetime | None, float | None, float | None, datetime | None]:
        """读取照片的拍摄时间与 GPS 信息"""
        return exif.read_photo_exif(file_path)

    def _read_exif_datetime_from_tags(self, tags: dict[str, Any]) -> datetime | None:
        """从 EXIF 标签中读取拍摄时间"""
        return exif.read_exif_datetime_from_tags(tags)

    def _read_gps_coordinates(
        self, tags: dict[str, Any]
    ) -> tuple[float | None, float | None]:
        """从 EXIF 标签中读取 GPS 坐标"""
        return exif.read_gps_coordinates(tags)

    def _convert_gps_coordinate(self, values: list[Any], ref: str) -> float | None:
        """将 GPS 度分秒转换为十进制度数"""
        return exif.convert_gps_coordinate(values, ref)

    def _read_gps_datetime(self, tags: dict[str, Any]) -> datetime | None:
        """从 EXIF 标签中读取 GPS 时间"""
        return exif.read_gps_datetime(tags)

    def _parse_exif_datetime(self, time_str: str) -> datetime | None:
        """解析 EXIF 时间字符串"""
        return exif.parse_exif_datetime(time_str)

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
                    logger.info("Hash progress: %s/%s", i, total)
            except Exception as e:
                logger.error("Failed to hash %s: %s", photo.path, e)

        return photos
