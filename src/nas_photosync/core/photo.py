"""
照片领域模型

``PhotoFile`` 是扫描、缓存、上传与清单共用的纯数据对象，放在 ``core``
以避免远程层反向依赖媒体层。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass
class PhotoFile:
    """照片文件信息"""

    path: Path
    filename: str
    size: int
    modification_time: float
    content_hash: str | None = None  # SHA-256
    capture_local: datetime | None = None  # 文件提供的本地 naive 时间
    capture_utc: datetime | None = None  # 容器等提供的 UTC 绝对时间
    gps_latitude: float | None = None  # GPS 纬度
    gps_longitude: float | None = None  # GPS 经度
    gps_datetime: datetime | None = None  # GPS 时间（UTC）
    explicit_offset_minutes: int | None = None  # EXIF 显式 UTC 偏移
    camera_key: str | None = None  # 会话偏移继承使用的相机标识
    modification_time_ns: int | None = None  # 纳秒级修改时间（清单匹配用）
    source_path: Path | None = None  # 缓存照片对应的原始 SD 卡路径
    kind: str = "photo"  # 媒体类型：photo / video
    # 时间来源：exif / container / mtime；由扫描器显式写入
    time_source: str | None = None
    # 扫描时的 inode/设备号快照；用于复制或哈希前确认打开的文件仍是同一对象。
    # 旧调用方或缓存照片不设置时为 None，此时只校验大小与 mtime。
    inode: int | None = None
    device: int | None = None


def photo_stat_mismatch(photo: PhotoFile, info: os.stat_result) -> str | None:
    """
    比较已打开文件描述符的 ``fstat`` 结果与扫描快照

    用于缩小“扫描后源文件被替换或改写”的 TOCTOU 窗口：调用方应以
    ``O_NOFOLLOW`` 打开文件并传入该 fd 的 ``fstat`` 结果。

    Args:
        photo: 扫描阶段生成的 :class:`PhotoFile`
        info: 已打开文件描述符的 ``os.fstat`` 结果

    Returns:
        不一致原因（英文，供日志与错误信息使用）；一致时返回 ``None``
    """
    if photo.size != info.st_size:
        return f"size changed ({photo.size} -> {info.st_size})"
    if (
        photo.modification_time_ns is not None
        and info.st_mtime_ns != photo.modification_time_ns
    ):
        return "mtime changed"
    if photo.inode is not None and info.st_ino != photo.inode:
        return f"inode changed ({photo.inode} -> {info.st_ino})"
    if photo.device is not None and info.st_dev != photo.device:
        return f"device changed ({photo.device} -> {info.st_dev})"
    return None
