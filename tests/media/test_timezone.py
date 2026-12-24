"""拍摄时间偏移解析测试"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from nas_photosync.core.capture import (
    OFFSET_SOURCE_DEFAULT,
    OFFSET_SOURCE_EXIF,
    OFFSET_SOURCE_GPS,
    OFFSET_SOURCE_SESSION,
    OFFSET_SOURCE_TIMEZONEFINDER,
    CaptureCandidate,
)
from nas_photosync.media import timezone as timezone_module
from nas_photosync.media.timezone import (
    CaptureTimeResolver,
    load_timezonefinder,
    timezonefinder_available,
)


def candidate(**overrides):
    """构造默认带显式偏移的候选条目"""
    values = {
        "local": datetime(2026, 7, 1, 12, 0, 0),
        "utc": None,
        "modification_time": datetime(2026, 7, 1, 12, 0, tzinfo=UTC).timestamp(),
        "time_source": "exif",
        "explicit_offset_minutes": 120,
    }
    values.update(overrides)
    return CaptureCandidate(**values)


class TestCaptureTimeResolver:
    """偏移来源优先级与时区转换"""

    def test_explicit_offset_is_used_first(self):
        """显式 EXIF 偏移优先级最高"""
        resolver = CaptureTimeResolver()
        result = resolver.resolve(candidate())
        assert result.captured_local == datetime(2026, 7, 1, 12, 0)
        assert result.captured_at_utc == datetime(2026, 7, 1, 10, 0, tzinfo=UTC)
        assert result.utc_offset_minutes == 120
        assert result.offset_source == OFFSET_SOURCE_EXIF

    def test_gps_clock_difference_infers_offset(self):
        """本地时间与 GPS UTC 时间之差可推导偏移"""
        resolver = CaptureTimeResolver()
        result = resolver.resolve(
            candidate(
                explicit_offset_minutes=None,
                gps_datetime=datetime(2026, 7, 1, 4, 0, tzinfo=UTC),
            )
        )
        assert result.utc_offset_minutes == 480
        assert result.offset_source == OFFSET_SOURCE_GPS

    @pytest.mark.parametrize(
        "gps_datetime",
        [
            datetime(2026, 7, 1, 4, 0, 30, tzinfo=UTC),
            datetime(2026, 6, 30, 16, 0, tzinfo=UTC),
        ],
    )
    def test_gps_clock_rejects_implausible_or_non_minute(self, gps_datetime):
        """GPS 时钟差舍入误差过大或超出范围时回退默认时区"""
        resolver = CaptureTimeResolver(default_timezone="UTC")
        result = resolver.resolve(
            candidate(
                explicit_offset_minutes=None,
                gps_datetime=gps_datetime,
            )
        )
        assert result.offset_source == OFFSET_SOURCE_DEFAULT

    def test_default_timezone_fallback_handles_dst(self):
        """无其他来源时按默认 IANA 时区在拍摄日期计算偏移"""
        resolver = CaptureTimeResolver(default_timezone="America/New_York")
        summer = resolver.resolve(
            candidate(
                local=datetime(2026, 7, 1, 12, 0),
                explicit_offset_minutes=None,
            )
        )
        winter = resolver.resolve(
            candidate(
                local=datetime(2026, 1, 1, 12, 0),
                explicit_offset_minutes=None,
            )
        )
        assert summer.utc_offset_minutes == -240
        assert winter.utc_offset_minutes == -300
        assert summer.offset_source == OFFSET_SOURCE_DEFAULT

    def test_utc_basis_builds_display_local_from_offset(self):
        """容器 UTC 时间按偏移派生用于命名的本地时间"""
        resolver = CaptureTimeResolver(default_timezone="Asia/Shanghai")
        result = resolver.resolve(
            candidate(
                local=None,
                utc=datetime(2026, 7, 1, 10, 0, tzinfo=UTC),
                time_source="container",
                explicit_offset_minutes=None,
            )
        )
        assert result.captured_at_utc == datetime(2026, 7, 1, 10, 0, tzinfo=UTC)
        assert result.captured_local == datetime(2026, 7, 1, 18, 0)
        assert result.utc_offset_minutes == 480

    def test_mtime_fallback_uses_epoch_absolute_time(self):
        """没有文件时间时使用 mtime 的 UTC 绝对时刻"""
        moment = datetime(2026, 7, 1, 10, 0, tzinfo=UTC)
        resolver = CaptureTimeResolver(default_timezone="UTC")
        result = resolver.resolve(
            candidate(
                local=None,
                utc=None,
                modification_time=moment.timestamp(),
                time_source="mtime",
                explicit_offset_minutes=None,
            )
        )
        assert result.captured_at_utc == moment
        assert result.captured_local == datetime(2026, 7, 1, 10, 0)

    def test_gps_clock_offset_helper_edge_cases(self):
        """GPS 时钟差辅助函数覆盖无数据与边界偏移"""
        local = datetime(2026, 7, 1, 12, 0)
        assert CaptureTimeResolver._gps_clock_offset(local, None) is None
        assert (
            CaptureTimeResolver._gps_clock_offset(
                local, datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
            )
            == 0
        )

    def test_offset_distribution_logged_without_coordinates(self, caplog):
        """批量解析日志只包含偏移分布，不输出坐标"""
        resolver = CaptureTimeResolver()
        with caplog.at_level(logging.INFO):
            resolver.resolve_batch(
                [
                    candidate(
                        gps_latitude=39.9042,
                        gps_longitude=116.4074,
                    )
                ]
            )
        assert "UTC offset distribution" in caplog.text
        assert "39.904" not in caplog.text


class TestSessionPropagation:
    """同相机、相邻会话的偏移传播"""

    def test_session_propagates_forward_and_backward(self):
        """没有直接来源的相邻照片可从可靠锚点继承偏移"""
        resolver = CaptureTimeResolver(default_timezone="UTC")
        anchor = candidate(
            local=datetime(2026, 7, 1, 12, 0),
            explicit_offset_minutes=120,
            camera_key="cam",
        )
        after = candidate(
            local=datetime(2026, 7, 1, 13, 0),
            explicit_offset_minutes=None,
            camera_key="cam",
        )
        before = candidate(
            local=datetime(2026, 7, 1, 11, 0),
            explicit_offset_minutes=None,
            camera_key="cam",
        )
        results = resolver.resolve_batch([before, anchor, after])
        assert [item.utc_offset_minutes for item in results] == [120, 120, 120]
        assert results[0].offset_source == OFFSET_SOURCE_SESSION
        assert results[2].offset_source == OFFSET_SOURCE_SESSION

    def test_session_requires_known_camera_key(self):
        """缺少相机标识的条目（如视频）不继承也不提供会话偏移"""
        resolver = CaptureTimeResolver(
            default_timezone="Asia/Shanghai", session_gap_hours=12
        )
        anchor = candidate(
            local=None,
            utc=datetime(2026, 7, 1, 12, 0, tzinfo=UTC),
            time_source="container",
            explicit_offset_minutes=None,
            camera_key=None,
        )
        no_camera_photo = candidate(
            local=datetime(2026, 7, 1, 12, 5),
            explicit_offset_minutes=None,
            camera_key=None,
        )
        keyed_photo = candidate(
            local=datetime(2026, 7, 1, 12, 10),
            explicit_offset_minutes=120,
            camera_key="cam",
        )
        results = resolver.resolve_batch([anchor, no_camera_photo, keyed_photo])
        assert results[0].offset_source == OFFSET_SOURCE_DEFAULT
        assert results[0].utc_offset_minutes == 480
        assert results[0].captured_local == datetime(2026, 7, 1, 20, 0)
        assert results[1].offset_source == OFFSET_SOURCE_DEFAULT
        assert results[1].utc_offset_minutes == 480
        assert results[2].offset_source == OFFSET_SOURCE_EXIF
        assert results[2].utc_offset_minutes == 120

    def test_session_does_not_cross_gap_or_mtime(self):
        """超出会话间隔或 mtime 时间不继承偏移"""
        resolver = CaptureTimeResolver(default_timezone="UTC", session_gap_hours=1)
        anchor = candidate(
            local=datetime(2026, 7, 1, 12, 0),
            explicit_offset_minutes=120,
            camera_key="cam",
        )
        far = candidate(
            local=datetime(2026, 7, 1, 15, 0),
            explicit_offset_minutes=None,
            camera_key="cam",
        )
        mtime_item = candidate(
            local=None,
            utc=None,
            modification_time=datetime(2026, 7, 1, 12, 1, tzinfo=UTC).timestamp(),
            time_source="mtime",
            explicit_offset_minutes=None,
            camera_key="cam",
        )
        results = resolver.resolve_batch([anchor, far, mtime_item])
        assert results[1].offset_source == OFFSET_SOURCE_DEFAULT
        assert results[2].offset_source == OFFSET_SOURCE_DEFAULT


class TestOptionalTimezoneFinder:
    """可选 Timezone Finder 的延迟加载与异常回退"""

    def test_available_helpers_follow_import(self, monkeypatch):
        """可用性检查跟随可选模块导入结果"""
        monkeypatch.setattr(timezone_module, "load_timezonefinder", lambda: object())
        assert timezonefinder_available() is True
        monkeypatch.setattr(timezone_module, "load_timezonefinder", lambda: None)
        assert timezonefinder_available() is False
        assert callable(load_timezonefinder)

    def test_timezonefinder_offset_used_for_local_and_utc(self, monkeypatch):
        """安装扩展时用返回区域换算拍摄时刻偏移"""

        class FakeFinder:
            """固定返回纽约时区的测试替身"""

            def timezone_at(self, *, lat, lng):
                """忽略坐标返回固定时区"""
                return "America/New_York"

        monkeypatch.setattr(
            timezone_module,
            "load_timezonefinder",
            lambda: SimpleNamespace(TimezoneFinder=FakeFinder),
        )
        resolver = CaptureTimeResolver(default_timezone="UTC")
        local_result = resolver.resolve(
            candidate(
                local=datetime(2026, 7, 1, 12, 0),
                explicit_offset_minutes=None,
                gps_latitude=40.7,
                gps_longitude=-74.0,
            )
        )
        utc_result = resolver.resolve(
            candidate(
                local=None,
                utc=datetime(2026, 7, 1, 12, 0, tzinfo=UTC),
                time_source="container",
                explicit_offset_minutes=None,
                gps_latitude=40.7,
                gps_longitude=-74.0,
            )
        )
        assert local_result.utc_offset_minutes == -240
        assert local_result.offset_source == OFFSET_SOURCE_TIMEZONEFINDER
        assert utc_result.utc_offset_minutes == -240

    def test_lookup_failures_and_bad_zone_fall_back(self, monkeypatch, caplog):
        """查询异常、空结果和非法区域名都安全回退"""

        class RaisingFinder:
            """每次查询都抛错的测试替身"""

            def timezone_at(self, *, lat, lng):
                """抛出带坐标文本的异常以验证日志脱敏"""
                raise RuntimeError("39.9042,116.4074")

        monkeypatch.setattr(
            timezone_module,
            "load_timezonefinder",
            lambda: SimpleNamespace(TimezoneFinder=RaisingFinder),
        )
        resolver = CaptureTimeResolver(default_timezone="UTC")
        with caplog.at_level(logging.WARNING):
            result = resolver.resolve(
                candidate(
                    explicit_offset_minutes=None,
                    gps_latitude=39.9042,
                    gps_longitude=116.4074,
                )
            )
        assert result.offset_source == OFFSET_SOURCE_DEFAULT
        assert "39.904" not in caplog.text

        class EmptyFinder:
            """始终返回空结果的测试替身"""

            def timezone_at(self, *, lat, lng):
                """模拟海洋区域"""
                return None

        monkeypatch.setattr(
            timezone_module,
            "load_timezonefinder",
            lambda: SimpleNamespace(TimezoneFinder=EmptyFinder),
        )
        resolver = CaptureTimeResolver(default_timezone="UTC")
        result = resolver.resolve(
            candidate(
                explicit_offset_minutes=None, gps_latitude=0.0, gps_longitude=-150.0
            )
        )
        assert result.offset_source == OFFSET_SOURCE_DEFAULT

        class BadZoneFinder:
            """返回不存在的区域名"""

            def timezone_at(self, *, lat, lng):
                """返回非法区域名"""
                return "Not/AZone"

        monkeypatch.setattr(
            timezone_module,
            "load_timezonefinder",
            lambda: SimpleNamespace(TimezoneFinder=BadZoneFinder),
        )
        resolver = CaptureTimeResolver(default_timezone="UTC")
        with caplog.at_level(logging.WARNING):
            result = resolver.resolve(
                candidate(
                    explicit_offset_minutes=None, gps_latitude=1.0, gps_longitude=2.0
                )
            )
        assert result.offset_source == OFFSET_SOURCE_DEFAULT
        assert "Not/AZone" in caplog.text

    def test_missing_extra_and_init_failure_fall_back(self, monkeypatch, caplog):
        """扩展缺失或初始化失败时继续使用后备来源"""
        monkeypatch.setattr(timezone_module, "load_timezonefinder", lambda: None)
        resolver = CaptureTimeResolver(default_timezone="UTC")
        with caplog.at_level(logging.DEBUG):
            result = resolver.resolve(
                candidate(
                    explicit_offset_minutes=None, gps_latitude=1.0, gps_longitude=2.0
                )
            )
        assert result.offset_source == OFFSET_SOURCE_DEFAULT
        assert "not installed" in caplog.text

        def raising_loader():
            """返回每次实例化都失败的模块替身"""
            return SimpleNamespace(
                TimezoneFinder=lambda: (_ for _ in ()).throw(RuntimeError("init"))
            )

        monkeypatch.setattr(timezone_module, "load_timezonefinder", raising_loader)
        resolver = CaptureTimeResolver(default_timezone="UTC")
        with caplog.at_level(logging.WARNING):
            result = resolver.resolve(
                candidate(
                    explicit_offset_minutes=None, gps_latitude=1.0, gps_longitude=2.0
                )
            )
        assert result.offset_source == OFFSET_SOURCE_DEFAULT
        assert "Failed to initialise" in caplog.text


def test_session_reverse_propagation_skips_gap_outside_window():
    """反向传播不会跨越超过会话窗口的时间间隔"""
    resolver = CaptureTimeResolver(default_timezone="UTC", session_gap_hours=1)
    anchor = candidate(local=datetime(2026, 7, 1, 12, 0), explicit_offset_minutes=120)
    earlier = candidate(
        local=datetime(2026, 7, 1, 9, 0),
        explicit_offset_minutes=None,
    )
    results = resolver.resolve_batch([earlier, anchor])
    assert results[0].offset_source == OFFSET_SOURCE_DEFAULT
