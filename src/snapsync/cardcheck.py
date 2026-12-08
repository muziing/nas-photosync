"""
相机卡内容识别模块

本模块不再依赖读卡器型号或 USB VID/PID，而是根据卡内内容判断是否为
相机 SD 卡：

1. 挂载点根目录存在 ``DCIM``；
2. ``DCIM`` 下存在 DCF 目录（3 位数字 + 5 位字符）；
3. DCF 目录中存在 JPG/RAW 媒体文件；
4. 严格模式要求媒体文件具备可读的相机 EXIF（Make/Model/DateTimeOriginal）。

识别策略：

- ``strict``：用于 udev 自动触发，优先避免误报；
- ``balanced``：用于 ``watch``，允许空相机卡（必须存在 DCF 子目录）；
- ``manual``：用户显式指定路径时使用，只要求 ``DCIM`` 存在。

本模块只读卡内容，不修改任何文件，也不访问 NAS。
"""

from __future__ import annotations

import io
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import exifread

logger = logging.getLogger(__name__)

# 识别策略
POLICY_STRICT = "strict"
POLICY_BALANCED = "balanced"
POLICY_MANUAL = "manual"

# JPG 与 RAW 扩展名，全部使用小写比较
JPG_EXTENSIONS = frozenset({".jpg", ".jpeg", ".jpe"})
RAW_EXTENSIONS = frozenset(
    {
        ".nef",
        ".nrw",
        ".cr2",
        ".cr3",
        ".crw",
        ".arw",
        ".srf",
        ".sr2",
        ".orf",
        ".rw2",
        ".raw",
        ".raf",
        ".pef",
        ".dng",
        ".srw",
        ".x3f",
        ".3fr",
        ".fff",
        ".iiq",
        ".mrw",
        ".rwl",
        ".erf",
        ".mef",
        ".mos",
        ".kdc",
        ".dcr",
        ".bay",
    }
)
MEDIA_EXTENSIONS = JPG_EXTENSIONS | RAW_EXTENSIONS

# 相机在 DCF 目录中可能生成的辅助文件；空卡识别时允许这些文件存在，
# 避免把只有 notes.txt 等任意文件的普通 U 盘当成空相机卡。
AUXILIARY_EXTENSIONS = frozenset(
    {".dat", ".bin", ".log", ".mrk", ".idx", ".db", ".xml", ".thm"}
)

# DCF 目录名：3 位数字 + 5 位字母/数字/下划线。实际相机通常使用大写，
# 但 FAT/exFAT 大小写不敏感，这里容忍小写。
DCF_DIR_RE = re.compile(r"^[0-9]{3}[A-Za-z0-9_]{5}$")

# EXIF 时间解析格式，与 scanner.py 保持一致
EXIF_TIME_FORMATS = (
    "%Y:%m:%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y:%m:%d %H:%M",
)

# 只读取文件头附近的数据，避免为了识别而完整读取大文件
MAX_EXIF_BYTES = 2 * 1024 * 1024

# 常见 RAW/TIFF 文件头
_RAW_HEADER_SIGNATURES = (
    b"II*\x00",
    b"MM\x00*",
    b"IIRO",
    b"MMOR",
    b"IIU\x00",
    b"FUJIFILMCCD-RAW",
    b"FOVb",
)

# 简单缓存，避免 watch 每秒重复识别同一张卡
_CACHE_MAX_ENTRIES = 64
_CACHE_TTL_SECONDS = 2.0
_VERDICT_CACHE: dict[tuple[str, str, int, int], tuple[float, CardVerdict]] = {}


@dataclass(frozen=True)
class ExifInfo:
    """从媒体文件读取到的 EXIF 摘要

    Attributes:
        make: 相机厂商；无法读取时为 ``None``
        model: 相机型号；无法读取时为 ``None``
        datetime_original: 拍摄时间；无法解析时为 ``None``
    """

    make: str | None = None
    model: str | None = None
    datetime_original: datetime | None = None

    @property
    def complete(self) -> bool:
        """是否具备严格模式要求的三个字段"""
        return bool(self.make and self.model and self.datetime_original)


@dataclass(frozen=True)
class CardVerdict:
    """相机卡识别结果

    Attributes:
        is_camera: 是否判定为相机卡
        policy: 使用的识别策略
        reason: 判定原因
        mount_point: 被检查的挂载点
        has_dcim: 是否存在 ``DCIM``
        dcf_dirs: 识别到的 DCF 子目录名称
        samples: 用于 EXIF 检查的样本文件
        media_total: DCF 目录中的 JPG/RAW 文件总数
        jpg_count: JPG 文件数量
        raw_count: RAW 文件数量
        exif: 样本中读取到的 EXIF 摘要
        raw_fallback: 是否因为 RAW EXIF 不可读而降级
    """

    is_camera: bool
    policy: str
    reason: str
    mount_point: Path
    has_dcim: bool = False
    dcf_dirs: tuple[str, ...] = ()
    samples: tuple[Path, ...] = ()
    media_total: int = 0
    jpg_count: int = 0
    raw_count: int = 0
    exif: ExifInfo | None = None
    raw_fallback: bool = False


def clear_cache() -> None:
    """清空识别缓存，主要供测试和卡片变更后使用"""
    _VERDICT_CACHE.clear()


def _find_casefold_child(parent: Path, name: str) -> Path | None:
    """
    在目录中按大小写不敏感方式查找直接子项

    Args:
        parent: 父目录
        name: 目标名称

    Returns:
        匹配的路径；不存在或读取失败时返回 ``None``
    """
    target = name.casefold()
    try:
        with os.scandir(parent) as entries:
            for entry in entries:
                if entry.name.casefold() == target:
                    return Path(entry.path)
    except OSError as exc:
        logger.debug("无法读取目录 %s: %s", parent, exc)
    return None


def _is_directory(path: Path) -> bool:
    """判断路径是否为真实目录，不跟随符号链接"""
    try:
        return path.is_dir() and not path.is_symlink()
    except OSError:
        return False


def _is_regular_file(path: Path) -> bool:
    """判断路径是否为真实普通文件，不跟随符号链接"""
    try:
        return path.is_file() and not path.is_symlink()
    except OSError:
        return False


def _dcf_dirs(dcim: Path) -> list[Path]:
    """
    列出 ``DCIM`` 下的 DCF 子目录

    Args:
        dcim: ``DCIM`` 目录

    Returns:
        按名称排序的 DCF 目录路径列表
    """
    result: list[Path] = []
    try:
        with os.scandir(dcim) as entries:
            for entry in entries:
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                if DCF_DIR_RE.match(entry.name):
                    result.append(Path(entry.path))
    except OSError as exc:
        logger.debug("无法读取 DCIM 目录 %s: %s", dcim, exc)
    return sorted(result, key=lambda item: item.name)


def _collect_media(
    dcf_dirs: list[Path],
    sample_limit: int = 3,
) -> tuple[list[Path], list[Path], int, int]:
    """
    收集 DCF 目录中的媒体文件

    Args:
        dcf_dirs: DCF 目录列表
        sample_limit: 每类样本最多保留数量

    Returns:
        ``(raw_samples, jpg_samples, jpg_count, raw_count)``
    """
    raw_samples: list[Path] = []
    jpg_samples: list[Path] = []
    jpg_count = 0
    raw_count = 0

    for dcf_dir in dcf_dirs:
        try:
            with os.scandir(dcf_dir) as entries:
                for entry in entries:
                    try:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    ext = os.path.splitext(entry.name)[1].lower()
                    if ext in JPG_EXTENSIONS:
                        jpg_count += 1
                        if len(jpg_samples) < sample_limit:
                            jpg_samples.append(Path(entry.path))
                    elif ext in RAW_EXTENSIONS:
                        raw_count += 1
                        if len(raw_samples) < sample_limit:
                            raw_samples.append(Path(entry.path))
        except OSError as exc:
            logger.debug("无法读取 DCF 目录 %s: %s", dcf_dir, exc)

    return raw_samples, jpg_samples, jpg_count, raw_count


def _has_unknown_files(dcf_dirs: list[Path]) -> bool:
    """
    判断 DCF 目录中是否存在既不是媒体也不是相机辅助文件的文件

    Args:
        dcf_dirs: DCF 目录列表

    Returns:
        存在未知文件时返回 ``True``
    """
    for dcf_dir in dcf_dirs:
        try:
            with os.scandir(dcf_dir) as entries:
                for entry in entries:
                    try:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    ext = os.path.splitext(entry.name)[1].lower()
                    if ext not in MEDIA_EXTENSIONS and ext not in AUXILIARY_EXTENSIONS:
                        return True
        except OSError:
            continue
    return False


def _parse_exif_datetime(value: str) -> datetime | None:
    """
    解析 EXIF 时间字符串

    Args:
        value: EXIF DateTimeOriginal 字符串

    Returns:
        datetime；无法按支持格式解析时返回 ``None``
    """
    text = value.strip()
    candidates = [text]
    if len(text) > 19:
        candidates.append(text[:19])
    for candidate in candidates:
        for fmt in EXIF_TIME_FORMATS:
            try:
                return datetime.strptime(candidate, fmt)
            except ValueError:
                continue
    return None


def read_exif_info(path: Path) -> ExifInfo | None:
    """
    读取媒体文件的 EXIF 摘要

    只读取文件头附近的数据，避免完整读取 RAW/JPG。读取失败或没有 EXIF
    时返回 ``None``；部分字段存在时返回带空字段的 :class:`ExifInfo`。

    Args:
        path: 媒体文件路径

    Returns:
        EXIF 摘要；文件不可读时返回 ``None``
    """
    try:
        with open(path, "rb") as handle:
            data = handle.read(MAX_EXIF_BYTES)
        if not data:
            return None
        tags = exifread.process_file(
            io.BytesIO(data),
            details=False,
            extract_thumbnail=False,
        )
    except Exception as exc:  # noqa: BLE001 - 第三方解析异常类型较多
        logger.debug("读取 EXIF 失败 %s: %s", path, exc)
        return None

    make = str(tags.get("Image Make", "")).strip() or None
    model = str(tags.get("Image Model", "")).strip() or None
    raw_time = tags.get("EXIF DateTimeOriginal")
    dt = _parse_exif_datetime(str(raw_time)) if raw_time is not None else None
    return ExifInfo(make=make, model=model, datetime_original=dt)


def _valid_media_header(path: Path, ext: str) -> bool:
    """
    检查媒体文件头是否有效

    Args:
        path: 文件路径
        ext: 小写扩展名

    Returns:
        是否为可识别的 JPG/RAW 文件头
    """
    try:
        with open(path, "rb") as handle:
            head = handle.read(32)
    except OSError:
        return False

    if ext in JPG_EXTENSIONS:
        return head.startswith(b"\xff\xd8\xff")
    if ext in RAW_EXTENSIONS:
        if any(head.startswith(sig) for sig in _RAW_HEADER_SIGNATURES):
            return True
        # CR3 等 ISO BMFF 容器
        return len(head) >= 12 and head[4:8] == b"ftyp"
    return False


def _cache_key(
    mount_point: Path,
    policy: str,
    dcim: Path | None,
) -> tuple[str, str, int, int] | None:
    """
    构造识别缓存键

    Args:
        mount_point: 挂载点
        policy: 识别策略
        dcim: DCIM 目录；不存在时使用挂载点本身

    Returns:
        缓存键；无法读取 stat 时返回 ``None``
    """
    target = dcim if dcim is not None else mount_point
    try:
        stat = target.stat()
    except OSError:
        return None
    return str(mount_point), policy, stat.st_mtime_ns, stat.st_ino


def _store_cache(key: tuple[str, str, int, int] | None, verdict: CardVerdict) -> None:
    """写入识别缓存，超过上限时整体清空"""
    if key is None:
        return
    if len(_VERDICT_CACHE) >= _CACHE_MAX_ENTRIES:
        _VERDICT_CACHE.clear()
    _VERDICT_CACHE[key] = (time.monotonic(), verdict)


def inspect_card(
    mount_point: Path,
    *,
    policy: str = POLICY_BALANCED,
    sample_limit: int = 3,
    use_cache: bool = True,
) -> CardVerdict:
    """
    检查挂载点是否为相机卡

    Args:
        mount_point: 挂载点路径
        policy: ``strict`` / ``balanced`` / ``manual``
        sample_limit: EXIF 样本数量上限
        use_cache: 是否使用短期缓存

    Returns:
        :class:`CardVerdict` 识别结果
    """
    if policy not in {POLICY_STRICT, POLICY_BALANCED, POLICY_MANUAL}:
        raise ValueError(f"未知识别策略: {policy!r}")

    if not _is_directory(mount_point):
        return CardVerdict(
            is_camera=False,
            policy=policy,
            reason="mount_not_accessible",
            mount_point=mount_point,
        )

    dcim = _find_casefold_child(mount_point, "DCIM")
    if dcim is None or not _is_directory(dcim):
        return CardVerdict(
            is_camera=False,
            policy=policy,
            reason="no_dcim",
            mount_point=mount_point,
        )

    key = _cache_key(mount_point, policy, dcim)
    if use_cache and key is not None:
        cached = _VERDICT_CACHE.get(key)
        if cached is not None:
            cached_at, verdict = cached
            if time.monotonic() - cached_at <= _CACHE_TTL_SECONDS:
                return verdict

    dcf_dirs = _dcf_dirs(dcim)
    if not dcf_dirs:
        verdict = CardVerdict(
            is_camera=policy == POLICY_MANUAL,
            policy=policy,
            reason="dcim_without_dcf",
            mount_point=mount_point,
            has_dcim=True,
        )
        _store_cache(key, verdict)
        return verdict

    raw_samples, jpg_samples, jpg_count, raw_count = _collect_media(
        dcf_dirs,
        sample_limit=sample_limit,
    )
    samples = tuple((raw_samples + jpg_samples)[:sample_limit])

    if not samples:
        if policy == POLICY_MANUAL or (
            policy == POLICY_BALANCED and dcf_dirs and not _has_unknown_files(dcf_dirs)
        ):
            verdict = CardVerdict(
                is_camera=True,
                policy=policy,
                reason="empty_dcf_card",
                mount_point=mount_point,
                has_dcim=True,
                dcf_dirs=tuple(item.name for item in dcf_dirs),
                media_total=0,
            )
        else:
            verdict = CardVerdict(
                is_camera=False,
                policy=policy,
                reason="no_media",
                mount_point=mount_point,
                has_dcim=True,
                dcf_dirs=tuple(item.name for item in dcf_dirs),
            )
        _store_cache(key, verdict)
        return verdict

    exif: ExifInfo | None = None
    for sample in samples:
        info = read_exif_info(sample)
        if info is not None and info.complete:
            exif = info
            break
        if exif is None and info is not None:
            exif = info

    if policy != POLICY_STRICT:
        verdict = CardVerdict(
            is_camera=True,
            policy=policy,
            reason="dcf_media",
            mount_point=mount_point,
            has_dcim=True,
            dcf_dirs=tuple(item.name for item in dcf_dirs),
            samples=samples,
            media_total=jpg_count + raw_count,
            jpg_count=jpg_count,
            raw_count=raw_count,
            exif=exif,
        )
        _store_cache(key, verdict)
        return verdict

    if exif is not None and exif.complete:
        verdict = CardVerdict(
            is_camera=True,
            policy=policy,
            reason="dcf_jpg_raw_exif",
            mount_point=mount_point,
            has_dcim=True,
            dcf_dirs=tuple(item.name for item in dcf_dirs),
            samples=samples,
            media_total=jpg_count + raw_count,
            jpg_count=jpg_count,
            raw_count=raw_count,
            exif=exif,
        )
        _store_cache(key, verdict)
        return verdict

    # RAW 降级：采样中必须有 RAW，文件头有效，且没有任何样本具备完整 EXIF
    raw_sample_valid = any(
        _valid_media_header(sample, os.path.splitext(sample.name)[1].lower())
        for sample in samples
        if os.path.splitext(sample.name)[1].lower() in RAW_EXTENSIONS
    )
    if raw_sample_valid:
        logger.warning(
            "严格识别降级为 balanced：RAW EXIF 不可读 %s",
            mount_point,
        )
        verdict = CardVerdict(
            is_camera=True,
            policy=POLICY_BALANCED,
            reason="raw_exif_fallback",
            mount_point=mount_point,
            has_dcim=True,
            dcf_dirs=tuple(item.name for item in dcf_dirs),
            samples=samples,
            media_total=jpg_count + raw_count,
            jpg_count=jpg_count,
            raw_count=raw_count,
            exif=exif,
            raw_fallback=True,
        )
        _store_cache(key, verdict)
        return verdict

    verdict = CardVerdict(
        is_camera=False,
        policy=policy,
        reason="strict_exif_missing",
        mount_point=mount_point,
        has_dcim=True,
        dcf_dirs=tuple(item.name for item in dcf_dirs),
        samples=samples,
        media_total=jpg_count + raw_count,
        jpg_count=jpg_count,
        raw_count=raw_count,
        exif=exif,
    )
    _store_cache(key, verdict)
    return verdict


def is_camera_card(mount_point: Path, *, policy: str = POLICY_BALANCED) -> bool:
    """
    判断挂载点是否为相机卡

    Args:
        mount_point: 挂载点路径
        policy: 识别策略

    Returns:
        是否为相机卡
    """
    return inspect_card(mount_point, policy=policy).is_camera
