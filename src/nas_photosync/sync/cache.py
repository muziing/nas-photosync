"""
本地缓存模块

负责将 SD 卡照片批量复制到本地 SSD，提高上传性能
支持 SSD 检测和分批处理
"""

import hashlib
import logging
import os
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from nas_photosync.core.photo import PhotoFile
from nas_photosync.platforms import disk, fs

logger = logging.getLogger(__name__)


def _hash_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """
    计算文件的 SHA-256

    单独提取为模块级函数，便于测试替换成“返回错误摘要”的实现，
    验证复制后的二次校验分支。

    Args:
        path: 需要计算哈希的文件路径
        chunk_size: 每次读取的字节数

    Returns:
        十六进制 SHA-256 摘要
    """
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _staged_name(index: int, filename: str) -> str:
    """
    生成会话内唯一的暂存文件名

    相机卡允许不同 DCIM 子目录出现同名文件（例如 ``100CANON`` 与
    ``101CANON`` 下都有 ``IMG_0001.JPG``，或拍摄 9999 张后目录滚动）。
    会话目录是扁平结构，直接用 basename 会让后一个文件覆盖前一个，造成
    ``CachedPhoto.content_hash`` 与实际暂存内容不一致，最终可能把错误哈希
    写进账本。

    这里加固定宽度序号前缀：前缀宽度固定时，``序号 + "-" + basename``
    的拼接是单射，不会与原始文件名或其它序号冲突。

    Args:
        index: 会话内递增的文件序号（从 1 开始）
        filename: 原始文件名（basename）

    Returns:
        会话内唯一的暂存文件名
    """
    return f"{index:05d}-{filename}"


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


class SourceChangedError(OSError):
    """源文件在扫描后或复制过程中发生变化"""


class CacheResult(list[CachedPhoto]):
    """
    本地缓存复制结果

    继承 ``list[CachedPhoto]`` 以保持旧调用方兼容，同时携带失败统计，
    让上传阶段能把源文件变化计入最终 ``SyncResult.failed``。

    Attributes:
        source_changed: 源文件大小/mtime 在复制前后变化的数量
        failed: 其他复制失败的数量
    """

    def __init__(
        self,
        photos: list[CachedPhoto] | None = None,
        *,
        source_changed: int = 0,
        failed: int = 0,
    ) -> None:
        """
        初始化缓存结果

        Args:
            photos: 成功复制的照片
            source_changed: 源文件变化数量
            failed: 其他失败数量
        """
        super().__init__(photos or [])
        self.source_changed = source_changed
        self.failed = failed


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
        # 会话内暂存文件序号；用于给同名文件生成唯一落盘名，见 _staged_name
        self._staged_seq = 0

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
                "Disk free space (%.1fGB) is below the configured cache limit "
                "(%.1fGB); using %.1fGB",
                available_gb,
                self.max_cache_size_gb,
                available_gb,
            )
            self._effective_cache_size_gb = available_gb * 0.95  # 保留 5% 余量
        else:
            self._effective_cache_size_gb = self.max_cache_size_gb

        # SSD 警告
        if self.check_ssd and not is_ssd:
            logger.warning(
                "Cache directory %s is on an HDD rather than an SSD; "
                "this may hurt performance. Configure cache_dir to an SSD path.",
                self.cache_dir,
            )

        return self._storage_info

    def _detect_ssd(self) -> bool:
        """检测缓存目录是否位于 SSD"""
        return disk.is_ssd(self.cache_dir)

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
        self._staged_seq = 0
        logger.info("Created cache session: %s", self._session_dir)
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
                "Photos total %.1fGB <= cache limit %.1fGB; single batch",
                total_size_gb,
                effective_size_gb,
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

        # 输入非空时 current_batch 必然包含至少一张照片
        batches.append(current_batch)

        logger.info(
            "Photos total %.1fGB > cache limit %.1fGB; splitting into %s batches",
            total_size_gb,
            effective_size_gb,
            len(batches),
        )

        return batches

    def cache_photos(self, photos: list[PhotoFile]) -> CacheResult:
        """
        批量复制照片到本地缓存，同时计算 SHA-256 哈希

        在复制文件的过程中同时计算 SHA-256，避免在 SSD 上再次读取文件。
        这样可以最小化 SSD 的读取次数，延长 SSD 寿命。复制前后都会检查
        源文件大小和 mtime，发现源卡在同步期间变化时跳过该文件。

        暂存文件名带会话内序号前缀，不同 DCIM 子目录的同名文件不会互相
        覆盖；``CachedPhoto.filename`` 仍保留原始文件名，供重命名和账本使用。

        Args:
            photos: 照片文件列表

        Returns:
            :class:`CacheResult`：成功缓存的照片以及失败统计
        """
        if self._session_dir is None:
            raise RuntimeError("No cache session created; call create_session() first")

        result = CacheResult()
        total = len(photos)

        logger.info("Caching %s photos locally (computing SHA-256)...", total)

        for i, photo in enumerate(photos, 1):
            try:
                # 生成会话内唯一的暂存路径，避免同名文件互相覆盖
                self._staged_seq += 1
                cached_path = self._session_dir / _staged_name(
                    self._staged_seq, photo.filename
                )

                # 复制文件并同时计算 SHA-256
                content_hash = self._copy_and_hash(
                    photo.path,
                    cached_path,
                    expected_size=photo.size,
                    expected_mtime_ns=photo.modification_time_ns,
                )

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
                result.append(cached_photo)

                # 显示进度
                if i % 100 == 0 or i == total:
                    logger.info("Cache progress: %s/%s", i, total)

            except SourceChangedError as exc:
                result.source_changed += 1
                logger.warning(
                    "Source file changed while caching; skipping %s: %s",
                    photo.path,
                    exc,
                )
            except Exception as e:
                result.failed += 1
                logger.error("Failed to cache photo %s: %s", photo.path, e)

        logger.info(
            "Cache complete: %s/%s succeeded, source-changed=%s, failed=%s",
            len(result),
            total,
            result.source_changed,
            result.failed,
        )
        return result

    def _copy_and_hash(
        self,
        src_path: Path,
        dst_path: Path,
        chunk_size: int = 1024 * 1024,
        *,
        expected_size: int | None = None,
        expected_mtime_ns: int | None = None,
    ) -> str:
        """
        复制文件并计算 SHA-256 哈希

        写入顺序必须是“临时文件 → 落盘 → 二次校验 → 原子替换 → 同步目录”：

        1. 先写入 ``<name>.part``，避免崩溃后留下半成品最终文件；
        2. 对临时文件执行 ``fsync``，确保数据离开页缓存；
        3. 重新读取临时文件计算 SHA-256，与复制时计算的源哈希比较，
           发现本地磁盘写入错误；
        4. 校验通过后才用原子替换改名为最终文件；
        5. 同步目录项，确保改名在崩溃恢复后可见。

        任一步失败都会删除临时文件并抛出异常，由上层按单张照片失败处理。

        Args:
            src_path: 源文件路径
            dst_path: 目标文件路径
            chunk_size: 读取块大小
            expected_size: 扫描时的源文件大小；``None`` 表示不检查
            expected_mtime_ns: 扫描时的源文件 mtime（纳秒）；``None`` 表示
                不检查

        Returns:
            源文件内容的 SHA-256 哈希字符串

        Raises:
            SourceChangedError: 源文件在复制前或复制中大小/mtime 变化
            OSError: 复制、落盘或二次校验失败
        """
        part_path = dst_path.with_name(f"{dst_path.name}.part")
        digest = hashlib.sha256()

        try:
            before = src_path.stat()
            if expected_size is not None and before.st_size != expected_size:
                raise SourceChangedError(
                    f"Source file size changed before copy: {src_path} "
                    f"({expected_size} -> {before.st_size})"
                )
            if (
                expected_mtime_ns is not None
                and before.st_mtime_ns != expected_mtime_ns
            ):
                raise SourceChangedError(
                    f"Source file mtime changed before copy: {src_path}"
                )

            with open(src_path, "rb") as src, open(part_path, "wb") as dst:
                while chunk := src.read(chunk_size):
                    dst.write(chunk)
                    digest.update(chunk)
                dst.flush()
                os.fsync(dst.fileno())

            try:
                after = src_path.stat()
            except OSError as exc:
                raise SourceChangedError(
                    f"Source file disappeared during copy: {src_path}"
                ) from exc
            if (
                after.st_size != before.st_size
                or after.st_mtime_ns != before.st_mtime_ns
            ):
                raise SourceChangedError(f"Source file changed during copy: {src_path}")

            content_hash = digest.hexdigest()
            copied_hash = _hash_file(part_path, chunk_size)
            if copied_hash != content_hash:
                raise OSError(
                    f"SHA-256 mismatch after caching {src_path}: "
                    f"source={content_hash} cached={copied_hash}"
                )

            fs.atomic_replace(part_path, dst_path)
            return content_hash
        except Exception:
            # 失败时不留半成品；最终文件尚未生成，不会污染缓存目录。
            part_path.unlink(missing_ok=True)
            raise

    def cleanup(self) -> bool:
        """
        清理缓存目录

        Returns:
            是否成功
        """
        if self._session_dir is None:
            logger.warning("No active cache session")
            return True

        try:
            shutil.rmtree(self._session_dir)
            logger.info("Cache cleaned: %s", self._session_dir)
            self._session_dir = None
            return True
        except Exception as e:
            logger.error("Failed to clean cache: %s", e)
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
