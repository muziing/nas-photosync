"""
拍摄时间模型

用本地时间、UTC 偏移和 UTC 绝对时刻共同描述媒体拍摄时间，不保存 IANA
时区名。本模块只依赖标准库，供媒体解析、同步流水线、上传器与账本事件共用。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nas_photosync.core.photo import PhotoFile

# 时间来源：照片 EXIF、视频容器、文件修改时间
TIME_SOURCE_EXIF = "exif"
TIME_SOURCE_CONTAINER = "container"
TIME_SOURCE_MTIME = "mtime"
VALID_TIME_SOURCES = frozenset(
    {TIME_SOURCE_EXIF, TIME_SOURCE_CONTAINER, TIME_SOURCE_MTIME}
)

# UTC 偏移来源：直接标签、GPS 时钟差、可选时区库、会话继承和默认时区
OFFSET_SOURCE_EXIF = "exif_offset"
OFFSET_SOURCE_GPS = "gps_clock"
OFFSET_SOURCE_TIMEZONEFINDER = "timezonefinder"
OFFSET_SOURCE_SESSION = "session"
OFFSET_SOURCE_USER = "user_rule"
OFFSET_SOURCE_DEFAULT = "default"
OFFSET_SOURCE_LEGACY = "legacy_v1"
VALID_OFFSET_SOURCES = frozenset(
    {
        OFFSET_SOURCE_EXIF,
        OFFSET_SOURCE_GPS,
        OFFSET_SOURCE_TIMEZONEFINDER,
        OFFSET_SOURCE_SESSION,
        OFFSET_SOURCE_USER,
        OFFSET_SOURCE_DEFAULT,
        OFFSET_SOURCE_LEGACY,
    }
)

# 现实世界 UTC 偏移范围：UTC-12:00 到 UTC+14:00
MIN_UTC_OFFSET_MINUTES = -12 * 60
MAX_UTC_OFFSET_MINUTES = 14 * 60


@dataclass(frozen=True)
class CaptureCandidate:
    """待解析的媒体时间候选

    Attributes:
        local: 文件提供的本地墙上时间（naive）；视频等只有绝对时刻时为空
        utc: 文件提供的 UTC 绝对时刻；照片只有本地时间时为空
        modification_time: 文件修改时间戳，时间缺失时作为最后回退
        time_source: 主时间来源 ``exif`` / ``container`` / ``mtime``
        gps_latitude: GPS 纬度
        gps_longitude: GPS 经度
        gps_datetime: GPS UTC 时间，用于推导本地时间偏移
        explicit_offset_minutes: 文件显式写入的 UTC 偏移分钟数
        camera_key: 用于会话内偏移继承的相机标识
    """

    local: datetime | None
    utc: datetime | None
    modification_time: float
    time_source: str
    gps_latitude: float | None = None
    gps_longitude: float | None = None
    gps_datetime: datetime | None = None
    explicit_offset_minutes: int | None = None
    camera_key: str | None = None


@dataclass(frozen=True)
class ResolvedCapture:
    """已解析的拍摄时间

    Attributes:
        captured_local: 用于展示和命名的本地 naive 时间
        captured_at_utc: 带 UTC 时区的绝对拍摄时刻
        utc_offset_minutes: 本地时间相对 UTC 的偏移分钟数
        time_source: 主时间来源
        offset_source: 偏移来源
    """

    captured_local: datetime
    captured_at_utc: datetime
    utc_offset_minutes: int
    time_source: str
    offset_source: str


def format_utc_offset(offset_minutes: int) -> str:
    """
    把 UTC 偏移分钟数格式化为 ``+HH:MM`` / ``-HH:MM``

    Args:
        offset_minutes: 相对 UTC 的分钟偏移

    Returns:
        便于展示的偏移字符串
    """
    sign = "+" if offset_minutes >= 0 else "-"
    total = abs(offset_minutes)
    hours, minutes = divmod(total, 60)
    return f"{sign}{hours:02d}:{minutes:02d}"


def local_to_utc(local: datetime, offset_minutes: int) -> datetime:
    """
    把本地 naive 时间按固定偏移转换为 UTC

    Args:
        local: 本地 naive 时间
        offset_minutes: 本地时间相对 UTC 的分钟偏移

    Returns:
        带 UTC 时区的 datetime
    """
    return (local - timedelta(minutes=offset_minutes)).replace(tzinfo=UTC)


def utc_to_local(moment: datetime, offset_minutes: int) -> datetime:
    """
    把带时区时间转换为指定固定偏移的本地 naive 时间

    Args:
        moment: 带任意时区的时间
        offset_minutes: 目标本地时间相对 UTC 的分钟偏移

    Returns:
        目标本地 naive 时间
    """
    return moment.astimezone(UTC).replace(tzinfo=None) + timedelta(
        minutes=offset_minutes
    )


def candidate_from_photo(photo: PhotoFile) -> CaptureCandidate:
    """
    把照片领域对象转换为时间解析候选

    Args:
        photo: 已读取 EXIF/容器时间的照片

    Returns:
        时间解析候选
    """
    return CaptureCandidate(
        local=photo.capture_local,
        utc=photo.capture_utc,
        modification_time=photo.modification_time,
        time_source=photo.time_source or TIME_SOURCE_MTIME,
        gps_latitude=photo.gps_latitude,
        gps_longitude=photo.gps_longitude,
        gps_datetime=photo.gps_datetime,
        explicit_offset_minutes=photo.explicit_offset_minutes,
        camera_key=photo.camera_key,
    )
