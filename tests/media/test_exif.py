"""
EXIF 解析测试
"""

from __future__ import annotations

from datetime import datetime

from nas_photosync.media.exif import (
    ExifInfo,
    parse_exif_datetime,
    read_exif_info,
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
        """读取照片 EXIF 失败时返回空元组"""
        assert read_photo_exif(tmp_path / "missing.JPG") == (None, None, None, None)

    def test_exif_info_complete(self):
        """厂商、型号和拍摄时间齐全时 complete 为真"""
        info = ExifInfo(
            make="NIKON",
            model="Z50",
            datetime_original=datetime(2026, 12, 1, 17, 12, 30),
        )
        assert info.complete is True
        assert ExifInfo(make="NIKON").complete is False
