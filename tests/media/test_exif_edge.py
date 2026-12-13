"""
EXIF 解析边缘情况测试
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from nas_photosync.media.exif import (
    parse_exif_datetime,
    read_exif_datetime,
    read_exif_datetime_from_tags,
    read_exif_info,
    read_gps_coordinates,
    read_gps_datetime,
)


class TestParseExifDatetimeEdge:
    """时间字符串解析边界"""

    def test_truncates_subsecond_suffix(self):
        """超过 19 位时截断到秒级再解析"""
        assert parse_exif_datetime("2026:12:01 17:12:30.123456") == datetime(
            2026, 12, 1, 17, 12, 30
        )

    def test_minute_precision_format(self):
        """支持不带秒的 EXIF 时间"""
        assert parse_exif_datetime("2026:12:01 17:12") == datetime(2026, 12, 1, 17, 12)


class TestReadExifInfoEdge:
    """文件读取边界测试"""

    def test_empty_file_returns_none(self, tmp_path):
        """空文件不会调用 exifread"""
        path = tmp_path / "empty.JPG"
        path.write_bytes(b"")

        with patch("nas_photosync.media.exif.exifread.process_file") as process:
            assert read_exif_info(path) is None
        process.assert_not_called()

    def test_process_file_exception_returns_none(self, tmp_path, caplog):
        """第三方解析异常被记录并降级"""
        import logging

        path = tmp_path / "bad.JPG"
        path.write_bytes(b"not-really-a-jpeg")

        with patch(
            "nas_photosync.media.exif.exifread.process_file",
            side_effect=ValueError("bad exif"),
        ):
            with caplog.at_level(logging.DEBUG):
                assert read_exif_info(path) is None

        assert "Failed to read EXIF" in caplog.text


class TestReadExifDatetime:
    """快速读取 EXIF 时间测试"""

    def test_returns_datetime_from_tags(self, tmp_path):
        """成功解析 DateTimeOriginal"""
        path = tmp_path / "a.JPG"
        path.write_bytes(b"data")
        tags = {
            "EXIF DateTimeOriginal": "2026:12:01 17:12:30",
            "Image Make": "NIKON",
        }

        with patch(
            "nas_photosync.media.exif.exifread.process_file",
            return_value=tags,
        ):
            assert read_exif_datetime(path) == datetime(2026, 12, 1, 17, 12, 30)

    def test_exception_returns_none(self, tmp_path, caplog):
        """读取失败时返回 None 并记录 debug 日志"""
        import logging

        path = tmp_path / "missing.JPG"

        with caplog.at_level(logging.DEBUG):
            assert read_exif_datetime(path) is None

        assert "Failed to read EXIF time quickly" in caplog.text

    def test_falls_back_to_next_tag_when_invalid(self):
        """首个标签无法解析时继续尝试后续标签"""
        tags = {
            "EXIF DateTimeOriginal": "invalid",
            "EXIF DateTimeDigitized": "2026-12-01 17:12:30",
        }

        assert read_exif_datetime_from_tags(tags) == datetime(2026, 12, 1, 17, 12, 30)


class TestGpsEdges:
    """GPS 数据异常处理测试"""

    def test_invalid_coordinate_structure_returns_none(self):
        """坐标结构不符合预期时返回 (None, None)"""
        tags = {
            "GPS GPSLatitude": object(),
            "GPS GPSLatitudeRef": "N",
        }
        assert read_gps_coordinates(tags) == (None, None)

    def test_invalid_gps_date_returns_none(self):
        """GPS 日期格式错误时返回 None"""
        tags = {
            "GPS GPSDate": "2026:13:01",
            "GPS GPSTimeStamp": MagicMock(
                values=[MagicMock(num=1, den=1), MagicMock(num=2, den=1)]
            ),
        }
        assert read_gps_datetime(tags) is None

    def test_valid_gps_datetime(self):
        """合法的 GPS 日期与时间戳返回 UTC 时间"""
        tags = {
            "GPS GPSDate": "2026:12:01",
            "GPS GPSTimeStamp": MagicMock(
                values=[
                    MagicMock(num=9, den=1),
                    MagicMock(num=12, den=1),
                    MagicMock(num=30, den=1),
                ]
            ),
        }

        assert read_gps_datetime(tags) == datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC)
