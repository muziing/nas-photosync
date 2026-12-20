"""
时区解析模块

根据 GPS 坐标推断拍摄时区，实现精确的"拍摄时当地时间"
"""

import logging
from datetime import datetime
from typing import Any

from timezonefinder import TimezoneFinder

logger = logging.getLogger(__name__)


class TimezoneResolver:
    """时区解析器"""

    def __init__(self, default_timezone: str = "Asia/Shanghai") -> None:
        """
        初始化时区解析器

        Args:
            default_timezone: 默认时区（当无法推断时使用）
        """
        self._tf = TimezoneFinder()
        self._default_timezone = default_timezone
        # 缓存：日期 -> 时区（用于同一天推断）
        self._date_timezone_cache: dict[str, str] = {}
        logger.debug("Time zone resolver initialised; default: %s", default_timezone)

    def resolve_timezone_from_gps(
        self, latitude: float | None, longitude: float | None
    ) -> str | None:
        """
        根据 GPS 坐标推断时区

        Args:
            latitude: 纬度（-90 到 90）
            longitude: 经度（-180 到 180）

        Returns:
            时区名称（如 "Asia/Shanghai"），无法推断时返回 None
        """
        if latitude is None or longitude is None:
            return None

        try:
            timezone = self._tf.timezone_at(lat=latitude, lng=longitude)
            if timezone:
                # 只记录解析结果，不记录精确坐标
                logger.debug("GPS time zone inferred: %s", timezone)
                return timezone
            else:
                logger.warning("GPS time zone inference failed (coordinates hidden)")
                return None
        except Exception as e:
            # 只记录异常类型，避免第三方库错误文本回显精确坐标
            logger.error("GPS time zone inference failed (%s)", type(e).__name__)
            return None

    def resolve_timezone_for_photo(
        self,
        photo_date: datetime,
        gps_latitude: float | None = None,
        gps_longitude: float | None = None,
    ) -> str:
        """
        为照片解析时区（综合多种策略）

        优先级：
        1. GPS 推断时区
        2. 同一天其他照片的时区（推断规则）
        3. 默认时区

        Args:
            photo_date: 照片拍摄日期
            gps_latitude: GPS 纬度
            gps_longitude: GPS 经度

        Returns:
            时区名称
        """
        # 策略 1: GPS 推断
        if gps_latitude is not None and gps_longitude is not None:
            timezone = self.resolve_timezone_from_gps(gps_latitude, gps_longitude)
            if timezone:
                # 缓存这个日期的时区
                date_key = photo_date.strftime("%Y-%m-%d")
                self._date_timezone_cache[date_key] = timezone
                return timezone

        # 策略 2: 同一天推断
        date_key = photo_date.strftime("%Y-%m-%d")
        if date_key in self._date_timezone_cache:
            timezone = self._date_timezone_cache[date_key]
            logger.debug(
                "Using same-day inferred time zone: %s -> %s", date_key, timezone
            )
            return timezone

        # 策略 3: 默认时区
        logger.debug("Using default time zone: %s", self._default_timezone)
        return self._default_timezone

    def batch_resolve_timezones(self, photos: list[dict[str, Any]]) -> dict[int, str]:
        """
        批量解析照片时区（先扫描所有照片，再统一推断）

        这个方法会先收集所有有 GPS 的照片，建立日期->时区的映射，
        然后再为没有 GPS 的照片推断时区。

        Args:
            photos: 照片信息列表，每项包含:
                - index: 照片索引
                - date: 拍摄日期
                - latitude: GPS 纬度（可选）
                - longitude: GPS 经度（可选）

        Returns:
            字典：照片索引 -> 时区名称
        """
        result: dict[int, str] = {}

        # 第一轮：处理有 GPS 的照片，建立日期->时区缓存
        for photo in photos:
            if photo.get("latitude") is not None and photo.get("longitude") is not None:
                timezone = self.resolve_timezone_from_gps(
                    photo["latitude"], photo["longitude"]
                )
                if timezone:
                    date_key = photo["date"].strftime("%Y-%m-%d")
                    self._date_timezone_cache[date_key] = timezone
                    result[photo["index"]] = timezone

        # 第二轮：为没有 GPS 的照片推断时区
        for photo in photos:
            if photo["index"] not in result:
                date_key = photo["date"].strftime("%Y-%m-%d")
                if date_key in self._date_timezone_cache:
                    result[photo["index"]] = self._date_timezone_cache[date_key]
                    logger.debug(
                        "Photo %s using same-day inferred time zone: %s -> %s",
                        photo["index"],
                        date_key,
                        self._date_timezone_cache[date_key],
                    )
                else:
                    result[photo["index"]] = self._default_timezone
                    logger.debug(
                        "Photo %s using default time zone: %s",
                        photo["index"],
                        self._default_timezone,
                    )

        return result

    def reset_cache(self) -> None:
        """重置日期->时区缓存"""
        self._date_timezone_cache.clear()
        logger.debug("Time zone cache reset")

    def get_cache_stats(self) -> dict[str, Any]:
        """获取缓存统计信息"""
        return {
            "cached_dates": len(self._date_timezone_cache),
            "default_timezone": self._default_timezone,
        }
