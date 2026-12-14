"""
照片领域模型

``PhotoFile`` 是扫描、缓存、上传与清单共用的纯数据对象，放在 ``core``
以避免远程层反向依赖媒体层。
"""

from __future__ import annotations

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
    exif_datetime: datetime | None = None  # EXIF 拍摄时间
    gps_latitude: float | None = None  # GPS 纬度
    gps_longitude: float | None = None  # GPS 经度
    gps_datetime: datetime | None = None  # GPS 时间（UTC）
    modification_time_ns: int | None = None  # 纳秒级修改时间（清单匹配用）
    source_path: Path | None = None  # 缓存照片对应的原始 SD 卡路径
    kind: str = "photo"  # 媒体类型：photo / video
    # 时间来源：None 表示旧调用方未设置，由上传器按 EXIF 是否存在回退；
    # 新扫描结果会显式写入 exif / container / mtime。
    time_source: str | None = None
