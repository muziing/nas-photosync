"""
媒体元数据统一入口

按扩展名把拍摄时间与相机信息读取分发到 JPEG/RAW、HEIF 或视频容器解析，
避免扫描器、快速跳过和 dry-run 各自维护格式分支。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from nas_photosync.core.media import (
    HEIF_EXTENSIONS,
    VIDEO_EXTENSIONS,
    extension_of,
)
from nas_photosync.media import exif, heif, video_meta
from nas_photosync.media.exif import ExifInfo


def read_media_info(path: Path) -> ExifInfo | None:
    """
    读取媒体文件的元数据摘要

    Args:
        path: 媒体文件路径

    Returns:
        :class:`ExifInfo`；不支持或无法读取时返回 ``None``
    """
    ext = extension_of(path.name)
    if ext in HEIF_EXTENSIONS:
        return heif.read_heif_info(path)
    if ext in VIDEO_EXTENSIONS:
        return video_meta.read_video_info(path)
    return exif.read_exif_info(path)


def read_capture_datetime(path: Path) -> datetime | None:
    """
    只读取拍摄/创建时间

    视频 MP4/MOV 返回带 UTC 时区的时间；HEIF 与 JPEG/RAW 返回相机写入的
    本地 naive 时间。调用方负责结合偏移来源解析并归一化为账本时间模型。

    Args:
        path: 媒体文件路径

    Returns:
        拍摄/创建时间；无法读取时返回 ``None``
    """
    ext = extension_of(path.name)
    if ext in HEIF_EXTENSIONS:
        return heif.read_heif_datetime(path)
    if ext in VIDEO_EXTENSIONS:
        return video_meta.read_creation_time(path)
    return exif.read_exif_datetime(path)


def time_source_for(path: Path, capture_time: datetime | None) -> str:
    """
    根据扩展名与时间读取结果确定账本 ``time_source``

    Args:
        path: 媒体文件路径
        capture_time: 已读取的拍摄/创建时间

    Returns:
        ``exif`` / ``container`` / ``mtime``
    """
    if capture_time is None:
        return "mtime"
    if extension_of(path.name) in VIDEO_EXTENSIONS:
        return "container"
    return "exif"
