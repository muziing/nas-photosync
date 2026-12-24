"""EXIF 解析测试"""

from __future__ import annotations

import io
import logging
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from nas_photosync.media import exif as exif_module
from nas_photosync.media.exif import (
    ExifInfo,
    PhotoExif,
    convert_gps_coordinate,
    parse_exif_datetime,
    parse_utc_offset,
    read_exif_datetime,
    read_exif_datetime_from_tags,
    read_exif_info,
    read_gps_coordinates,
    read_gps_datetime,
    read_photo_exif,
)


class TestParseExifDatetime:
    """EXIF 时间格式解析测试"""

    def test_standard_format(self):
        """标准 EXIF 时间格式"""
        assert parse_exif_datetime("2026:12:01 17:12:30") == datetime(
            2026, 12, 1, 17, 12, 30
        )

    def test_alternative_format(self):
        """带连字符的备选格式"""
        assert parse_exif_datetime("2026-12-01 17:12:30") == datetime(
            2026, 12, 1, 17, 12, 30
        )

    def test_invalid_returns_none(self):
        """无法解析时返回 None"""
        assert parse_exif_datetime("invalid") is None


class TestReadExif:
    """EXIF 文件读取测试"""

    def test_missing_file_returns_none(self, tmp_path):
        """文件不存在时返回 None"""
        assert read_exif_info(tmp_path / "missing.JPG") is None

    def test_missing_file_returns_empty_tuple(self, tmp_path):
        """读取照片 EXIF 失败时返回空摘要"""
        assert read_photo_exif(tmp_path / "missing.JPG") == PhotoExif()

    def test_exif_info_complete(self):
        """厂商、型号和拍摄时间齐全时 complete 为真"""
        info = ExifInfo(
            make="NIKON",
            model="Z50",
            datetime_original=datetime(2026, 12, 1, 17, 12, 30),
        )
        assert info.complete is True
        assert ExifInfo(make="NIKON").complete is False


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
        assert "ValueError" in caplog.text
        assert "bad exif" not in caplog.text


class TestBoundedExifPaths:
    """所有 EXIF 路径统一使用有界 BytesIO 与关闭缩略图"""

    def test_all_paths_read_bounded_header_into_bytesio(self, tmp_path, monkeypatch):
        """固定上限截断文件头，传入 BytesIO 且显式 extract_thumbnail=False"""
        path = tmp_path / "a.JPG"
        path.write_bytes(b"0123456789")
        monkeypatch.setattr(exif_module, "MAX_EXIF_BYTES", 4)
        seen: list[tuple[object, bytes, dict[str, object]]] = []

        def fake_process(handle, **kwargs):
            """记录解析器收到的对象、内容和参数"""
            assert isinstance(handle, io.BytesIO)
            data = handle.read()
            seen.append((handle, data, kwargs))
            return {
                "Image Make": "NIKON",
                "Image Model": "Z50",
                "EXIF DateTimeOriginal": "2026:12:01 17:12:30",
            }

        monkeypatch.setattr(exif_module.exifread, "process_file", fake_process)
        info = read_exif_info(path)
        dt = read_exif_datetime(path)
        photo = read_photo_exif(path)
        assert info is not None and info.make == "NIKON"
        assert dt == datetime(2026, 12, 1, 17, 12, 30)
        assert photo.datetime_original == datetime(2026, 12, 1, 17, 12, 30)
        assert len(seen) == 3
        for _handle, data, kwargs in seen:
            assert data == b"0123"
            assert kwargs == {"details": False, "extract_thumbnail": False}

    def test_empty_file_paths_return_none_and_parse_errors_degrade(
        self, tmp_path, caplog
    ):
        """空文件与解析异常在拍摄时间/GPS 路径安全降级并记录英文日志"""
        empty = tmp_path / "empty.JPG"
        empty.write_bytes(b"")
        assert read_exif_datetime(empty) is None
        assert read_photo_exif(empty) == PhotoExif()

        bad = tmp_path / "bad.JPG"
        bad.write_bytes(b"not-exif")
        with patch(
            "nas_photosync.media.exif.exifread.process_file",
            side_effect=ValueError("bad exif"),
        ):
            with caplog.at_level(logging.WARNING):
                assert read_photo_exif(bad) == PhotoExif()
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

    def test_gps_exception_text_never_logged(self, caplog):
        """GPS 解析异常只记录异常类型，不回显可能的坐标或敏感内容"""
        import logging

        class Exploding:
            """访问属性时抛出携带敏感文本的异常"""

            def __init__(self, error: str) -> None:
                self._error = error

            def _fail(self) -> None:
                raise RuntimeError(self._error)

            @property
            def num(self):
                """模拟损坏的 EXIF 分数对象"""
                self._fail()

            @property
            def values(self):
                """模拟损坏的 EXIF 标签结构"""
                self._fail()

        with caplog.at_level(logging.WARNING):
            assert convert_gps_coordinate([Exploding("39.9042")] * 3, "N") is None
            assert read_gps_coordinates(
                {
                    "GPS GPSLatitude": Exploding("39.9042"),
                    "GPS GPSLatitudeRef": "N",
                }
            ) == (None, None)
            assert (
                read_gps_datetime(
                    {
                        "GPS GPSDate": "2026:12:01",
                        "GPS GPSTimeStamp": Exploding("116.4074"),
                    }
                )
                is None
            )

        assert "RuntimeError" in caplog.text
        assert "39.9042" not in caplog.text
        assert "116.4074" not in caplog.text


class TestOffsetTimeTags:
    """EXIF 显式 UTC 偏移解析"""

    def test_parse_utc_offset_valid_and_invalid(self):
        assert parse_utc_offset("+08:00") == 480
        assert parse_utc_offset("-05:30") == -330
        assert parse_utc_offset("Z") == 0
        assert parse_utc_offset("+14:00") == 840
        assert parse_utc_offset("-12:00") == -720
        for value in ("", "UTC", "+8:00", "+08:60", "+99:00", "-15:00"):
            assert parse_utc_offset(value) is None

    def test_matching_offset_is_selected_with_time_tag(self):
        from nas_photosync.media.exif import read_exif_datetime_with_offset

        tags = {
            "EXIF DateTimeOriginal": "2026:12:01 17:12:30",
            "EXIF OffsetTimeOriginal": "+08:00",
            "EXIF OffsetTime": "+01:00",
        }
        assert read_exif_datetime_with_offset(tags) == (
            datetime(2026, 12, 1, 17, 12, 30),
            480,
        )
        fallback = {
            "EXIF DateTimeOriginal": "invalid",
            "EXIF DateTimeDigitized": "2026-12-01 17:12:30",
        }
        assert read_exif_datetime_with_offset(fallback) == (
            datetime(2026, 12, 1, 17, 12, 30),
            None,
        )
        assert read_exif_datetime_with_offset({}) == (None, None)

    def test_photo_exif_includes_offset_and_camera_key(self, tmp_path):
        path = tmp_path / "a.JPG"
        path.write_bytes(b"data")
        tags = {
            "Image Make": "NIKON",
            "Image Model": "Z50",
            "EXIF BodySerialNumber": "123",
            "EXIF DateTimeOriginal": "2026:12:01 17:12:30",
            "EXIF OffsetTimeOriginal": "+08:00",
        }
        with patch("nas_photosync.media.exif.exifread.process_file", return_value=tags):
            info = read_photo_exif(path)
        assert info.utc_offset_minutes == 480
        assert info.camera_key == "NIKON|Z50|123"
