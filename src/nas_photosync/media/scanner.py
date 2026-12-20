"""
媒体扫描模块

负责扫描 SD 卡中的照片与 DCIM 内视频、计算文件哈希，并按扩展名读取
EXIF/容器时间；侧车文件只统计不复制。
"""

import hashlib
import logging
import os
import stat as stat_module
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from nas_photosync.core.filenames import InvalidFilenameError, sanitize_filename
from nas_photosync.core.fsutil import open_regular_file
from nas_photosync.core.photo import PhotoFile, photo_stat_mismatch
from nas_photosync.media import exif, metadata
from nas_photosync.media.formats import (
    AUXILIARY_EXTENSIONS,
    HEIF_EXTENSIONS,
    MEDIA_EXTENSIONS,
    MEDIA_KIND_PHOTO,
    MEDIA_KIND_VIDEO,
    SIDECAR_EXTENSIONS,
    VIDEO_EXTENSIONS,
    extension_of,
    media_kind,
)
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


def _safe_media_name(name: str) -> str | None:
    """
    规范化扫描到的单个文件名

    含控制字符、路径分隔符或无法构成合法 basename 的名称直接跳过并记录
    告警，避免进入暂存路径或远端相对路径；可打印的跨平台非法字符按统一
    规则替换。

    Args:
        name: 扫描得到的目录项名称

    Returns:
        规范化后的安全文件名；不安全时返回 ``None``
    """
    try:
        return sanitize_filename(name)
    except InvalidFilenameError as exc:
        logger.warning("Skipping unsafe file name %r: %s", name, exc)
        return None


@dataclass
class CardScan:
    """整张卡的范围扫描结果

    Attributes:
        photos: 同步范围内的媒体文件（已按 DCIM/扫描深度规则过滤）
        out_of_scope: 同步范围之外但属于受支持媒体的文件
        sidecars: 侧车文件扩展名计数
        unknown_extensions: 未知/不支持扩展名计数（不含已知辅助文件）
        empty_media: 0 字节的受支持媒体文件
    """

    photos: list[PhotoFile]
    out_of_scope: list[PhotoFile]
    sidecars: Counter[str]
    unknown_extensions: Counter[str]
    empty_media: list[PhotoFile]
    skipped_videos: int = 0


class PhotoScanner:
    """照片扫描器"""

    def __init__(
        self,
        *,
        max_depth: int = DEFAULT_MAX_DEPTH,
        include_videos: bool = True,
        timezone: str = "Asia/Shanghai",
    ) -> None:
        """
        初始化扫描器

        Args:
            max_depth: 从扫描根目录起最大递归层数
            include_videos: 是否扫描视频；``False`` 时视频既不扫描也不计数
            timezone: 视频容器 UTC 时间转换使用的配置时区
        """
        self.max_depth = max(0, int(max_depth))
        self.include_videos = include_videos
        self._timezone = ZoneInfo(timezone)
        # 单次扫描中遇到的非媒体扩展名计数；扫描结束时汇总告警。
        self._unknown_extensions: Counter[str] = Counter()
        # 侧车文件与因配置关闭而跳过的视频分开统计，避免静默丢弃。
        self._sidecar_extensions: Counter[str] = Counter()
        self._skipped_videos = 0

    def scan_directory(self, directory: Path) -> list[PhotoFile]:
        """
        扫描目录中的照片与视频文件（仅获取文件列表，不读取内容）

        如果传入的目录下存在 ``DCIM``，生产语义会从 ``DCIM`` 开始扫描；
        否则按传入目录本身扫描。视频是否纳入由 ``include_videos`` 控制。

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
        self._sidecar_extensions.clear()
        self._skipped_videos = 0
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
        if self._sidecar_extensions:
            summary = ", ".join(
                f"{extension} x{count}"
                for extension, count in self._sidecar_extensions.most_common(8)
            )
            logger.warning(
                "Ignored %s sidecar file(s) under the scan root "
                "(not copied by default): %s",
                sum(self._sidecar_extensions.values()),
                summary,
            )
        if self._skipped_videos:
            logger.warning(
                "Ignored %s video file(s) because media.include_videos is false",
                self._skipped_videos,
            )
        logger.info("Scan complete; found %s media file(s)", len(photos))
        return photos

    @staticmethod
    def _path_key(path: Path) -> str:
        """
        生成用于比较文件路径的稳定键

        Args:
            path: 文件路径

        Returns:
            绝对路径的规范化字符串；不解析符号链接
        """
        return os.path.normcase(os.path.abspath(path))

    def scan_card(self, mount_point: Path) -> CardScan:
        """
        扫描整张卡，区分同步范围、超范围媒体、侧车和空文件

        同步范围复用 :meth:`scan_directory`，保证与 ``sync`` 的扩展名、
        深度、系统目录跳过和大小写规则一致；随后遍历整张卡，把不在同步
        范围中的受支持媒体单独收集。整个过程只读取目录和 ``stat``，不读取
        文件内容。

        Args:
            mount_point: 卡片挂载点

        Returns:
            :class:`CardScan` 扫描结果
        """
        photos = self.scan_directory(mount_point)
        scope_keys = {self._path_key(photo.path) for photo in photos}

        out_of_scope: list[PhotoFile] = []
        sidecars: Counter[str] = Counter()
        unknown_extensions: Counter[str] = Counter()
        empty_media: list[PhotoFile] = []
        skipped_videos = 0

        for root, dirs, files in os.walk(mount_point, followlinks=False):
            # 跳过系统/回收站目录和符号链接目录，保持与同步扫描一致
            dirs[:] = sorted(
                name
                for name in dirs
                if name.casefold() not in SKIP_DIR_NAMES
                and not (Path(root) / name).is_symlink()
            )
            for name in sorted(files):
                path = Path(root) / name
                try:
                    if path.is_symlink() or not path.is_file():
                        continue
                    stat = path.lstat()
                    if stat_module.S_ISLNK(stat.st_mode) or not stat_module.S_ISREG(
                        stat.st_mode
                    ):
                        continue
                except OSError:
                    continue

                safe_name = _safe_media_name(name)
                if safe_name is None:
                    continue
                ext = extension_of(safe_name)
                if ext in MEDIA_EXTENSIONS:
                    kind = media_kind(ext) or MEDIA_KIND_PHOTO
                    if kind == MEDIA_KIND_VIDEO and not self.include_videos:
                        if stat.st_size > 0:
                            skipped_videos += 1
                        continue
                    photo = PhotoFile(
                        path=path,
                        filename=safe_name,
                        size=stat.st_size,
                        modification_time=stat.st_mtime,
                        modification_time_ns=stat.st_mtime_ns,
                        kind=kind,
                        inode=stat.st_ino,
                        device=stat.st_dev,
                    )
                    if stat.st_size <= 0:
                        empty_media.append(photo)
                        continue
                    if self._path_key(path) in scope_keys:
                        continue
                    out_of_scope.append(photo)
                    continue

                if ext in SIDECAR_EXTENSIONS:
                    if stat.st_size > 0:
                        sidecars[ext] += 1
                    continue

                if ext not in AUXILIARY_EXTENSIONS and stat.st_size > 0:
                    unknown_extensions[ext] += 1

        out_of_scope.sort(key=lambda item: str(item.path))
        empty_media.sort(key=lambda item: str(item.path))
        logger.info(
            "Card scan complete: sync=%s, out_of_scope=%s, sidecars=%s, empty=%s",
            len(photos),
            len(out_of_scope),
            sum(sidecars.values()),
            len(empty_media),
        )
        return CardScan(
            photos=photos,
            out_of_scope=out_of_scope,
            sidecars=sidecars,
            unknown_extensions=unknown_extensions,
            empty_media=empty_media,
            skipped_videos=skipped_videos,
        )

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

                    safe_name = _safe_media_name(entry.name)
                    if safe_name is None:
                        continue
                    ext = os.path.splitext(safe_name)[1].lower()
                    path = Path(entry.path)
                    try:
                        stat = entry.stat(follow_symlinks=False)
                    except OSError as exc:
                        logger.error("Cannot read file %s: %s", path, exc)
                        continue
                    if stat.st_ino == 0 and stat.st_dev == 0:
                        # Windows 的 DirEntry.stat 可能返回 inode/device 为 0，
                        # 与后续 lstat/fstat 快照比较不一致；改用 lstat 获取
                        # 真实文件索引与卷序列号。
                        try:
                            stat = path.lstat()
                        except OSError as exc:
                            logger.error("Cannot read file %s: %s", path, exc)
                            continue
                        if not stat_module.S_ISREG(stat.st_mode):
                            continue

                    if ext not in MEDIA_EXTENSIONS:
                        if ext in SIDECAR_EXTENSIONS:
                            if stat.st_size > 0:
                                self._sidecar_extensions[ext] += 1
                        elif ext not in AUXILIARY_EXTENSIONS and stat.st_size > 0:
                            self._unknown_extensions[ext] += 1
                        continue

                    kind = media_kind(ext) or MEDIA_KIND_PHOTO
                    if kind == MEDIA_KIND_VIDEO and not self.include_videos:
                        if stat.st_size > 0:
                            self._skipped_videos += 1
                        continue

                    if stat.st_size <= 0:
                        continue
                    photos.append(
                        PhotoFile(
                            path=path,
                            filename=safe_name,
                            size=stat.st_size,
                            modification_time=stat.st_mtime,
                            modification_time_ns=stat.st_mtime_ns,
                            kind=kind,
                            inode=stat.st_ino,
                            device=stat.st_dev,
                        )
                    )
                    logger.debug("Found media file: %s", path)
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
                ext = extension_of(photo.filename)
                if photo.kind == MEDIA_KIND_VIDEO or ext in VIDEO_EXTENSIONS:
                    capture = self._local_capture(
                        metadata.read_capture_datetime(photo.path)
                    )
                    photo.exif_datetime = capture
                    photo.time_source = metadata.time_source_for(photo.path, capture)
                elif ext in HEIF_EXTENSIONS:
                    info = metadata.read_media_info(photo.path)
                    capture = info.datetime_original if info is not None else None
                    photo.exif_datetime = capture
                    photo.time_source = metadata.time_source_for(photo.path, capture)
                else:
                    # JPG/RAW 继续读取拍摄时间与 GPS
                    exif_datetime, gps_latitude, gps_longitude, gps_datetime = (
                        self._read_exif_info(photo.path)
                    )
                    photo.exif_datetime = exif_datetime
                    photo.gps_latitude = gps_latitude
                    photo.gps_longitude = gps_longitude
                    photo.gps_datetime = gps_datetime
                    photo.time_source = "exif" if exif_datetime else "mtime"

                if photo.exif_datetime:
                    logger.debug(
                        "Media %s/%s: capture time: %s",
                        i,
                        total,
                        photo.exif_datetime,
                    )
                if photo.gps_latitude is not None and photo.gps_longitude is not None:
                    # 不记录坐标，避免日志泄露精确位置
                    logger.debug("Media %s/%s: GPS info read", i, total)

                if i % 100 == 0 or i == total:
                    logger.info("EXIF progress: %s/%s", i, total)
            except Exception as e:
                logger.error(
                    "Failed to read EXIF %s (%s)", photo.path, type(e).__name__
                )

        return photos

    def _local_capture(self, value: datetime | None) -> datetime | None:
        """
        把带时区的容器时间转换为配置时区的本地 naive 时间

        照片 EXIF 时间本身是 naive 本地时间；视频 ``mvhd`` 是 UTC。统一成
        naive 本地时间后，上传器、月度目录和快速跳过 L1 才能使用同一语义。

        Args:
            value: 带时区或不带时区的拍摄/创建时间

        Returns:
            配置时区的 naive 时间；输入为 ``None`` 或本就 naive 时原样返回
        """
        if value is None or value.tzinfo is None:
            return value
        return value.astimezone(self._timezone).replace(tzinfo=None)

    def read_exif_datetime(self, file_path: Path) -> datetime | None:
        """
        只读取 EXIF 拍摄时间

        用于快速跳过 L1：只解析 JPEG 头部 EXIF，不读取 GPS，不提取缩略图，
        避免完整读取大文件。读取失败时返回 ``None``，调用方应回退全量哈希。

        Args:
            file_path: 照片路径

        Returns:
            拍摄/创建时间；无法读取时返回 ``None``
        """
        ext = extension_of(file_path.name)
        if ext in HEIF_EXTENSIONS or ext in VIDEO_EXTENSIONS:
            return self._local_capture(metadata.read_capture_datetime(file_path))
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

        以 ``O_NOFOLLOW`` 打开并校验为普通文件，避免跟随符号链接读取其他
        文件。

        Args:
            file_path: 文件路径
            chunk_size: 读取块大小（默认 1 MiB）

        Returns:
            64 位小写 hex 哈希字符串
        """
        digest = hashlib.sha256()
        fd = open_regular_file(
            file_path,
            os.O_RDONLY,
            enforce_mode=None,
            purpose="source photo",
        )
        try:
            with os.fdopen(fd, "rb") as handle:
                fd = -1
                while chunk := handle.read(chunk_size):
                    digest.update(chunk)
        finally:
            if fd >= 0:
                os.close(fd)
        return digest.hexdigest()

    def _calculate_photo_sha256(
        self,
        photo: PhotoFile,
        chunk_size: int = 1024 * 1024,
    ) -> str:
        """
        以不跟随符号链接的方式打开源照片并校验 fstat 快照后计算哈希

        Args:
            photo: 扫描阶段生成的照片对象（含大小/mtime/inode 快照）
            chunk_size: 读取块大小

        Returns:
            64 位小写 hex 哈希字符串

        Raises:
            OSError: 打开失败、非普通文件、文件与扫描快照不一致或读取中变化
        """
        fd = open_regular_file(
            photo.path,
            os.O_RDONLY,
            enforce_mode=None,
            purpose="source photo",
        )
        try:
            before = os.fstat(fd)
            reason = photo_stat_mismatch(photo, before)
            if reason is not None:
                raise OSError(
                    f"Source file changed before hashing {photo.path}: {reason}"
                )
            digest = hashlib.sha256()
            with os.fdopen(fd, "rb") as handle:
                fd = -1
                while chunk := handle.read(chunk_size):
                    digest.update(chunk)
                after = os.fstat(handle.fileno())
            if (
                after.st_size != before.st_size
                or after.st_mtime_ns != before.st_mtime_ns
                or after.st_ino != before.st_ino
                or after.st_dev != before.st_dev
            ):
                raise OSError(f"Source file changed during hashing: {photo.path}")
            return digest.hexdigest()
        finally:
            if fd >= 0:
                os.close(fd)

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
                photo.content_hash = self._calculate_photo_sha256(photo)
                if i % 100 == 0 or i == total:
                    logger.info("Hash progress: %s/%s", i, total)
            except Exception as e:
                logger.error("Failed to hash %s: %s", photo.path, e)

        return photos
