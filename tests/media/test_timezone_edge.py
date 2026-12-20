"""
时区解析边缘情况测试
"""

from __future__ import annotations

from datetime import datetime

import pytest

from nas_photosync.media.timezone import TimezoneResolver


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
