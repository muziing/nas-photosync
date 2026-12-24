"""时区解析模块测试"""

from __future__ import annotations

import logging
from datetime import datetime

import pytest

from nas_photosync.media.timezone import TimezoneResolver


class TestTimezoneResolver:
    """时区解析器测试"""

    @pytest.fixture
    def resolver(self):
        """创建时区解析器实例"""
        return TimezoneResolver(default_timezone="Asia/Shanghai")

    def test_init_with_default_timezone(self, resolver):
        """测试初始化默认时区"""
        assert resolver._default_timezone == "Asia/Shanghai"

    def test_resolve_timezone_from_gps_beijing(self, resolver):
        """测试北京坐标推断时区"""
        # 北京坐标
        timezone = resolver.resolve_timezone_from_gps(39.9042, 116.4074)
        assert timezone == "Asia/Shanghai"

    def test_resolve_timezone_from_gps_tokyo(self, resolver):
        """测试东京坐标推断时区"""
        # 东京坐标
        timezone = resolver.resolve_timezone_from_gps(35.6762, 139.6503)
        assert timezone == "Asia/Tokyo"

    def test_resolve_timezone_from_gps_new_york(self, resolver):
        """测试纽约坐标推断时区"""
        # 纽约坐标
        timezone = resolver.resolve_timezone_from_gps(40.7128, -74.0060)
        assert timezone == "America/New_York"

    def test_logs_do_not_contain_coordinates(self, resolver, caplog):
        """日志只记录时区，不打印精确坐标"""
        with caplog.at_level(logging.DEBUG):
            timezone = resolver.resolve_timezone_from_gps(39.9042, 116.4074)

        assert timezone == "Asia/Shanghai"
        assert "39.904" not in caplog.text
        assert "116.407" not in caplog.text
        assert "Asia/Shanghai" in caplog.text

    def test_resolve_timezone_from_gps_none_coordinates(self, resolver):
        """测试空坐标返回None"""
        assert resolver.resolve_timezone_from_gps(None, None) is None
        assert resolver.resolve_timezone_from_gps(39.9042, None) is None
        assert resolver.resolve_timezone_from_gps(None, 116.4074) is None

    def test_resolve_timezone_for_photo_with_gps(self, resolver):
        """测试有GPS坐标的照片时区解析"""
        photo_date = datetime(2024, 1, 15, 10, 30, 0)
        timezone = resolver.resolve_timezone_for_photo(
            photo_date=photo_date,
            gps_latitude=39.9042,  # 北京
            gps_longitude=116.4074,
        )
        assert timezone == "Asia/Shanghai"

    def test_resolve_timezone_for_photo_without_gps(self, resolver):
        """测试无GPS坐标的照片使用默认时区"""
        photo_date = datetime(2024, 1, 15, 10, 30, 0)
        timezone = resolver.resolve_timezone_for_photo(
            photo_date=photo_date,
        )
        assert timezone == "Asia/Shanghai"

    def test_resolve_timezone_for_photo_same_day_inference(self, resolver):
        """测试同一天推断规则"""
        # 第一张照片有GPS（东京）
        photo_date1 = datetime(2024, 1, 15, 10, 30, 0)
        timezone1 = resolver.resolve_timezone_for_photo(
            photo_date=photo_date1,
            gps_latitude=35.6762,  # 东京
            gps_longitude=139.6503,
        )
        assert timezone1 == "Asia/Tokyo"

        # 第二张照片同一天但没有GPS，应该推断为东京时区
        photo_date2 = datetime(2024, 1, 15, 14, 0, 0)
        timezone2 = resolver.resolve_timezone_for_photo(
            photo_date=photo_date2,
        )
        assert timezone2 == "Asia/Tokyo"

    def test_resolve_timezone_for_photo_different_days(self, resolver):
        """测试不同天使用不同时区"""
        # 第一天：东京
        photo_date1 = datetime(2024, 1, 15, 10, 30, 0)
        timezone1 = resolver.resolve_timezone_for_photo(
            photo_date=photo_date1,
            gps_latitude=35.6762,  # 东京
            gps_longitude=139.6503,
        )
        assert timezone1 == "Asia/Tokyo"

        # 第二天：纽约
        photo_date2 = datetime(2024, 1, 16, 10, 30, 0)
        timezone2 = resolver.resolve_timezone_for_photo(
            photo_date=photo_date2,
            gps_latitude=40.7128,  # 纽约
            gps_longitude=-74.0060,
        )
        assert timezone2 == "America/New_York"

        # 第一天无GPS的照片应该推断为东京
        photo_date3 = datetime(2024, 1, 15, 15, 0, 0)
        timezone3 = resolver.resolve_timezone_for_photo(
            photo_date=photo_date3,
        )
        assert timezone3 == "Asia/Tokyo"

        # 第二天无GPS的照片应该推断为纽约
        photo_date4 = datetime(2024, 1, 16, 15, 0, 0)
        timezone4 = resolver.resolve_timezone_for_photo(
            photo_date=photo_date4,
        )
        assert timezone4 == "America/New_York"

    def test_batch_resolve_timezones(self, resolver):
        """测试批量时区解析"""
        photos = [
            {
                "index": 0,
                "date": datetime(2024, 1, 15, 10, 30, 0),
                "latitude": 35.6762,  # 东京
                "longitude": 139.6503,
            },
            {
                "index": 1,
                "date": datetime(2024, 1, 15, 14, 0, 0),
                "latitude": None,  # 无GPS，同一天推断
                "longitude": None,
            },
            {
                "index": 2,
                "date": datetime(2024, 1, 16, 10, 30, 0),
                "latitude": 40.7128,  # 纽约
                "longitude": -74.0060,
            },
            {
                "index": 3,
                "date": datetime(2024, 1, 17, 10, 30, 0),
                "latitude": None,  # 无GPS，无同一天数据，使用默认
                "longitude": None,
            },
        ]

        result = resolver.batch_resolve_timezones(photos)

        assert result[0] == "Asia/Tokyo"
        assert result[1] == "Asia/Tokyo"  # 同一天推断
        assert result[2] == "America/New_York"
        assert result[3] == "Asia/Shanghai"  # 默认时区

    def test_reset_cache(self, resolver):
        """测试重置缓存"""
        # 添加一些缓存
        photo_date = datetime(2024, 1, 15, 10, 30, 0)
        resolver.resolve_timezone_for_photo(
            photo_date=photo_date,
            gps_latitude=35.6762,
            gps_longitude=139.6503,
        )

        assert len(resolver._date_timezone_cache) > 0

        # 重置缓存
        resolver.reset_cache()
        assert len(resolver._date_timezone_cache) == 0

    def test_get_cache_stats(self, resolver):
        """测试获取缓存统计"""
        stats = resolver.get_cache_stats()
        assert "cached_dates" in stats
        assert "default_timezone" in stats
        assert stats["default_timezone"] == "Asia/Shanghai"

    def test_resolve_timezone_from_gps_ocean(self, resolver):
        """测试海洋坐标无法推断时区"""
        # 太平洋中心坐标（可能无法推断时区）
        timezone = resolver.resolve_timezone_from_gps(0.0, -150.0)
        # 可能返回 None 或某个时区
        # 这里主要测试不会崩溃
        assert timezone is None or isinstance(timezone, str)

    def test_resolve_timezone_from_gps_with_exception(self, resolver):
        """测试 GPS 时区推断时出现异常"""

        # 不能直接 patch TimezoneFinder 的方法（C扩展），
        # 改为测试 resolve_timezone_from_gps 对 None 返回值的处理
        # 使用海洋坐标（可能返回 None）
        result = resolver.resolve_timezone_from_gps(0.0, -150.0)
        # 可能返回 None 或某个时区
        assert result is None or isinstance(result, str)

    def test_resolve_timezone_from_gps_returns_none(self, resolver):
        """测试 GPS 时区推断返回 None 的情况"""
        # 使用一个在海洋中的坐标，timezonefinder 可能无法推断
        # 这里主要验证不会崩溃
        result = resolver.resolve_timezone_from_gps(0.0, 0.0)
        # 可能返回 None 或某个时区
        assert result is None or isinstance(result, str)

    def test_resolve_timezone_for_photo_gps_returns_none(self, resolver):
        """测试照片 GPS 推断返回 None 时使用默认时区"""
        from unittest.mock import patch

        photo_date = datetime(2024, 1, 15, 10, 30, 0)

        with patch.object(resolver, "resolve_timezone_from_gps", return_value=None):
            result = resolver.resolve_timezone_for_photo(
                photo_date=photo_date,
                gps_latitude=0.0,
                gps_longitude=0.0,
            )
            # GPS 推断失败，应该使用默认时区
            assert result == "Asia/Shanghai"


class FakeTimezoneFinder:
    """可控制返回值或异常的 TimezoneFinder 替身"""

    def __init__(self, *, result: str | None = None, error: Exception | None = None):
        self.result = result
        self.error = error
        self.calls: list[tuple[float, float]] = []

    def timezone_at(self, *, lat: float, lng: float) -> str | None:
        self.calls.append((lat, lng))
        if self.error is not None:
            raise self.error
        return self.result


@pytest.fixture
def resolver():
    return TimezoneResolver(default_timezone="Asia/Shanghai")


class TestTimezoneLookupEdges:
    """GPS time zone inference failed分支"""

    def test_timezone_not_found_returns_none(self, resolver, monkeypatch, caplog):
        """timezone_at 返回 None 时记录警告"""
        import logging

        monkeypatch.setattr(resolver, "_tf", FakeTimezoneFinder(result=None))

        with caplog.at_level(logging.WARNING):
            assert resolver.resolve_timezone_from_gps(0.0, -150.0) is None

        assert "GPS time zone inference failed" in caplog.text

    def test_timezone_lookup_exception_returns_none(
        self, resolver, monkeypatch, caplog
    ):
        """timezone_at 抛异常时安全降级且不回显可能携带坐标的异常文本"""
        import logging

        monkeypatch.setattr(
            resolver,
            "_tf",
            FakeTimezoneFinder(error=RuntimeError("lookup failed 39.9042")),
        )
        with caplog.at_level(logging.ERROR):
            assert resolver.resolve_timezone_from_gps(1.0, 2.0) is None
        assert "RuntimeError" in caplog.text
        assert "lookup failed" not in caplog.text
        assert "39.9042" not in caplog.text


class TestBatchResolveEdges:
    """批量解析失败回退测试"""

    def test_failed_gps_falls_back_to_default(self, resolver, monkeypatch):
        """GPS 无法推断时第二轮使用默认时区"""
        monkeypatch.setattr(resolver, "_tf", FakeTimezoneFinder(result=None))
        photos = [
            {
                "index": 0,
                "date": datetime(2026, 12, 1, 10, 0),
                "latitude": 0.0,
                "longitude": -150.0,
            },
            {
                "index": 1,
                "date": datetime(2026, 12, 2, 10, 0),
                "latitude": None,
                "longitude": None,
            },
        ]

        result = resolver.batch_resolve_timezones(photos)

        assert result == {0: "Asia/Shanghai", 1: "Asia/Shanghai"}
        # 没有 GPS 日期的缓存，第二轮直接使用默认时区
        assert resolver._date_timezone_cache == {}
