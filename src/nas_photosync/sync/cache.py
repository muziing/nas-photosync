"""
本地缓存模块

负责将 SD 卡照片批量复制到本地 SSD，提高上传性能
支持 SSD 检测和分批处理
"""

import hashlib
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from nas_photosync.core.filenames import MAX_FILENAME_BYTES, sanitize_filename
from nas_photosync.core.fsutil import (
    ensure_private_dir,
    open_regular_file,
    remove_regular_file,
)
from nas_photosync.core.photo import PhotoFile, photo_stat_mismatch
from nas_photosync.platforms import disk, fs

logger = logging.getLogger(__name__)

# 复制与哈希共用的读取块大小
COPY_CHUNK_SIZE = 1024 * 1024

# 暂存阶段临时文件后缀；计算暂存名时预留其字节数，保证 ``.part`` 文件
# 同样不超过单个文件名 255 字节限制。
_PART_SUFFIX = ".part"

# 暂存会话目录命名：<YYYYMMDD_HHMMSS>[-<uuid8>][-batch<NNN>]。
# 只清理符合该模式的目录，避免 cache_dir 误配时删除无关目录。
SESSION_DIR_PATTERN = re.compile(r"^\d{8}_\d{6}(-[0-9a-f]{8})?(-batch\d{3})?$")


def _hash_file(path: Path, chunk_size: int = COPY_CHUNK_SIZE) -> str:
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
    fd = open_regular_file(
        path,
        os.O_RDONLY,
        enforce_mode=None,
        purpose="cached file",
    )
    try:
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            for chunk in iter(lambda: handle.read(chunk_size), b""):
                digest.update(chunk)
    finally:
        if fd >= 0:
            os.close(fd)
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
    的拼接是单射，不会与原始文件名或其它序号冲突。basename 会经过统一
    文件名规范化，拒绝控制字符/路径分隔符并按字节长度截断，确保暂存路径
    跨平台可落盘且不携带终端控制或注入字符。

    Args:
        index: 会话内递增的文件序号（从 1 开始）
        filename: 原始文件名（basename）

    Returns:
        会话内唯一且安全的暂存文件名

    Raises:
        InvalidFilenameError: 文件名包含控制字符或路径分隔符
        ValueError: 序号前缀占满长度上限
    """
    prefix = f"{index:05d}-"
    reserved_bytes = len(prefix.encode("utf-8")) + len(_PART_SUFFIX)
    safe_name = sanitize_filename(
        filename,
        max_bytes=MAX_FILENAME_BYTES - reserved_bytes,
    )
    return f"{prefix}{safe_name}"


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
    kind: str = "photo"
    time_source: str | None = None


@dataclass
class StagedPhoto:
    """已复制到暂存目录但尚未落盘校验的照片

    暂存阶段只写 ``.part`` 文件并计算 SHA-256；调用方先用哈希判断照片是否
    需要上传，需要的再调用 :meth:`LocalCache.commit_staged` 落盘改名。
    """

    photo: PhotoFile
    part_path: Path
    staged_path: Path
    content_hash: str


class SourceChangedError(OSError):
    """源文件在扫描后或复制过程中发生变化"""


class CacheSpaceError(OSError):
    """本地缓存可用空间不足以安全开始复制"""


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
        min_free_gb: float = 5.0,
        check_ssd: bool = True,
    ) -> None:
        """
        初始化缓存管理器

        Args:
            cache_dir: 缓存目录路径
            max_cache_size_gb: 最大缓存大小（GB）
            min_free_gb: 复制期间必须保留的最小可用空间（GB），避免写满磁盘
            check_ssd: 是否检查 SSD
        """
        self.cache_dir = Path(cache_dir).expanduser()
        self.max_cache_size_gb = max_cache_size_gb
        self.min_free_gb = max(0.0, min_free_gb)
        self.check_ssd = check_ssd
        self._session_dir: Path | None = None
        self._storage_info: StorageInfo | None = None
        self._effective_cache_size_gb: float = max_cache_size_gb
        # 会话内暂存文件序号；用于给同名文件生成唯一落盘名，见 _staged_name
        self._staged_seq = 0

    def check_storage(self) -> StorageInfo:
        """
        检查缓存目录的存储设备信息并计算有效缓存上限

        有效上限取 ``max_cache_size_gb`` 与“可用空间 - cache_min_free_gb”
        的较小值：前者限制单次同步的峰值占用，后者保证复制完成后磁盘仍有
        足够余量。两者相减不大于 0 时抛出 :class:`CacheSpaceError`，由调用方
        在复制前失败，避免写满磁盘。

        Returns:
            StorageInfo 对象

        Raises:
            CacheSpaceError: 可用空间减去保留空间后没有余量
        """
        # 确保缓存目录存在且仅当前用户可访问
        ensure_private_dir(self.cache_dir, mode=0o700, purpose="cache")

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

        # 计算实际可用缓存大小：配置上限与“可用空间 - 保留空间”取较小值
        available_gb = self._storage_info.available_gb
        usable_gb = available_gb - self.min_free_gb
        if usable_gb <= 0:
            raise CacheSpaceError(
                "Not enough free space for the local cache: "
                f"{available_gb:.1f} GB available, "
                f"{self.min_free_gb:.1f} GB reserved by "
                "performance.cache_min_free_gb"
            )

        self._effective_cache_size_gb = min(self.max_cache_size_gb, usable_gb)
        if self._effective_cache_size_gb < self.max_cache_size_gb:
            logger.warning(
                "Disk free space (%.1fGB) minus reserved %.1fGB limits the cache "
                "to %.1fGB (configured %.1fGB)",
                available_gb,
                self.min_free_gb,
                self._effective_cache_size_gb,
                self.max_cache_size_gb,
            )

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
        ensure_private_dir(self.cache_dir, mode=0o700, purpose="cache")
        ensure_private_dir(self._session_dir, mode=0o700, purpose="cache session")
        self._staged_seq = 0
        logger.info("Created cache session: %s", self._session_dir)
        return self._session_dir

    def prune_expired_sessions(self, retention_days: int) -> int:
        """
        清理超过保留天数的旧会话目录

        缓存目录下的每个子目录是一次运行的暂存会话。成功批次会被主动清理，
        失败或未校验的会话会保留下来便于排查和重试；超过 ``retention_days``
        后由下一次同步启动时删除，避免长期占用磁盘。当前会话永不删除。

        Args:
            retention_days: 保留天数；``0`` 或负数表示关闭自动清理

        Returns:
            删除的会话目录数量
        """
        if retention_days <= 0:
            return 0
        if not self.cache_dir.is_dir():
            return 0

        cutoff = time.time() - retention_days * 86400
        removed = 0
        for entry in self.cache_dir.iterdir():
            # 只处理符合会话命名模式的真实子目录，避免误删用户目录或符号链接
            if entry.is_symlink() or not entry.is_dir():
                continue
            if not SESSION_DIR_PATTERN.match(entry.name):
                continue
            if (
                self._session_dir is not None
                and entry.resolve() == self._session_dir.resolve()
            ):
                continue

            try:
                if entry.stat().st_mtime >= cutoff:
                    continue
                shutil.rmtree(entry)
            except OSError as exc:
                logger.warning(
                    "Failed to remove expired cache session %s: %s", entry, exc
                )
                continue
            removed += 1

        if removed:
            logger.info(
                "Removed %s expired cache session(s) older than %s day(s)",
                removed,
                retention_days,
            )
        return removed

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

    def stage_photo(self, photo: PhotoFile) -> StagedPhoto:
        """
        把照片复制到暂存目录并同时计算 SHA-256

        只写 ``.part`` 临时文件并关闭句柄，不做 ``fsync``、不改名：调用方先
        用返回的哈希判断这张照片是否真的需要上传，需要的再调用
        :meth:`commit_staged` 落盘。这样已处理照片的数据可能停留在页缓存中
        就被删除，不会产生无意义的 SSD 写入。

        复制前后都检查源文件大小和 mtime，发现源卡在同步期间变化时抛出
        :class:`SourceChangedError`。成功后会把哈希写回 ``photo.content_hash``，
        供清单记录复用。

        Args:
            photo: 待复制的照片

        Returns:
            :class:`StagedPhoto`：临时文件、最终路径和源内容哈希

        Raises:
            SourceChangedError: 源文件在复制前或复制中大小/mtime 变化
            OSError: 读取源文件或写入暂存目录失败
            InvalidFilenameError: 文件名包含控制字符或路径分隔符
        """
        if self._session_dir is None:
            raise RuntimeError("No cache session created; call create_session() first")

        # 会话内唯一的暂存路径，避免不同 DCIM 子目录的同名文件互相覆盖；
        # _staged_name 同时完成文件名安全校验与跨平台规范化。
        self._staged_seq += 1
        staged_path = self._session_dir / _staged_name(self._staged_seq, photo.filename)
        part_path = staged_path.with_name(f"{staged_path.name}{_PART_SUFFIX}")
        digest = hashlib.sha256()
        src_fd = -1
        dst_fd = -1

        try:
            try:
                src_fd = open_regular_file(
                    photo.path,
                    os.O_RDONLY,
                    enforce_mode=None,
                    purpose="source photo",
                )
            except FileNotFoundError:
                raise
            except OSError as exc:
                raise SourceChangedError(
                    f"Source file cannot be opened safely: {photo.path}: {exc}"
                ) from exc

            before = os.fstat(src_fd)
            reason = photo_stat_mismatch(photo, before)
            if reason is not None:
                if reason.startswith("size changed"):
                    raise SourceChangedError(
                        f"Source file size changed before copy: {photo.path} "
                        f"({photo.size} -> {before.st_size})"
                    )
                if reason == "mtime changed":
                    raise SourceChangedError(
                        f"Source file mtime changed before copy: {photo.path}"
                    )
                raise SourceChangedError(
                    f"Source file changed before copy: {photo.path} ({reason})"
                )

            dst_fd = open_regular_file(
                part_path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                create_mode=0o600,
                enforce_mode=0o600,
                purpose="cache part file",
            )
            src_handle = os.fdopen(src_fd, "rb")
            src_fd = -1
            try:
                dst_handle = os.fdopen(dst_fd, "wb")
            except BaseException:
                src_handle.close()
                raise
            dst_fd = -1
            with src_handle, dst_handle:
                while chunk := src_handle.read(COPY_CHUNK_SIZE):
                    dst_handle.write(chunk)
                    digest.update(chunk)
                dst_handle.flush()
                try:
                    after = os.fstat(src_handle.fileno())
                except OSError as exc:
                    raise SourceChangedError(
                        f"Source file disappeared during copy: {photo.path}"
                    ) from exc
            if (
                after.st_size != before.st_size
                or after.st_mtime_ns != before.st_mtime_ns
                or after.st_ino != before.st_ino
                or after.st_dev != before.st_dev
            ):
                raise SourceChangedError(
                    f"Source file changed during copy: {photo.path}"
                )
        except Exception:
            # 失败时不留半成品，且只删除确认是普通文件的临时文件
            if src_fd >= 0:
                os.close(src_fd)
            if dst_fd >= 0:
                os.close(dst_fd)
            remove_regular_file(part_path)
            raise

        photo.content_hash = digest.hexdigest()
        return StagedPhoto(
            photo=photo,
            part_path=part_path,
            staged_path=staged_path,
            content_hash=photo.content_hash,
        )

    def commit_staged(self, staged: StagedPhoto) -> CachedPhoto:
        """
        把暂存文件落盘并改为最终文件名

        顺序是“``fsync`` → 重新读取并计算 SHA-256 → 与复制时的哈希比较 →
        原子改名 → 同步目录项”。只有确认要上传的照片才走这一步，因此被过滤
        掉的已处理照片既不落盘也不做读回校验。

        Args:
            staged: :meth:`stage_photo` 返回的暂存结果

        Returns:
            缓存照片对象，哈希来自复制阶段

        Raises:
            OSError: 落盘、读回校验或改名失败；失败时删除 ``.part``
        """
        try:
            # 重新打开只为 fsync：stage_photo 已关闭写入句柄；O_NOFOLLOW
            # 与普通文件校验避免临时文件路径被替换为符号链接。
            fd = open_regular_file(
                staged.part_path,
                os.O_RDWR,
                enforce_mode=0o600,
                purpose="cache part file",
            )
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

            copied_hash = _hash_file(staged.part_path)
            if copied_hash != staged.content_hash:
                raise OSError(
                    f"SHA-256 mismatch after caching {staged.photo.path}: "
                    f"source={staged.content_hash} cached={copied_hash}"
                )

            fs.atomic_replace(staged.part_path, staged.staged_path)
        except Exception:
            remove_regular_file(staged.part_path)
            raise

        photo = staged.photo
        return CachedPhoto(
            original_path=photo.path,
            cached_path=staged.staged_path,
            # 对调用方传入的 filename 再做一次防御性规范化，避免未经过扫描器
            # 的 PhotoFile 把控制字符或 Windows 非法字符带入后续重命名。
            filename=sanitize_filename(photo.filename),
            size=photo.size,
            modification_time=photo.modification_time,
            content_hash=staged.content_hash,
            exif_datetime=photo.exif_datetime,
            gps_latitude=photo.gps_latitude,
            gps_longitude=photo.gps_longitude,
            gps_datetime=photo.gps_datetime,
            modification_time_ns=photo.modification_time_ns,
            kind=photo.kind,
            time_source=photo.time_source,
        )

    def discard_staged(self, staged: StagedPhoto) -> None:
        """
        丢弃不再需要的暂存文件

        已处理或重复内容的照片只需要哈希，不需要上传；直接删除 ``.part``
        可以让这些字节不真正写到 SSD。

        Args:
            staged: 要丢弃的暂存结果
        """
        remove_regular_file(staged.part_path)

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
            try:
                info = file_path.lstat()
            except OSError:
                continue
            if not file_path.is_symlink() and file_path.is_file():
                total_size += info.st_size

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
