"""
EXIF 读取与解析

集中处理相机卡识别、照片扫描和快速跳过共用的 EXIF 时间、厂商型号与
GPS 信息解析，避免同一格式在多处重复实现。
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import exifread

from nas_photosync.core.capture import (
    MAX_UTC_OFFSET_MINUTES,
    MIN_UTC_OFFSET_MINUTES,
)

logger = logging.getLogger(__name__)

# EXIF 时间解析格式
EXIF_TIME_FORMATS = (
    "%Y:%m:%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y:%m:%d %H:%M",
)

# 只读取文件头附近的数据，避免为了读取 EXIF 而完整读取大文件
MAX_EXIF_BYTES = 2 * 1024 * 1024


def _read_exif_tags(path: Path) -> dict[str, Any] | None:
    """
    读取固定上限文件头并用 exifread 解析标签

    所有 EXIF 读取路径统一经过本函数：只把前 ``MAX_EXIF_BYTES`` 字节读入
    ``BytesIO``，显式关闭缩略图提取，避免恶意/超大 RAW/JPG/TIFF 让第三方
    解析器完整读取文件或额外提取缩略图。

    Args:
        path: 媒体文件路径

    Returns:
        ``exifread`` 标签字典；空文件返回 ``None``

    Raises:
        OSError: 文件打开或读取失败
        Exception: 第三方解析异常由调用方捕获并降级
    """
    with open(path, "rb") as handle:
        data = handle.read(MAX_EXIF_BYTES)
    if not data:
        return None
    return exifread.process_file(
        io.BytesIO(data),
        details=False,
        extract_thumbnail=False,
    )


@dataclass(frozen=True)
class ExifInfo:
    """从媒体文件读取到的 EXIF 摘要

    Attributes:
        make: 相机厂商；无法读取时为 ``None``
        model: 相机型号；无法读取时为 ``None``
        datetime_original: 拍摄时间；无法解析时为 ``None``
        utc_offset_minutes: 与拍摄时间配套的显式 UTC 偏移
    """

    make: str | None = None
    model: str | None = None
    datetime_original: datetime | None = None
    utc_offset_minutes: int | None = None

    @property
    def complete(self) -> bool:
        """是否具备严格模式要求的三个字段"""
        return bool(self.make and self.model and self.datetime_original)


@dataclass(frozen=True)
class PhotoExif:
    """照片 EXIF 时间、GPS 与显式偏移摘要"""

    datetime_original: datetime | None = None
    utc_offset_minutes: int | None = None
    gps_latitude: float | None = None
    gps_longitude: float | None = None
    gps_datetime: datetime | None = None
    camera_key: str | None = None


def parse_exif_datetime(value: str) -> datetime | None:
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
        tags = _read_exif_tags(path)
        if tags is None:
            return None
        return exif_info_from_tags(tags)
    except Exception as exc:  # noqa: BLE001 - 第三方解析异常类型较多
        # 第三方异常文本可能回显 EXIF 标签内容；只记录异常类型，避免把
        # GPS/序列号等敏感字段带入日志。
        logger.debug("Failed to read EXIF %s (%s)", path, type(exc).__name__)
        return None


def parse_utc_offset(value: object) -> int | None:
    """
    解析 EXIF ``OffsetTime*`` 标签为 UTC 偏移分钟数

    支持 ``+HH:MM``、``-HH:MM`` 和 ``Z`` 形式，并拒绝超出真实世界范围的
    偏移。格式异常时返回 ``None``，由后续偏移来源继续回退。

    Args:
        value: 标签原始值

    Returns:
        UTC 偏移分钟数；无法解析时返回 ``None``
    """
    text = str(value).strip()
    if text in {"Z", "z"}:
        return 0
    if len(text) != 6 or text[0] not in "+-" or text[3] != ":":
        return None
    try:
        hours = int(text[1:3])
        minutes = int(text[4:6])
    except ValueError:
        return None
    if minutes >= 60:
        return None
    total = hours * 60 + minutes
    if text[0] == "-":
        total = -total
    if not MIN_UTC_OFFSET_MINUTES <= total <= MAX_UTC_OFFSET_MINUTES:
        return None
    return total


def read_exif_datetime_with_offset(
    tags: dict[str, Any],
) -> tuple[datetime | None, int | None]:
    """
    读取拍摄时间及与之配套的显式 UTC 偏移

    每个时间标签只使用语义对应的偏移标签，避免把 ``OffsetTime`` 错配给
    ``DateTimeOriginal``。

    Args:
        tags: ``exifread`` 返回的标签字典

    Returns:
        ``(本地拍摄时间, UTC 偏移分钟数)``；时间无法解析时返回 ``(None, None)``
    """
    pairs = (
        ("EXIF DateTimeOriginal", "EXIF OffsetTimeOriginal"),
        ("EXIF DateTimeDigitized", "EXIF OffsetTimeDigitized"),
        ("Image DateTime", "EXIF OffsetTime"),
    )
    for time_tag, offset_tag in pairs:
        if time_tag not in tags:
            continue
        dt = parse_exif_datetime(str(tags[time_tag]))
        if dt is None:
            continue
        offset = parse_utc_offset(tags[offset_tag]) if offset_tag in tags else None
        return dt, offset
    return None, None


def exif_info_from_tags(tags: dict[str, Any]) -> ExifInfo:
    """
    从 EXIF 标签字典构造摘要

    供 JPEG/RAW 与 HEIF 内嵌 EXIF 共用，避免两处重复解析厂商、型号、
    拍摄时间与配套偏移。

    Args:
        tags: ``exifread`` 返回的标签字典

    Returns:
        包含厂商、型号、拍摄时间与偏移的 :class:`ExifInfo`
    """
    make = str(tags.get("Image Make", "")).strip() or None
    model = str(tags.get("Image Model", "")).strip() or None
    dt, offset = read_exif_datetime_with_offset(tags)
    return ExifInfo(
        make=make,
        model=model,
        datetime_original=dt,
        utc_offset_minutes=offset,
    )


def read_exif_datetime(file_path: Path) -> datetime | None:
    """
    只读取 EXIF 拍摄时间

    用于快速跳过 L1：只解析 JPEG 头部 EXIF，不读取 GPS，不提取缩略图，
    避免完整读取大文件。读取失败时返回 ``None``。

    Args:
        file_path: 照片路径

    Returns:
        EXIF 拍摄时间；无法读取时返回 ``None``
    """
    try:
        tags = _read_exif_tags(file_path)
        if tags is None:
            return None
        return read_exif_datetime_from_tags(tags)
    except Exception as exc:  # noqa: BLE001 - 第三方解析异常类型较多
        logger.debug(
            "Failed to read EXIF time quickly %s (%s)",
            file_path,
            type(exc).__name__,
        )
        return None


def read_exif_datetime_from_tags(tags: dict[str, Any]) -> datetime | None:
    """
    从 EXIF 标签中读取拍摄时间

    优先 DateTimeOriginal，其次 DateTimeDigitized，最后 Image DateTime。

    Args:
        tags: EXIF 标签字典

    Returns:
        拍摄时间；无法读取时返回 ``None``
    """
    dt, _offset = read_exif_datetime_with_offset(tags)
    if dt is None:
        logger.debug("No EXIF time information found")
    return dt


def convert_gps_coordinate(values: list[Any], ref: str) -> float | None:
    """
    将 GPS 度分秒转换为十进制度数

    Args:
        values: [度, 分, 秒] 列表，每个元素可能是分数
        ref: 方向参考（N/S/E/W）

    Returns:
        十进制度数；转换失败返回 ``None``
    """
    try:
        degrees = float(values[0].num) / float(values[0].den)
        minutes = float(values[1].num) / float(values[1].den)
        seconds = float(values[2].num) / float(values[2].den)
        decimal = degrees + minutes / 60 + seconds / 3600
        if ref in ["S", "W"]:
            decimal = -decimal
        return decimal
    except Exception as exc:  # noqa: BLE001 - EXIF 分数类型不固定
        logger.warning("GPS coordinate conversion failed (%s)", type(exc).__name__)
        return None


def read_gps_coordinates(
    tags: dict[str, Any],
) -> tuple[float | None, float | None]:
    """
    从 EXIF 标签中读取 GPS 坐标

    Args:
        tags: EXIF 标签字典

    Returns:
        (纬度, 经度) 元组，无法读取时返回 (None, None)
    """
    try:
        if "GPS GPSLatitude" not in tags or "GPS GPSLatitudeRef" not in tags:
            return None, None

        latitude = convert_gps_coordinate(
            tags["GPS GPSLatitude"].values,
            str(tags["GPS GPSLatitudeRef"]),
        )
        if "GPS GPSLongitude" not in tags or "GPS GPSLongitudeRef" not in tags:
            return latitude, None
        longitude = convert_gps_coordinate(
            tags["GPS GPSLongitude"].values,
            str(tags["GPS GPSLongitudeRef"]),
        )
        return latitude, longitude
    except Exception as exc:  # noqa: BLE001 - EXIF 结构不固定
        logger.warning("Failed to read GPS coordinates (%s)", type(exc).__name__)
        return None, None


def read_gps_datetime(tags: dict[str, Any]) -> datetime | None:
    """
    从 EXIF 标签中读取 GPS 时间

    Args:
        tags: EXIF 标签字典

    Returns:
        UTC 时间；无法读取时返回 ``None``
    """
    try:
        if "GPS GPSDate" not in tags or "GPS GPSTimeStamp" not in tags:
            return None

        date_parts = str(tags["GPS GPSDate"]).split(":")
        if len(date_parts) != 3:
            return None
        year, month, day = (int(part) for part in date_parts)

        time_values = tags["GPS GPSTimeStamp"].values
        hour = int(float(time_values[0].num) / float(time_values[0].den))
        minute = int(float(time_values[1].num) / float(time_values[1].den))
        second = int(float(time_values[2].num) / float(time_values[2].den))
        return datetime(year, month, day, hour, minute, second, tzinfo=UTC)
    except Exception as exc:  # noqa: BLE001 - EXIF 结构不固定
        logger.warning("Failed to read GPS time (%s)", type(exc).__name__)
        return None


def read_photo_exif(file_path: Path) -> PhotoExif:
    """
    读取照片的拍摄时间、显式偏移、GPS 与相机标识

    Args:
        file_path: 照片文件路径

    Returns:
        :class:`PhotoExif`；读取失败时各字段为空
    """
    try:
        tags = _read_exif_tags(file_path)
        if tags is None:
            return PhotoExif()
        dt, offset = read_exif_datetime_with_offset(tags)
        latitude, longitude = read_gps_coordinates(tags)
        return PhotoExif(
            datetime_original=dt,
            utc_offset_minutes=offset,
            gps_latitude=latitude,
            gps_longitude=longitude,
            gps_datetime=read_gps_datetime(tags),
            camera_key=_camera_key_from_tags(tags),
        )
    except Exception as exc:  # noqa: BLE001 - 第三方解析异常类型较多
        logger.warning("Failed to read EXIF %s (%s)", file_path, type(exc).__name__)
        return PhotoExif()


def _camera_key_from_tags(tags: dict[str, Any]) -> str | None:
    """
    构造仅驻留内存的相机标识，用于同一会话内偏移继承

    只使用厂商、型号和机身序列号，不写入日志或账本。

    Args:
        tags: ``exifread`` 返回的标签字典

    Returns:
        相机标识；信息不足时返回 ``None``
    """
    parts = [
        str(tags.get("Image Make", "")).strip(),
        str(tags.get("Image Model", "")).strip(),
    ]
    serial = tags.get("EXIF BodySerialNumber") or tags.get("MakerNote SerialNumber")
    if serial is not None:
        parts.append(str(serial).strip())
    text = "|".join(part for part in parts if part)
    return text or None
