"""
相机卡内容识别模块

本模块不再依赖读卡器型号或 USB VID/PID，而是根据卡内内容判断是否为
相机 SD 卡：

1. 挂载点根目录存在 ``DCIM``；
2. ``DCIM`` 下存在 DCF 目录（3 位数字 + 5 位字符）；
3. DCF 目录中存在 JPG/RAW/HEIF 或 DCIM 内视频文件；
4. 严格模式要求完整相机 EXIF，或 HEIF/视频具备有效文件头。

识别策略：

- ``strict``：用于 udev 自动触发，优先避免误报；
- ``balanced``：用于 ``watch``，允许空相机卡（必须存在 DCF 子目录）；
- ``manual``：用户显式指定路径时使用，只要求 ``DCIM`` 存在。

本模块只读卡内容，不修改任何文件，也不访问 NAS。
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from nas_photosync.core.filenames import InvalidFilenameError, sanitize_filename
from nas_photosync.media import heif, video_meta
from nas_photosync.media.exif import ExifInfo, read_exif_info
from nas_photosync.media.formats import (
    AUXILIARY_EXTENSIONS,
    HEIF_EXTENSIONS,
    JPG_EXTENSIONS,
    MEDIA_EXTENSIONS,
    RAW_EXTENSIONS,
    SIDECAR_EXTENSIONS,
    VIDEO_EXTENSIONS,
)
from nas_photosync.media.paths import find_casefold_child

logger = logging.getLogger(__name__)

# 识别策略
POLICY_STRICT = "strict"
POLICY_BALANCED = "balanced"
POLICY_MANUAL = "manual"

# DCF 目录名：3 位数字 + 5 位字母/数字/下划线。实际相机通常使用大写，
# 但 FAT/exFAT 大小写不敏感，这里容忍小写。
DCF_DIR_RE = re.compile(r"^[0-9]{3}[A-Za-z0-9_]{5}$")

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
_VERDICT_CACHE: dict[tuple[str, str, bool, int, int], tuple[float, CardVerdict]] = {}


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
        media_total: 启用的媒体文件总数（照片 + 视频）
        jpg_count: JPG 文件数量
        raw_count: RAW 文件数量
        heif_count: HEIF/HEIC/HIF 文件数量
        video_count: 视频文件数量；即使视频被配置关闭也会统计
        sidecar_count: 侧车文件数量；不参与识别，仅供诊断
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
    heif_count: int = 0
    video_count: int = 0
    sidecar_count: int = 0
    exif: ExifInfo | None = None
    raw_fallback: bool = False


def clear_cache() -> None:
    """清空识别缓存，主要供测试和卡片变更后使用"""
    _VERDICT_CACHE.clear()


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


def _is_safe_entry_name(name: str) -> bool:
    """
    判断 DCF 目录项名称是否符合统一文件名安全规则

    与 :mod:`nas_photosync.media.scanner` 保持一致：含控制字符、路径分隔符
    或非法 UTF-8 代理项的目录项会在同步扫描时被跳过，识别阶段也不应把它们
    计入媒体、侧车或未知文件统计，避免 ``inspect`` 与 ``sync`` 计数不一致。

    Args:
        name: 目录项名称

    Returns:
        规范化成功返回 ``True``；属于同步会跳过的危险名称时返回 ``False``
    """
    try:
        sanitize_filename(name)
    except InvalidFilenameError:
        return False
    return True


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
        logger.debug("Cannot read DCIM directory %s: %s", dcim, exc)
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
                    if not _is_safe_entry_name(entry.name):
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
            logger.debug("Cannot read DCF directory %s: %s", dcf_dir, exc)

    return raw_samples, jpg_samples, jpg_count, raw_count


def _collect_extra_media(
    dcf_dirs: list[Path],
    sample_limit: int = 3,
) -> tuple[list[Path], list[Path], int, int]:
    """
    收集 DCF 目录中的 HEIF 与视频文件

    与 :func:`_collect_media` 分开实现，保持 JPG/RAW 计数逻辑简单，并让
    视频在配置关闭时仍能被诊断统计。

    Args:
        dcf_dirs: DCF 目录列表
        sample_limit: 每类样本最多保留数量

    Returns:
        ``(heif_samples, video_samples, heif_count, video_count)``
    """
    heif_samples: list[Path] = []
    video_samples: list[Path] = []
    heif_count = 0
    video_count = 0

    for dcf_dir in dcf_dirs:
        try:
            with os.scandir(dcf_dir) as entries:
                for entry in entries:
                    try:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    if not _is_safe_entry_name(entry.name):
                        continue
                    ext = os.path.splitext(entry.name)[1].lower()
                    if ext in HEIF_EXTENSIONS:
                        heif_count += 1
                        if len(heif_samples) < sample_limit:
                            heif_samples.append(Path(entry.path))
                    elif ext in VIDEO_EXTENSIONS:
                        video_count += 1
                        if len(video_samples) < sample_limit:
                            video_samples.append(Path(entry.path))
        except OSError as exc:
            logger.debug("Cannot read DCF directory %s: %s", dcf_dir, exc)

    return heif_samples, video_samples, heif_count, video_count


def _count_sidecars(dcf_dirs: list[Path]) -> int:
    """
    统计 DCF 目录中的侧车文件数量

    Args:
        dcf_dirs: DCF 目录列表

    Returns:
        侧车文件数量；读取失败时跳过
    """
    count = 0
    for dcf_dir in dcf_dirs:
        try:
            with os.scandir(dcf_dir) as entries:
                for entry in entries:
                    try:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    if not _is_safe_entry_name(entry.name):
                        continue
                    ext = os.path.splitext(entry.name)[1].lower()
                    if ext in SIDECAR_EXTENSIONS:
                        count += 1
        except OSError:
            continue
    return count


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
                    if not _is_safe_entry_name(entry.name):
                        continue
                    ext = os.path.splitext(entry.name)[1].lower()
                    if ext not in MEDIA_EXTENSIONS and ext not in AUXILIARY_EXTENSIONS:
                        return True
        except OSError:
            continue
    return False


def _valid_media_header(path: Path, ext: str) -> bool:
    """
    检查媒体文件头是否有效

    Args:
        path: 文件路径
        ext: 小写扩展名

    Returns:
        是否为可识别的 JPG/RAW/HEIF/视频文件头
    """
    if ext in HEIF_EXTENSIONS:
        return heif.is_heif_header(path)
    if ext in VIDEO_EXTENSIONS:
        return video_meta.is_video_header(path, ext)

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
    include_videos: bool = True,
) -> tuple[str, str, bool, int, int] | None:
    """
    构造识别缓存键

    Args:
        mount_point: 挂载点
        policy: 识别策略
        dcim: DCIM 目录；不存在时使用挂载点本身
        include_videos: 视频是否参与识别；影响最终判定，必须进入缓存键

    Returns:
        缓存键；无法读取 stat 时返回 ``None``
    """
    target = dcim if dcim is not None else mount_point
    try:
        stat = target.stat()
    except OSError:
        return None
    return str(mount_point), policy, include_videos, stat.st_mtime_ns, stat.st_ino


def _store_cache(
    key: tuple[str, str, bool, int, int] | None,
    verdict: CardVerdict,
) -> None:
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
    include_videos: bool = True,
) -> CardVerdict:
    """
    检查挂载点是否为相机卡

    Args:
        mount_point: 挂载点路径
        policy: ``strict`` / ``balanced`` / ``manual``
        sample_limit: 每类媒体样本数量上限
        use_cache: 是否使用短期缓存
        include_videos: 视频是否作为媒体证据参与识别

    Returns:
        :class:`CardVerdict` 识别结果
    """
    if policy not in {POLICY_STRICT, POLICY_BALANCED, POLICY_MANUAL}:
        raise ValueError(f"Unknown detection policy: {policy!r}")

    if not _is_directory(mount_point):
        return CardVerdict(
            is_camera=False,
            policy=policy,
            reason="mount_not_accessible",
            mount_point=mount_point,
        )

    dcim = find_casefold_child(mount_point, "DCIM")
    if dcim is None or not _is_directory(dcim):
        return CardVerdict(
            is_camera=False,
            policy=policy,
            reason="no_dcim",
            mount_point=mount_point,
        )

    key = _cache_key(mount_point, policy, dcim, include_videos)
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
    heif_samples, video_samples, heif_count, video_count = _collect_extra_media(
        dcf_dirs,
        sample_limit=sample_limit,
    )
    photo_samples = raw_samples + jpg_samples + heif_samples
    video_samples_enabled = video_samples if include_videos else []
    samples = tuple(photo_samples + video_samples_enabled)
    media_total = jpg_count + raw_count + heif_count
    if include_videos:
        media_total += video_count
    sidecar_count = _count_sidecars(dcf_dirs)
    dcf_names = tuple(item.name for item in dcf_dirs)

    if not samples:
        if policy == POLICY_MANUAL or (
            policy == POLICY_BALANCED and dcf_dirs and not _has_unknown_files(dcf_dirs)
        ):
            reason = (
                "videos_disabled"
                if video_count > 0 and not include_videos
                else "empty_dcf_card"
            )
            verdict = CardVerdict(
                is_camera=True,
                policy=policy,
                reason=reason,
                mount_point=mount_point,
                has_dcim=True,
                dcf_dirs=dcf_names,
                media_total=0,
                heif_count=heif_count,
                video_count=video_count,
                sidecar_count=sidecar_count,
            )
        else:
            verdict = CardVerdict(
                is_camera=False,
                policy=policy,
                reason="no_media",
                mount_point=mount_point,
                has_dcim=True,
                dcf_dirs=dcf_names,
                heif_count=heif_count,
                video_count=video_count,
                sidecar_count=sidecar_count,
            )
        _store_cache(key, verdict)
        return verdict

    exif: ExifInfo | None = None
    for sample in photo_samples:
        ext = os.path.splitext(sample.name)[1].lower()
        info = (
            heif.read_heif_info(sample)
            if ext in HEIF_EXTENSIONS
            else read_exif_info(sample)
        )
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
            dcf_dirs=dcf_names,
            samples=samples,
            media_total=media_total,
            jpg_count=jpg_count,
            raw_count=raw_count,
            heif_count=heif_count,
            video_count=video_count,
            sidecar_count=sidecar_count,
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
            dcf_dirs=dcf_names,
            samples=samples,
            media_total=media_total,
            jpg_count=jpg_count,
            raw_count=raw_count,
            heif_count=heif_count,
            video_count=video_count,
            sidecar_count=sidecar_count,
            exif=exif,
        )
        _store_cache(key, verdict)
        return verdict

    # HEIF/视频没有可读 EXIF 时，用文件头作为 strict 的来源证据。
    heif_header_valid = any(
        _valid_media_header(sample, os.path.splitext(sample.name)[1].lower())
        for sample in heif_samples
    )
    video_header_valid = include_videos and any(
        _valid_media_header(sample, os.path.splitext(sample.name)[1].lower())
        for sample in video_samples
    )
    header_reason = ""
    if heif_header_valid:
        header_reason = "dcf_heif_header"
    elif video_header_valid:
        header_reason = "dcf_video_header"
    if header_reason:
        verdict = CardVerdict(
            is_camera=True,
            policy=policy,
            reason=header_reason,
            mount_point=mount_point,
            has_dcim=True,
            dcf_dirs=dcf_names,
            samples=samples,
            media_total=media_total,
            jpg_count=jpg_count,
            raw_count=raw_count,
            heif_count=heif_count,
            video_count=video_count,
            sidecar_count=sidecar_count,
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
            "Strict detection downgraded to balanced: unreadable RAW EXIF %s",
            mount_point,
        )
        verdict = CardVerdict(
            is_camera=True,
            policy=POLICY_BALANCED,
            reason="raw_exif_fallback",
            mount_point=mount_point,
            has_dcim=True,
            dcf_dirs=dcf_names,
            samples=samples,
            media_total=media_total,
            jpg_count=jpg_count,
            raw_count=raw_count,
            heif_count=heif_count,
            video_count=video_count,
            sidecar_count=sidecar_count,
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
        dcf_dirs=dcf_names,
        samples=samples,
        media_total=media_total,
        jpg_count=jpg_count,
        raw_count=raw_count,
        heif_count=heif_count,
        video_count=video_count,
        sidecar_count=sidecar_count,
        exif=exif,
    )
    _store_cache(key, verdict)
    return verdict


def is_camera_card(
    mount_point: Path,
    *,
    policy: str = POLICY_BALANCED,
    include_videos: bool = True,
) -> bool:
    """
    判断挂载点是否为相机卡

    Args:
        mount_point: 挂载点路径
        policy: 识别策略
        include_videos: 视频是否参与识别

    Returns:
        是否为相机卡
    """
    return inspect_card(
        mount_point,
        policy=policy,
        include_videos=include_videos,
    ).is_camera
