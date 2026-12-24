"""文件扫描模块测试"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.media.scanner as scanner_module
from nas_photosync.core.photo import PhotoFile
from nas_photosync.media.exif import PhotoExif
from nas_photosync.media.scanner import PhotoScanner


class TestPhotoScanner:
    """照片扫描器测试"""

    @pytest.fixture
    def scanner(self):
        """创建扫描器实例"""
        return PhotoScanner()

    @pytest.fixture
    def sample_photos(self, tmp_path):
        """创建示例照片文件"""
        dcim_dir = tmp_path / "DCIM" / "100NZ502"
        dcim_dir.mkdir(parents=True)

        # 创建示例照片
        photos = []
        for i in range(5):
            photo_path = dcim_dir / f"DSC_{i:04d}.JPG"
            photo_path.write_bytes(b"fake_photo_data_" * 100)
            photos.append(photo_path)

        return tmp_path, photos

    def test_scan_directory(self, scanner, sample_photos):
        """测试扫描目录"""
        mount_point, expected_photos = sample_photos

        # 扫描目录
        photos = scanner.scan_directory(mount_point)

        # 验证找到的照片数量
        assert len(photos) == 5

        # 验证照片信息
        for photo in photos:
            assert isinstance(photo, PhotoFile)
            assert photo.path.exists()
            assert photo.filename.startswith("DSC_")
            assert photo.filename.endswith(".JPG")
            assert photo.size > 0
            assert photo.modification_time > 0

    def test_scan_empty_directory(self, scanner, tmp_path):
        """测试扫描空目录"""
        photos = scanner.scan_directory(tmp_path)
        assert len(photos) == 0

    def test_scan_ignores_unknown_extensions(self, tmp_path):
        """只扫描 JPG/RAW，忽略其他扩展名"""
        (tmp_path / "IMG_0001.JPG").write_bytes(b"data")
        (tmp_path / "DSC_0001.CR2").write_bytes(b"data")
        (tmp_path / "notes.txt").write_text("not a photo", encoding="utf-8")
        (tmp_path / "thumb.png").write_bytes(b"png")

        photos = PhotoScanner().scan_directory(tmp_path)

        assert [item.filename for item in photos] == ["DSC_0001.CR2", "IMG_0001.JPG"]

    def test_scan_warns_about_unknown_files(self, tmp_path, caplog):
        """未知扩展名文件汇总告警，视频与辅助文件按各自规则处理"""
        dcim = tmp_path / "DCIM" / "100CANON"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.JPG").write_bytes(b"jpg")
        (dcim / "CLIP_0001.MOV").write_bytes(b"video")
        (dcim / "notes.txt").write_text("note", encoding="utf-8")
        (dcim / "M01.DAT").write_bytes(b"aux")

        with caplog.at_level("WARNING"):
            photos = PhotoScanner().scan_directory(tmp_path)

        assert [item.filename for item in photos] == [
            "CLIP_0001.MOV",
            "DSC_0001.JPG",
        ]
        assert "Ignored 1 unsupported file(s)" in caplog.text
        assert ".txt x1" in caplog.text
        assert ".mov" not in caplog.text
        assert ".dat" not in caplog.text

    def test_scan_raw_files_by_default(self, tmp_path):
        """默认扫描 JPG + RAW"""
        dcim = tmp_path / "DCIM" / "100NZ502"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.JPG").write_bytes(b"jpg")
        (dcim / "DSC_0001.NEF").write_bytes(b"raw")

        photos = PhotoScanner().scan_directory(tmp_path)
        assert [item.filename for item in photos] == ["DSC_0001.JPG", "DSC_0001.NEF"]

    def test_scan_is_case_insensitive(self, tmp_path):
        dcim = tmp_path / "DCIM" / "100NZ502"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.jpg").write_bytes(b"jpg")

        photos = PhotoScanner().scan_directory(tmp_path)
        assert len(photos) == 1

    def test_scan_skips_junk_directories(self, tmp_path):
        dcim = tmp_path / "DCIM"
        dcim.mkdir()
        junk = dcim / "System Volume Information"
        junk.mkdir()
        (junk / "DSC_0001.JPG").write_bytes(b"junk")
        (dcim / "keep.JPG").write_bytes(b"keep")

        photos = PhotoScanner().scan_directory(tmp_path)
        assert [item.filename for item in photos] == ["keep.JPG"]

    def test_scan_zero_byte_file_is_ignored(self, tmp_path):
        dcim = tmp_path / "DCIM"
        dcim.mkdir()
        (dcim / "DSC_0001.JPG").write_bytes(b"")

        assert PhotoScanner().scan_directory(tmp_path) == []

    def test_calculate_sha256(self, scanner, tmp_path):
        """测试SHA-256计算"""
        # 创建测试文件
        test_file = tmp_path / "test.jpg"
        test_content = b"test_content_for_sha256"
        test_file.write_bytes(test_content)

        # 计算SHA-256
        content_hash = scanner.calculate_sha256(test_file)

        # 验证SHA-256格式
        assert len(content_hash) == 64
        assert all(c in "0123456789abcdef" for c in content_hash)

        # 验证相同内容产生相同哈希
        content_hash2 = scanner.calculate_sha256(test_file)
        assert content_hash == content_hash2

    def test_calculate_sha256_different_content(self, scanner, tmp_path):
        """测试不同内容产生不同SHA-256"""
        file1 = tmp_path / "file1.jpg"
        file2 = tmp_path / "file2.jpg"

        file1.write_bytes(b"content1")
        file2.write_bytes(b"content2")

        hash1 = scanner.calculate_sha256(file1)
        hash2 = scanner.calculate_sha256(file2)

        assert hash1 != hash2

    def test_calculate_hashes(self, scanner, sample_photos):
        """测试批量计算哈希"""
        mount_point, _ = sample_photos

        # 扫描照片
        photos = scanner.scan_directory(mount_point)

        # 计算哈希
        photos_with_hash = scanner.calculate_hashes(photos)

        # 验证所有照片都有哈希值
        for photo in photos_with_hash:
            assert photo.content_hash is not None
            assert len(photo.content_hash) == 64

    def test_scan_nested_directories(self, scanner, tmp_path):
        """测试扫描嵌套目录"""
        # 创建多层目录结构
        for i in range(3):
            dcim_dir = tmp_path / "DCIM" / f"{100 + i}NZ502"
            dcim_dir.mkdir(parents=True)

            # 在每个目录创建照片
            for j in range(2):
                photo_path = dcim_dir / f"DSC_{i * 10 + j:04d}.JPG"
                photo_path.write_bytes(b"photo_data")

        # 扫描
        photos = scanner.scan_directory(tmp_path)

        # 应该找到所有照片
        assert len(photos) == 6

    def test_read_exif_datetime_no_exif(self, scanner, tmp_path):
        """测试读取EXIF时间 - 无EXIF数据的情况"""
        # 创建一个没有EXIF数据的假照片文件
        test_file = tmp_path / "DSC_0001.JPG"
        test_file.write_bytes(b"fake_photo_data")

        # 读取EXIF信息
        info = scanner._read_exif_info(test_file)

        # 应该返回空摘要
        assert info == PhotoExif()

    def test_parse_exif_datetime_standard_format(self, scanner):
        """测试解析EXIF时间字符串 - 标准格式"""
        # 标准EXIF格式: YYYY:MM:DD HH:MM:SS
        dt = scanner._parse_exif_datetime("2024:01:15 10:30:01")

        assert dt is not None
        assert dt.year == 2024
        assert dt.month == 1
        assert dt.day == 15
        assert dt.hour == 10
        assert dt.minute == 30
        assert dt.second == 1

    def test_parse_exif_datetime_alternative_format(self, scanner):
        """测试解析EXIF时间字符串 - 备选格式"""
        # 备选格式: YYYY-MM-DD HH:MM:SS
        dt = scanner._parse_exif_datetime("2024-01-15 10:30:01")

        assert dt is not None
        assert dt.year == 2024
        assert dt.month == 1
        assert dt.day == 15

    def test_parse_exif_datetime_invalid(self, scanner):
        """测试解析EXIF时间字符串 - 无效格式"""
        # 无效格式
        dt = scanner._parse_exif_datetime("invalid_date")
        assert dt is None

        dt = scanner._parse_exif_datetime("2024/01/15")
        assert dt is None

    def test_scan_directory_exif_fallback(self, scanner, tmp_path):
        """测试扫描目录时EXIF回退到文件修改时间"""
        # 创建假照片文件（无EXIF数据）
        photo_path = tmp_path / "DSC_0001.JPG"
        photo_path.write_bytes(b"fake_photo_data")

        # 扫描目录
        photos = scanner.scan_directory(tmp_path)

        # 应该找到照片
        assert len(photos) == 1
        photo = photos[0]

        # EXIF时间应该为None（因为假照片没有EXIF）
        assert photo.capture_local is None

        # 但文件修改时间应该有值
        assert photo.modification_time > 0


class TestReadExifFromPhotos:
    """批量读取 EXIF 信息测试"""

    @pytest.fixture
    def scanner(self):
        """创建扫描器实例"""
        return PhotoScanner()

    def test_read_exif_from_photos_basic(self, scanner, tmp_path):
        """测试批量读取 EXIF 信息（无 EXIF 的假文件）"""
        # 创建假照片文件
        photos = []
        for i in range(3):
            photo_path = tmp_path / f"DSC_{i:04d}.JPG"
            photo_path.write_bytes(b"fake_photo_data")
            photos.append(
                PhotoFile(
                    path=photo_path,
                    filename=f"DSC_{i:04d}.JPG",
                    size=100,
                    modification_time=1000.0 + i,
                )
            )

        result = scanner.read_exif_from_photos(photos)

        assert len(result) == 3
        for photo in result:
            # 假文件没有 EXIF，所有字段应为 None
            assert photo.capture_local is None
            assert photo.gps_latitude is None
            assert photo.gps_longitude is None
            assert photo.gps_datetime is None

    def test_read_exif_from_photos_with_mock(self, scanner, tmp_path):
        """测试批量读取 EXIF 信息（使用 mock 模拟 EXIF 数据）"""
        photo_path = tmp_path / "DSC_0001.JPG"
        photo_path.write_bytes(b"fake_photo_data")

        photos = [
            PhotoFile(
                path=photo_path,
                filename="DSC_0001.JPG",
                size=100,
                modification_time=1000.0,
            )
        ]

        # Mock _read_exif_info 返回模拟数据
        mock_datetime = datetime(2024, 6, 15, 14, 30, 0)
        with patch.object(
            scanner,
            "_read_exif_info",
            return_value=PhotoExif(
                datetime_original=mock_datetime,
                gps_latitude=39.9042,
                gps_longitude=116.4074,
            ),
        ):
            result = scanner.read_exif_from_photos(photos)

        assert result[0].capture_local == mock_datetime
        assert result[0].gps_latitude == 39.9042
        assert result[0].gps_longitude == 116.4074

    def test_read_exif_from_photos_with_exception(self, scanner, tmp_path):
        """测试批量读取 EXIF 信息时异常处理"""
        photo_path = tmp_path / "DSC_0001.JPG"
        photo_path.write_bytes(b"fake_photo_data")

        photos = [
            PhotoFile(
                path=photo_path,
                filename="DSC_0001.JPG",
                size=100,
                modification_time=1000.0,
            )
        ]

        # Mock _read_exif_info 抛出异常
        with patch.object(
            scanner, "_read_exif_info", side_effect=Exception("read error")
        ):
            result = scanner.read_exif_from_photos(photos)

        # 异常应该被捕获，照片仍返回但 EXIF 为 None
        assert len(result) == 1
        assert result[0].capture_local is None


class TestReadExifInfo:
    """EXIF 信息读取测试"""

    @pytest.fixture
    def scanner(self):
        """创建扫描器实例"""
        return PhotoScanner()

    def test_read_exif_info_with_file_error(self, scanner, tmp_path):
        """测试读取不存在的文件的 EXIF"""
        nonexistent = tmp_path / "nonexistent.JPG"
        info = scanner._read_exif_info(nonexistent)

        assert info == PhotoExif()

    def test_read_exif_datetime_from_tags_original(self, scanner):
        """测试从 EXIF 标签读取 DateTimeOriginal"""
        mock_tag = MagicMock()
        mock_tag.__str__ = lambda self: "2024:06:15 14:30:00"
        tags = {"EXIF DateTimeOriginal": mock_tag}

        result = scanner._read_exif_datetime_from_tags(tags)
        assert result is not None
        assert result.year == 2024
        assert result.month == 6
        assert result.day == 15

    def test_read_exif_datetime_from_tags_digitized(self, scanner):
        """测试从 EXIF 标签读取 DateTimeDigitized（回退）"""
        mock_tag = MagicMock()
        mock_tag.__str__ = lambda self: "2024:06:15 14:30:00"
        tags = {"EXIF DateTimeDigitized": mock_tag}

        result = scanner._read_exif_datetime_from_tags(tags)
        assert result is not None
        assert result.year == 2024

    def test_read_exif_datetime_from_tags_image_datetime(self, scanner):
        """测试从 EXIF 标签读取 Image DateTime（最终回退）"""
        mock_tag = MagicMock()
        mock_tag.__str__ = lambda self: "2024:06:15 14:30:00"
        tags = {"Image DateTime": mock_tag}

        result = scanner._read_exif_datetime_from_tags(tags)
        assert result is not None

    def test_read_exif_datetime_from_tags_no_time(self, scanner):
        """测试没有时间的 EXIF 标签"""
        tags = {"SomeOtherTag": "value"}
        result = scanner._read_exif_datetime_from_tags(tags)
        assert result is None

    def test_read_exif_datetime_priority(self, scanner):
        """测试 EXIF 时间标签优先级"""
        original_tag = MagicMock()
        original_tag.__str__ = lambda self: "2024:01:01 10:00:00"
        digitized_tag = MagicMock()
        digitized_tag.__str__ = lambda self: "2024:02:02 10:00:00"
        image_tag = MagicMock()
        image_tag.__str__ = lambda self: "2024:03:03 10:00:00"

        tags = {
            "EXIF DateTimeOriginal": original_tag,
            "EXIF DateTimeDigitized": digitized_tag,
            "Image DateTime": image_tag,
        }

        result = scanner._read_exif_datetime_from_tags(tags)
        # 应该使用 DateTimeOriginal
        assert result.month == 1


class TestGPSCoordinates:
    """GPS 坐标读取和转换测试"""

    @pytest.fixture
    def scanner(self):
        """创建扫描器实例"""
        return PhotoScanner()

    def test_read_gps_coordinates_full(self, scanner):
        """测试读取完整 GPS 坐标"""

        # 模拟 EXIF GPS 标签 - 使用具有 .num 和 .den 属性的对象
        def make_frac(num, den):
            obj = MagicMock()
            obj.num = num
            obj.den = den
            return obj

        lat_tag = MagicMock()
        lat_tag.values = [
            make_frac(39, 1),  # 39度
            make_frac(54, 1),  # 54分
            make_frac(1512, 100),  # 15.12秒
        ]
        lat_ref_tag = MagicMock()
        lat_ref_tag.__str__ = lambda self: "N"

        lon_tag = MagicMock()
        lon_tag.values = [
            make_frac(116, 1),  # 116度
            make_frac(23, 1),  # 23分
            make_frac(1800, 100),  # 18.00秒
        ]
        lon_ref_tag = MagicMock()
        lon_ref_tag.__str__ = lambda self: "E"

        tags = {
            "GPS GPSLatitude": lat_tag,
            "GPS GPSLatitudeRef": lat_ref_tag,
            "GPS GPSLongitude": lon_tag,
            "GPS GPSLongitudeRef": lon_ref_tag,
        }

        lat, lon = scanner._read_gps_coordinates(tags)
        assert lat is not None
        assert lon is not None
        assert abs(lat - 39.9042) < 0.01
        assert abs(lon - 116.3883) < 0.01

    def test_read_gps_coordinates_no_gps(self, scanner):
        """测试没有 GPS 信息的 EXIF"""
        tags = {"SomeOtherTag": "value"}
        lat, lon = scanner._read_gps_coordinates(tags)
        assert lat is None
        assert lon is None

    def test_read_gps_coordinates_south_west(self, scanner):
        """测试南半球和西半球的 GPS 坐标"""

        def make_frac(num, den):
            obj = MagicMock()
            obj.num = num
            obj.den = den
            return obj

        lat_tag = MagicMock()
        lat_tag.values = [
            make_frac(33, 1),
            make_frac(51, 1),
            make_frac(5400, 100),
        ]
        lat_ref_tag = MagicMock()
        lat_ref_tag.__str__ = lambda self: "S"

        lon_tag = MagicMock()
        lon_tag.values = [
            make_frac(151, 1),
            make_frac(12, 1),
            make_frac(3600, 100),
        ]
        lon_ref_tag = MagicMock()
        lon_ref_tag.__str__ = lambda self: "W"

        tags = {
            "GPS GPSLatitude": lat_tag,
            "GPS GPSLatitudeRef": lat_ref_tag,
            "GPS GPSLongitude": lon_tag,
            "GPS GPSLongitudeRef": lon_ref_tag,
        }

        lat, lon = scanner._read_gps_coordinates(tags)
        assert lat is not None and lat < 0  # 南半球为负
        assert lon is not None and lon < 0  # 西半球为负

    def test_read_gps_coordinates_latitude_only(self, scanner):
        """测试只有纬度没有经度"""

        def make_frac(num, den):
            obj = MagicMock()
            obj.num = num
            obj.den = den
            return obj

        lat_tag = MagicMock()
        lat_tag.values = [
            make_frac(39, 1),
            make_frac(54, 1),
            make_frac(0, 1),
        ]
        lat_ref_tag = MagicMock()
        lat_ref_tag.__str__ = lambda self: "N"

        tags = {
            "GPS GPSLatitude": lat_tag,
            "GPS GPSLatitudeRef": lat_ref_tag,
            # 没有经度信息
        }

        lat, lon = scanner._read_gps_coordinates(tags)
        assert lat is not None
        assert lon is None

    def test_convert_gps_coordinate_north(self, scanner):
        """测试 GPS 坐标转换 - 北纬"""

        def make_frac(num, den):
            obj = MagicMock()
            obj.num = num
            obj.den = den
            return obj

        values = [
            make_frac(39, 1),
            make_frac(54, 1),
            make_frac(1512, 100),
        ]
        result = scanner._convert_gps_coordinate(values, "N")
        assert result is not None
        assert result > 0

    def test_convert_gps_coordinate_south(self, scanner):
        """测试 GPS 坐标转换 - 南纬"""

        def make_frac(num, den):
            obj = MagicMock()
            obj.num = num
            obj.den = den
            return obj

        values = [
            make_frac(33, 1),
            make_frac(51, 1),
            make_frac(5400, 100),
        ]
        result = scanner._convert_gps_coordinate(values, "S")
        assert result is not None
        assert result < 0

    def test_convert_gps_coordinate_west(self, scanner):
        """测试 GPS 坐标转换 - 西经"""

        def make_frac(num, den):
            obj = MagicMock()
            obj.num = num
            obj.den = den
            return obj

        values = [
            make_frac(74, 1),
            make_frac(0, 1),
            make_frac(2160, 100),
        ]
        result = scanner._convert_gps_coordinate(values, "W")
        assert result is not None
        assert result < 0

    def test_convert_gps_coordinate_invalid(self, scanner):
        """测试 GPS 坐标转换 - 无效数据"""
        values = ["invalid", "data", "here"]
        result = scanner._convert_gps_coordinate(values, "N")
        assert result is None


class TestGPSDatetime:
    """GPS 时间读取测试"""

    @pytest.fixture
    def scanner(self):
        """创建扫描器实例"""
        return PhotoScanner()

    def test_read_gps_datetime_full(self, scanner):
        """测试读取完整的 GPS 时间"""
        date_tag = MagicMock()
        date_tag.__str__ = lambda self: "2024:06:15"

        def make_frac(num, den):
            obj = MagicMock()
            obj.num = num
            obj.den = den
            return obj

        time_tag = MagicMock()
        time_tag.values = [
            make_frac(6, 1),  # 6时
            make_frac(30, 1),  # 30分
            make_frac(0, 1),  # 0秒
        ]

        tags = {
            "GPS GPSDate": date_tag,
            "GPS GPSTimeStamp": time_tag,
        }

        result = scanner._read_gps_datetime(tags)
        assert result is not None
        assert result.year == 2024
        assert result.month == 6
        assert result.day == 15
        assert result.hour == 6
        assert result.minute == 30
        assert result.tzinfo == UTC

    def test_read_gps_datetime_no_date(self, scanner):
        """测试没有 GPS 日期"""
        tags = {"GPS GPSTimeStamp": MagicMock()}
        result = scanner._read_gps_datetime(tags)
        assert result is None

    def test_read_gps_datetime_no_time(self, scanner):
        """测试没有 GPS 时间"""
        tags = {"GPS GPSDate": MagicMock()}
        result = scanner._read_gps_datetime(tags)
        assert result is None

    def test_read_gps_datetime_invalid_date_format(self, scanner):
        """测试无效的 GPS 日期格式"""
        date_tag = MagicMock()
        date_tag.__str__ = lambda self: "2024-06-15"  # 错误格式

        def make_frac(num, den):
            obj = MagicMock()
            obj.num = num
            obj.den = den
            return obj

        time_tag = MagicMock()
        time_tag.values = [
            make_frac(6, 1),
            make_frac(30, 1),
            make_frac(0, 1),
        ]

        tags = {
            "GPS GPSDate": date_tag,
            "GPS GPSTimeStamp": time_tag,
        }

        result = scanner._read_gps_datetime(tags)
        assert result is None

    def test_read_gps_datetime_no_tags(self, scanner):
        """测试完全没有 GPS 时间标签"""
        tags = {}
        result = scanner._read_gps_datetime(tags)
        assert result is None


class TestScanDirectoryError:
    """扫描目录错误处理测试"""

    def test_scan_directory_with_scandir_error(self, tmp_path):
        """目录读取失败时返回空列表，不抛出异常"""
        scanner = PhotoScanner()

        with patch(
            "nas_photosync.media.scanner.os.scandir", side_effect=OSError("denied")
        ):
            assert scanner.scan_directory(tmp_path) == []


class TestNewMediaFormats:
    """HEIF 与视频扫描、时间读取和侧车统计"""

    def test_scan_heif_and_video_sets_kind(self, tmp_path, caplog):
        """HEIF/视频进入扫描列表，侧车文件单独告警"""
        dcim = tmp_path / "DCIM" / "100NZ502"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.HEIC").write_bytes(b"heic")
        (dcim / "CLIP_0001.MP4").write_bytes(b"mp4")
        (dcim / "CLIP_0001.LRV").write_bytes(b"lrv")
        (dcim / "CLIP_0001.XML").write_bytes(b"xml")

        with caplog.at_level("WARNING"):
            photos = PhotoScanner().scan_directory(tmp_path)

        assert [(item.filename, item.kind) for item in photos] == [
            ("CLIP_0001.MP4", "video"),
            ("DSC_0001.HEIC", "photo"),
        ]
        assert "Ignored 2 sidecar file(s)" in caplog.text
        assert ".lrv x1" in caplog.text
        assert ".xml x1" in caplog.text

    def test_include_videos_false_skips_videos(self, tmp_path, caplog):
        """关闭视频后视频不进入扫描列表，但记录告警"""
        dcim = tmp_path / "DCIM" / "100NZ502"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.JPG").write_bytes(b"jpg")
        (dcim / "CLIP_0001.MP4").write_bytes(b"mp4")

        with caplog.at_level("WARNING"):
            photos = PhotoScanner(include_videos=False).scan_directory(tmp_path)

        assert [item.filename for item in photos] == ["DSC_0001.JPG"]
        assert "Ignored 1 video file(s)" in caplog.text

    def test_read_exif_from_photos_heif_and_video(
        self,
        tmp_path,
        make_heif,
        make_mp4,
    ):
        """HEIF 读取 EXIF，视频读取容器时间并记录来源"""
        heif_path = make_heif(tmp_path / "a.heic")
        video_path = make_mp4(
            tmp_path / "a.mp4",
            datetime(2026, 12, 1, 17, 12, 30, tzinfo=UTC),
        )
        photos = [
            PhotoFile(
                path=heif_path,
                filename=heif_path.name,
                size=heif_path.stat().st_size,
                modification_time=0.0,
                kind="photo",
            ),
            PhotoFile(
                path=video_path,
                filename=video_path.name,
                size=video_path.stat().st_size,
                modification_time=0.0,
                kind="video",
            ),
        ]

        result = PhotoScanner().read_exif_from_photos(photos)

        assert result[0].capture_local is not None
        assert result[0].time_source == "exif"
        assert result[1].capture_utc is not None
        assert result[1].time_source == "container"

    def test_read_exif_datetime_uses_new_parsers(
        self,
        tmp_path,
        make_heif,
        make_mp4,
    ):
        """快速跳过路径对 HEIF/视频使用统一时间读取"""
        heif_path = make_heif(tmp_path / "a.heic")
        video_path = make_mp4(
            tmp_path / "a.mp4",
            datetime(2026, 12, 1, 17, 12, 30, tzinfo=UTC),
        )
        scanner = PhotoScanner()
        assert scanner.read_exif_datetime(heif_path) is not None
        assert scanner.read_exif_datetime(video_path) is not None


class TestContainerTimeZone:
    """视频容器 UTC 时间转换为配置时区"""

    def test_local_capture_conversion(self):
        """aware UTC 转为配置时区 naive；naive 与 None 原样返回"""
        scanner = PhotoScanner(timezone="Asia/Shanghai")
        aware = datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC)
        assert scanner._local_capture(aware) == datetime(2026, 12, 1, 17, 12, 30)
        naive = datetime(2026, 12, 1, 9, 12, 30)
        assert scanner._local_capture(naive) == naive
        assert scanner._local_capture(None) is None

    def test_video_read_exif_datetime_uses_configured_timezone(
        self,
        tmp_path,
        make_mp4,
    ):
        """快速跳过读取视频时间时也返回配置时区本地时间"""
        path = make_mp4(
            tmp_path / "a.mp4",
            datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC),
        )
        scanner = PhotoScanner(timezone="Asia/Shanghai")
        assert scanner.read_exif_datetime(path) == datetime(2026, 12, 1, 17, 12, 30)


def test_zero_byte_sidecar_and_disabled_video_are_not_counted(tmp_path, caplog):
    """零字节侧车/视频不计入告警统计"""
    dcim = tmp_path / "DCIM" / "100NZ502"
    dcim.mkdir(parents=True)
    (dcim / "a.JPG").write_bytes(b"jpg")
    (dcim / "a.LRV").write_bytes(b"")
    (dcim / "a.MP4").write_bytes(b"")

    with caplog.at_level("WARNING"):
        photos = PhotoScanner(include_videos=False).scan_directory(tmp_path)

    assert [item.filename for item in photos] == ["a.JPG"]
    assert "sidecar file" not in caplog.text
    assert "video file" not in caplog.text


def _make_card(root: Path) -> Path:
    """构造包含多种边界文件的卡片目录"""
    dcim = root / "DCIM" / "100TEST"
    dcim.mkdir(parents=True)
    (dcim / "IMG_0001.JPG").write_bytes(b"jpg-one")
    (dcim / "CLIP_0001.MP4").write_bytes(b"mp4-one")
    (dcim / "IMG_0001.XML").write_bytes(b"<xml/>")
    (dcim / "EMPTY.JPG").write_bytes(b"")

    private = root / "PRIVATE" / "M4ROOT" / "CLIP"
    private.mkdir(parents=True)
    (private / "CLIP_0002.MP4").write_bytes(b"mp4-two")

    system = root / "System Volume Information"
    system.mkdir()
    (system / "INDEX.JPG").write_bytes(b"system")

    (root / "NOTES.TXT").write_text("notes", encoding="utf-8")
    return root


def test_scan_card_splits_scope_and_sidecars(tmp_path: Path) -> None:
    """同步范围、超范围、侧车、未知扩展名和空文件分别统计"""
    card = _make_card(tmp_path / "card")
    scanner = PhotoScanner(include_videos=True)

    result = scanner.scan_card(card)

    assert {item.filename for item in result.photos} == {
        "IMG_0001.JPG",
        "CLIP_0001.MP4",
    }
    assert [item.filename for item in result.out_of_scope] == ["CLIP_0002.MP4"]
    assert result.sidecars[".xml"] == 1
    assert result.unknown_extensions[".txt"] == 1
    assert [item.filename for item in result.empty_media] == ["EMPTY.JPG"]
    assert result.skipped_videos == 0


def test_scan_card_respects_include_videos(tmp_path: Path) -> None:
    """关闭视频时同步范围和超范围都不包含视频，但统计跳过数量"""
    card = _make_card(tmp_path / "card")
    scanner = PhotoScanner(include_videos=False)

    result = scanner.scan_card(card)

    assert {item.filename for item in result.photos} == {"IMG_0001.JPG"}
    assert result.out_of_scope == []
    assert result.skipped_videos == 2


def test_scan_card_skips_symlinked_media(tmp_path: Path) -> None:
    """符号链接媒体不参与扫描"""
    card = tmp_path / "card"
    dcf = card / "DCIM" / "100TEST"
    dcf.mkdir(parents=True)
    real = dcf / "REAL.JPG"
    real.write_bytes(b"jpg")
    try:
        (dcf / "LINK.JPG").symlink_to(real)
    except OSError as exc:
        # 未开启开发者模式且非管理员时，Windows 普通会话没有创建符号链接的
        # 特权（WinError 1314），此时无法构造符号链接样本，跳过而不是判失败。
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("当前 Windows 会话没有创建符号链接的权限")
        raise

    result = PhotoScanner(include_videos=True).scan_card(card)

    assert {item.filename for item in result.photos} == {"REAL.JPG"}


def test_scan_card_ignores_zero_byte_sidecar_and_unknown(tmp_path: Path) -> None:
    """0 字节侧车/未知文件和 0 字节视频不计数"""
    card = tmp_path / "card"
    dcf = card / "DCIM" / "100TEST"
    dcf.mkdir(parents=True)
    (dcf / "IMG.JPG").write_bytes(b"jpg")
    (dcf / "ZERO.MP4").write_bytes(b"")
    (dcf / "ZERO.XML").write_bytes(b"")
    (card / "ZERO.TXT").write_bytes(b"")

    result = PhotoScanner(include_videos=False).scan_card(card)

    assert result.sidecars == {}
    assert result.unknown_extensions == {}
    assert result.skipped_videos == 0


class _FakeScandir:
    """模拟 os.scandir 的上下文管理器"""

    def __init__(self, entries):
        self._entries = entries

    def __enter__(self):
        return iter(self._entries)

    def __exit__(self, *exc_info):
        return False


class _FakeEntry:
    """模拟 os.DirEntry"""

    def __init__(
        self,
        name: str,
        *,
        is_dir: bool = False,
        is_file: bool = True,
        is_file_error: Exception | None = None,
        stat_error: Exception | None = None,
    ) -> None:
        self.name = name
        self.path = f"/fake/{name}"
        self._is_dir = is_dir
        self._is_file = is_file
        self._is_file_error = is_file_error
        self._stat_error = stat_error

    def is_dir(self, follow_symlinks: bool = False) -> bool:
        return self._is_dir

    def is_file(self, follow_symlinks: bool = False) -> bool:
        if self._is_file_error is not None:
            raise self._is_file_error
        return self._is_file

    def stat(self, follow_symlinks: bool = False):
        if self._stat_error is not None:
            raise self._stat_error
        return MagicMock(st_size=10, st_mtime=1000.0, st_mtime_ns=1000_000_000_000)


class TestScannerEdgeCases:
    """扫描器边缘情况测试"""

    def test_scan_with_unreadable_file(self, tmp_path):
        """测试扫描不可读文件"""
        scanner = PhotoScanner()

        # 创建正常文件
        normal_file = tmp_path / "DSC_0001.JPG"
        normal_file.write_bytes(b"normal_data")

        # 扫描应该成功找到可读文件
        photos = scanner.scan_directory(tmp_path)
        assert len(photos) >= 1

    def test_calculate_sha256_with_empty_file(self, tmp_path):
        """测试计算空文件的 SHA-256"""
        scanner = PhotoScanner()
        empty_file = tmp_path / "empty.JPG"
        empty_file.write_bytes(b"")

        content_hash = scanner.calculate_sha256(empty_file)
        # 空文件的 SHA-256 是固定值
        assert content_hash == (
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        )

    def test_calculate_sha256_with_large_file(self, tmp_path):
        """测试计算大文件的 SHA-256"""
        scanner = PhotoScanner()
        large_file = tmp_path / "large.JPG"
        large_file.write_bytes(b"x" * (1024 * 1024))

        content_hash = scanner.calculate_sha256(large_file, chunk_size=1024)
        assert len(content_hash) == 64

    def test_calculate_hashes_with_error(self, tmp_path):
        """测试批量计算哈希时出现错误"""
        scanner = PhotoScanner()

        photo1 = PhotoFile(
            path=tmp_path / "DSC_0001.JPG",
            filename="DSC_0001.JPG",
            size=5,
            modification_time=1000.0,
        )
        photo1.path.write_bytes(b"data1")

        # 创建一个不存在的文件
        photo2 = PhotoFile(
            path=tmp_path / "nonexistent.JPG",
            filename="nonexistent.JPG",
            size=100,
            modification_time=2000.0,
        )

        photos = scanner.calculate_hashes([photo1, photo2])
        # 第一个应该有哈希值，第二个应该没有
        assert photos[0].content_hash is not None
        assert photos[1].content_hash is None


class TestScannerEdgeBranches:
    """扫描器异常与深度分支测试"""

    def test_max_depth_zero_skips_subdirectories(self, tmp_path):
        """max_depth=0 时不进入任何子目录"""
        dcim = tmp_path / "DCIM"
        nested = dcim / "100NZ502"
        nested.mkdir(parents=True)
        (nested / "DSC_0001.JPG").write_bytes(b"data")
        (dcim / "ROOT.JPG").write_bytes(b"data")

        assert [
            photo.filename
            for photo in PhotoScanner(max_depth=0).scan_directory(tmp_path)
        ] == ["ROOT.JPG"]

    def test_entry_os_error_is_skipped(self, monkeypatch):
        """目录项读取异常时跳过该条目"""
        bad = _FakeEntry("bad.JPG", is_file_error=OSError("denied"))
        not_a_file = _FakeEntry("not-file.JPG", is_file=False)
        good = _FakeEntry("good.JPG")
        monkeypatch.setattr(
            scanner_module.os,
            "scandir",
            lambda _p: _FakeScandir([bad, not_a_file, good]),
        )

        photos = PhotoScanner().scan_directory(scanner_module.Path("/fake"))

        assert [photo.filename for photo in photos] == ["good.JPG"]

    def test_stat_error_is_logged_and_skipped(self, monkeypatch, caplog):
        """stat 失败时记录错误但继续扫描"""
        import logging

        bad = _FakeEntry("bad.JPG", stat_error=OSError("busy"))
        good = _FakeEntry("good.JPG")
        monkeypatch.setattr(
            scanner_module.os, "scandir", lambda _p: _FakeScandir([bad, good])
        )

        with caplog.at_level(logging.ERROR):
            photos = PhotoScanner().scan_directory(scanner_module.Path("/fake"))

        assert [photo.filename for photo in photos] == ["good.JPG"]
        assert "Cannot read file" in caplog.text

    def test_read_exif_datetime_delegates_to_exif_module(self, tmp_path):
        """read_exif_datetime 委托给 exif 模块"""
        path = tmp_path / "a.JPG"
        with patch(
            "nas_photosync.media.scanner.exif.read_exif_datetime",
            return_value="sentinel",
        ) as read:
            assert PhotoScanner().read_exif_datetime(path) == "sentinel"

        read.assert_called_once_with(path)


posix_only = pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX filesystem is required for control-character/raw byte names",
)


def _write_raw_named_file(directory: Path, raw_name: bytes, data: bytes) -> None:
    """按原始字节文件名创建文件，用于模拟非法 UTF-8 文件名"""
    raw_path = os.path.join(os.fsencode(directory), raw_name)
    fd = os.open(raw_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


class TestScannerFilenameSafety:
    """扫描入口的文件名校验与规范化测试"""

    @posix_only
    def test_scan_directory_skips_control_names_and_sanitizes_printable(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """控制字符文件名被跳过并告警，可打印危险字符被安全替换"""
        (tmp_path / "DSC_0001.JPG").write_bytes(b"normal")
        (tmp_path / 'bad"name:1.JPG').write_bytes(b"printable")
        (tmp_path / "trail.JPG...  ").write_bytes(b"trailing")
        (tmp_path / "CON.JPG").write_bytes(b"reserved")
        (tmp_path / "evil\nname.JPG").write_bytes(b"newline")
        (tmp_path / "esc\x1b[31m.JPG").write_bytes(b"ansi")
        (tmp_path / "back\\slash.JPG").write_bytes(b"backslash")
        (tmp_path / "brack[1].JPG").write_bytes(b"brackets")
        _write_raw_named_file(tmp_path, b"raw\xffname.JPG", b"invalid-utf8")

        with caplog.at_level(logging.WARNING):
            photos = PhotoScanner().scan_directory(tmp_path)

        assert sorted(photo.filename for photo in photos) == sorted(
            [
                "DSC_0001.JPG",
                "bad_name_1.JPG",
                "trail.JPG",
                "_CON.JPG",
                "brack_1_.JPG",
            ]
        )
        assert "Skipping unsafe file name" in caplog.text
        for photo in photos:
            assert "\n" not in photo.filename
            assert "\x1b" not in photo.filename
            assert "\\" not in photo.filename
            assert '"' not in photo.filename
            assert "[" not in photo.filename
            assert "]" not in photo.filename
            # 源文件路径仍指向卡上的真实文件
            assert photo.path.exists()
        assert os.fsdecode(b"raw\xffname.JPG") not in {
            photo.filename for photo in photos
        }

    @posix_only
    def test_scan_card_skips_unsafe_names_in_out_of_scope(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """整卡扫描同样过滤危险文件名并规范化超范围媒体名称"""
        dcim = tmp_path / "DCIM" / "100CANON"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.JPG").write_bytes(b"in-scope")
        other = tmp_path / "OTHER"
        other.mkdir()
        (other / "ok.JPG").write_bytes(b"ok")
        (other / "CON.JPG").write_bytes(b"reserved")
        (other / "evil\x1bname.JPG").write_bytes(b"control")
        _write_raw_named_file(other, b"raw\xff.JPG", b"invalid-utf8")

        with caplog.at_level(logging.WARNING):
            result = PhotoScanner().scan_card(tmp_path)

        assert [photo.filename for photo in result.photos] == ["DSC_0001.JPG"]
        assert sorted(photo.filename for photo in result.out_of_scope) == [
            "_CON.JPG",
            "ok.JPG",
        ]
        assert "Skipping unsafe file name" in caplog.text


_test_scanner_security__posix_only = pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX symlink semantics are required",
)


def _matching_photo(path: Path) -> PhotoFile:
    """按文件当前状态构造完整快照"""
    info = path.lstat()
    return PhotoFile(
        path=path,
        filename=path.name,
        size=info.st_size,
        modification_time=info.st_mtime,
        modification_time_ns=info.st_mtime_ns,
        inode=info.st_ino,
        device=info.st_dev,
    )


def test_scan_records_inode_and_device(tmp_path: Path) -> None:
    """扫描结果记录 inode/device 供后续哈希与复制校验"""
    file_path = tmp_path / "DSC_0001.JPG"
    file_path.write_bytes(b"photo")
    info = file_path.lstat()

    photos = PhotoScanner().scan_directory(tmp_path)

    assert len(photos) == 1
    assert photos[0].inode == info.st_ino
    assert photos[0].device == info.st_dev


class _ZeroInodeEntry:
    """模拟 Windows DirEntry.stat 返回 inode/device 为 0 的目录项"""

    def __init__(self, path: Path) -> None:
        self.name = path.name
        self.path = str(path)
        self._stat = path.stat()

    def is_dir(self, follow_symlinks: bool = False) -> bool:
        return False

    def is_file(self, follow_symlinks: bool = False) -> bool:
        return True

    def stat(self, follow_symlinks: bool = False) -> SimpleNamespace:
        return SimpleNamespace(
            st_ino=0,
            st_dev=0,
            st_size=self._stat.st_size,
            st_mtime=self._stat.st_mtime,
            st_mtime_ns=self._stat.st_mtime_ns,
        )


class _TestScannerSecurityFakeScandir:
    """仅返回给定目录项的 scandir 替身"""

    def __init__(self, entries: list[_ZeroInodeEntry]) -> None:
        self._entries = entries

    def __enter__(self) -> list[_ZeroInodeEntry]:
        return self._entries

    def __exit__(self, *exc_info: object) -> bool:
        return False


def test_scan_falls_back_to_lstat_when_dirent_identity_is_zero(
    tmp_path: Path, monkeypatch
) -> None:
    """DirEntry 不提供真实 inode/device 时改用 lstat 获取一致快照"""
    file_path = tmp_path / "DSC_0001.JPG"
    file_path.write_bytes(b"photo")
    info = file_path.lstat()
    entry = _ZeroInodeEntry(file_path)
    monkeypatch.setattr(
        scanner_module.os,
        "scandir",
        lambda _p: _TestScannerSecurityFakeScandir([entry]),
    )

    photos = PhotoScanner().scan_directory(tmp_path)

    assert len(photos) == 1
    assert photos[0].inode == info.st_ino
    assert photos[0].device == info.st_dev


def test_scan_skips_when_identity_fallback_lstat_fails(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """回退 lstat 失败时记录错误并跳过该文件"""
    file_path = tmp_path / "DSC_0001.JPG"
    file_path.write_bytes(b"photo")
    entry = _ZeroInodeEntry(file_path)
    entry.path = str(tmp_path / "missing.JPG")
    monkeypatch.setattr(
        scanner_module.os,
        "scandir",
        lambda _p: _TestScannerSecurityFakeScandir([entry]),
    )

    with caplog.at_level("ERROR"):
        photos = PhotoScanner().scan_directory(tmp_path)

    assert photos == []
    assert "Cannot read file" in caplog.text


def test_scan_skips_when_identity_fallback_is_not_regular(
    tmp_path: Path, monkeypatch
) -> None:
    """回退 lstat 发现非普通文件时跳过"""
    directory = tmp_path / "DSC_0001.JPG"
    directory.mkdir()
    entry = _ZeroInodeEntry(directory)
    monkeypatch.setattr(
        scanner_module.os,
        "scandir",
        lambda _p: _TestScannerSecurityFakeScandir([entry]),
    )

    assert PhotoScanner().scan_directory(tmp_path) == []


def test_scan_card_stat_error_is_skipped(tmp_path: Path, monkeypatch) -> None:
    """scan_card 遍历遇到 lstat 失败时跳过该文件"""
    notes = tmp_path / "notes.txt"
    notes.write_text("note", encoding="utf-8")
    real_lstat = Path.lstat

    def fail_lstat(self: Path):
        if self == notes:
            raise OSError("lstat failed")
        return real_lstat(self)

    scanner = PhotoScanner()
    monkeypatch.setattr(Path, "lstat", fail_lstat)
    # scan_directory 也会经过 lstat；仅验证 scan_card 不因单个文件失败崩溃
    scan = scanner.scan_card(tmp_path)
    assert scan.unknown_extensions == {}


def test_calculate_hashes_rejects_snapshot_mismatch(tmp_path: Path, caplog) -> None:
    """源文件与扫描快照不一致时不产生哈希"""
    path = tmp_path / "DSC_0001.JPG"
    path.write_bytes(b"photo")
    photo = _matching_photo(path)
    photo.size += 1

    with caplog.at_level("ERROR"):
        result = PhotoScanner().calculate_hashes([photo])

    assert result[0].content_hash is None
    assert "changed before hashing" in caplog.text


def test_calculate_hashes_detects_change_during_read(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """读取期间 fstat 变化时拒绝哈希结果"""
    path = tmp_path / "DSC_0001.JPG"
    path.write_bytes(b"photo")
    photo = _matching_photo(path)
    real_fstat = scanner_module.os.fstat
    calls = 0

    def fake_fstat(fd: int):
        nonlocal calls
        result = real_fstat(fd)
        if result.st_ino == photo.inode:
            calls += 1
            if calls == 3:
                return SimpleNamespace(
                    st_size=result.st_size + 1,
                    st_mtime_ns=result.st_mtime_ns,
                    st_ino=result.st_ino,
                    st_dev=result.st_dev,
                )
        return result

    monkeypatch.setattr(scanner_module.os, "fstat", fake_fstat)
    with caplog.at_level("ERROR"):
        result = PhotoScanner().calculate_hashes([photo])

    assert result[0].content_hash is None
    assert "changed during hashing" in caplog.text


@_test_scanner_security__posix_only
def test_calculate_sha256_rejects_symlink(tmp_path: Path) -> None:
    """calculate_sha256 不跟随符号链接"""
    real = tmp_path / "real.JPG"
    real.write_bytes(b"photo")
    link = tmp_path / "link.JPG"
    link.symlink_to(real)

    scanner = PhotoScanner()
    with pytest.raises(OSError):
        scanner.calculate_sha256(link)
    assert real.read_bytes() == b"photo"


def test_calculate_sha256_closes_fd_on_fdopen_failure(
    tmp_path: Path, monkeypatch
) -> None:
    """fdopen 失败时关闭已打开 fd"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"photo")

    def fail_fdopen(*args, **kwargs):
        raise OSError("fdopen failed")

    monkeypatch.setattr(scanner_module.os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="fdopen failed"):
        PhotoScanner().calculate_sha256(path)


@_test_scanner_security__posix_only
def test_scan_card_skips_file_that_becomes_symlink_after_check(
    tmp_path: Path, monkeypatch
) -> None:
    """is_file 之后 lstat 发现符号链接的竞态文件被跳过"""
    card = tmp_path / "card"
    card.mkdir()
    notes = card / "notes.txt"
    notes.write_text("note", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    link = card / "link.txt"
    link.symlink_to(outside)
    real_lstat = Path.lstat

    def swapped_lstat(self: Path):
        if self == notes:
            return real_lstat(link)
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", swapped_lstat)
    scan = PhotoScanner().scan_card(card)
    assert scan.unknown_extensions == {}


def test_read_exif_from_photos_handles_naive_video_and_empty_heif(
    tmp_path, make_ts, monkeypatch
):
    """视频只有 naive 时间时记入本地时间；HEIF 无 EXIF 时保持空时间"""
    video = tmp_path / "a.mts"
    video.write_bytes(b"video")
    heif = tmp_path / "b.heic"
    heif.write_bytes(b"heif")
    naive = datetime(2026, 12, 1, 12, 0)
    monkeypatch.setattr(
        scanner_module.metadata, "read_capture_datetime", lambda _path: naive
    )
    monkeypatch.setattr(scanner_module.metadata, "read_media_info", lambda _path: None)
    photos = [
        PhotoFile(
            path=video,
            filename=video.name,
            size=1,
            modification_time=1.0,
            kind="video",
        ),
        PhotoFile(
            path=heif,
            filename=heif.name,
            size=1,
            modification_time=2.0,
            kind="photo",
        ),
    ]
    result = PhotoScanner().read_exif_from_photos(photos)
    assert result[0].capture_local == naive
    assert result[0].time_source == "container"
    assert result[1].capture_local is None
    assert result[1].time_source == "mtime"
