"""
文件扫描模块测试
"""

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

from nas_photosync.media.scanner import PhotoFile, PhotoScanner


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
        exif_dt, gps_lat, gps_lon, gps_time = scanner._read_exif_info(test_file)

        # 应该返回None
        assert exif_dt is None
        assert gps_lat is None
        assert gps_lon is None
        assert gps_time is None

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
        assert photo.exif_datetime is None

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
            assert photo.exif_datetime is None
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
            return_value=(mock_datetime, 39.9042, 116.4074, None),
        ):
            result = scanner.read_exif_from_photos(photos)

        assert result[0].exif_datetime == mock_datetime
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
        assert result[0].exif_datetime is None


class TestReadExifInfo:
    """EXIF 信息读取测试"""

    @pytest.fixture
    def scanner(self):
        """创建扫描器实例"""
        return PhotoScanner()

    def test_read_exif_info_with_file_error(self, scanner, tmp_path):
        """测试读取不存在的文件的 EXIF"""
        nonexistent = tmp_path / "nonexistent.JPG"
        exif_dt, gps_lat, gps_lon, gps_time = scanner._read_exif_info(nonexistent)

        assert exif_dt is None
        assert gps_lat is None
        assert gps_lon is None
        assert gps_time is None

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

        assert result[0].exif_datetime is not None
        assert result[0].time_source == "exif"
        assert result[1].exif_datetime is not None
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
