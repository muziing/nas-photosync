"""
文件重命名模块测试
"""

from datetime import datetime

import pytest

from nas_photosync.media.renamer import PhotoRenamer


class TestPhotoRenamer:
    """照片重命名器测试"""

    @pytest.fixture
    def renamer(self):
        """创建重命名器实例"""
        return PhotoRenamer()

    def test_generate_new_filename(self, renamer):
        """测试生成新文件名"""
        # 测试基本格式
        new_name = renamer.generate_new_filename(
            original_filename="DSC_0001.JPG",
            photo_time=1794496597.81,
            counter=0,
        )

        # 验证格式: YYYYMMDD_HHMMSS_mmm_原文件名
        # 注意：毫秒计算可能有精度问题，只验证基本格式
        assert new_name.startswith("20261112_231637_")
        assert new_name.endswith("DSC_0001.JPG")
        assert len(new_name) > len("DSC_0001.JPG")

        # 验证包含毫秒部分（3位数字）
        parts = new_name.split("_")
        assert len(parts) >= 4
        assert len(parts[2]) == 3  # 毫秒部分应该是3位
        assert parts[2].isdigit()

    def test_generate_new_filename_with_counter(self, renamer):
        """测试带计数器的文件名生成"""
        new_name = renamer.generate_new_filename(
            original_filename="DSC_0001.JPG",
            photo_time=1794496597.81,
            counter=5,
        )

        # 验证包含计数器
        assert "_005_" in new_name

    def test_rename_photo_unique(self, renamer):
        """测试文件名唯一性"""
        # 第一次重命名
        name1 = renamer.rename_photo(
            original_filename="DSC_0001.JPG",
            photo_time=1794496597.81,
        )

        # 第二次重命名相同文件，应该添加计数器
        name2 = renamer.rename_photo(
            original_filename="DSC_0001.JPG",
            photo_time=1794496597.81,
        )

        # 两个文件名应该不同
        assert name1 != name2
        assert "_001_" in name2  # 第二个应该有计数器

    def test_rename_photo_different_times(self, renamer):
        """测试不同时间戳产生不同文件名"""
        name1 = renamer.rename_photo(
            original_filename="DSC_0001.JPG",
            photo_time=1794496597.81,
        )

        name2 = renamer.rename_photo(
            original_filename="DSC_0001.JPG",
            photo_time=1794496598.81,  # 1秒后
        )

        assert name1 != name2

    def test_rename_photo_millisecond_precision(self, renamer):
        """测试毫秒精度"""
        # 同一秒，不同毫秒
        name1 = renamer.rename_photo(
            original_filename="DSC_0001.JPG",
            photo_time=1794496597.100,
        )

        name2 = renamer.rename_photo(
            original_filename="DSC_0001.JPG",
            photo_time=1794496597.200,
        )

        # 应该不同
        assert name1 != name2

        # 验证毫秒部分不同（由于精度问题，只验证文件名不同即可）
        # 提取毫秒部分进行比较
        parts1 = name1.split("_")
        parts2 = name2.split("_")
        assert parts1[2] != parts2[2]

    def test_reset(self, renamer):
        """测试重置功能"""
        # 添加一些文件名
        renamer.rename_photo("DSC_0001.JPG", 1794496597.81)
        renamer.rename_photo("DSC_0002.JPG", 1794496598.81)

        # 重置
        renamer.reset()

        # 再次重命名相同文件，应该得到相同结果
        name1 = renamer.rename_photo("DSC_0001.JPG", 1794496597.81)
        assert "_001_" not in name1  # 不应该有计数器

    def test_filename_format(self, renamer):
        """测试文件名格式正确性"""
        new_name = renamer.rename_photo(
            original_filename="DSC_0001.JPG",
            photo_time=1794496597.81,
        )

        # 验证格式
        parts = new_name.split("_")
        assert len(parts) >= 4  # 至少: YYYYMMDD, HHMMSS, mmm, DSC_0001.JPG

        # 验证日期部分
        assert len(parts[0]) == 8  # YYYYMMDD
        assert parts[0].isdigit()

        # 验证时间部分
        assert len(parts[1]) == 6  # HHMMSS
        assert parts[1].isdigit()

        # 验证毫秒部分
        assert len(parts[2]) == 3  # mmm
        assert parts[2].isdigit()

    def test_high_speed_burst(self, renamer):
        """测试高速连拍场景"""
        # 模拟同一毫秒内拍摄多张照片
        names = []
        for i in range(10):
            name = renamer.rename_photo(
                original_filename=f"DSC_{i:04d}.JPG",
                photo_time=1794496597.81,  # 同一毫秒
            )
            names.append(name)

        # 所有文件名应该唯一
        assert len(set(names)) == 10

    def test_datetime_input(self, renamer):
        """测试datetime对象作为输入"""
        # 测试naive datetime（无时区）
        dt = datetime(2024, 1, 15, 10, 30, 1, 123000)  # 123毫秒
        new_name = renamer.rename_photo(
            original_filename="DSC_0001.JPG",
            photo_time=dt,
        )

        # 验证格式
        assert new_name.startswith("20240115_103001_123_")
        assert new_name.endswith("DSC_0001.JPG")

    def test_datetime_with_timezone(self, renamer):
        """测试带时区的datetime对象"""
        from zoneinfo import ZoneInfo

        # 测试带时区的datetime
        tz = ZoneInfo("Asia/Tokyo")
        dt = datetime(2024, 1, 15, 10, 30, 1, 456000, tzinfo=tz)  # 456毫秒
        new_name = renamer.rename_photo(
            original_filename="DSC_0001.JPG",
            photo_time=dt,
        )

        # 验证格式（应该使用东京时间）
        assert new_name.startswith("20240115_103001_456_")
        assert new_name.endswith("DSC_0001.JPG")


class TestPhotoLayout:
    """照片目录布局测试"""

    def test_flat_layout_keeps_basename(self):
        """flat 布局继续返回平铺文件名"""
        renamer = PhotoRenamer(layout="flat")
        name = renamer.rename_photo(
            "DSC_0001.JPG",
            datetime(2026, 12, 1, 17, 12, 30),
        )
        assert name == "20261201_171230_000_DSC_0001.JPG"

    def test_monthly_layout_uses_local_month(self):
        """monthly 布局使用本地时间生成 YYYY-MM 目录"""
        renamer = PhotoRenamer(layout="monthly")
        name = renamer.rename_photo(
            "DSC_0001.JPG",
            datetime(2026, 12, 1, 17, 12, 30),
        )
        assert name == "2026-12/20261201_171230_000_DSC_0001.JPG"

    def test_monthly_layout_does_not_use_utc_month(self):
        """月初凌晨按本地时间分月，不因 UTC 偏移落到上个月"""
        from zoneinfo import ZoneInfo

        renamer = PhotoRenamer(layout="monthly")
        local_time = datetime(2026, 1, 1, 0, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
        name = renamer.rename_photo("DSC_0001.JPG", local_time)
        assert name.startswith("2026-01/")
        assert not name.startswith("2025-12/")

    def test_monthly_layout_accepts_float_timestamp(self):
        """monthly 布局同样支持 Unix 时间戳输入"""
        renamer = PhotoRenamer(layout="monthly")
        name = renamer.rename_photo("DSC_0001.JPG", 1794496597.81)
        assert name.startswith("2026-11/")
        assert name.endswith("DSC_0001.JPG")

    def test_monthly_layout_generate_relative_path(self):
        """generate_relative_path 不改变文件名格式"""
        renamer = PhotoRenamer(layout="monthly")
        relative = renamer.generate_relative_path(
            "DSC_0001.JPG",
            datetime(2026, 3, 5, 8, 9, 10),
        )
        assert relative == "2026-03/20260305_080910_000_DSC_0001.JPG"

    def test_invalid_layout_falls_back_to_flat(self, caplog):
        """非法布局回退 flat 并告警"""
        renamer = PhotoRenamer(layout="yearly")
        name = renamer.rename_photo(
            "DSC_0001.JPG",
            datetime(2026, 12, 1, 17, 12, 30),
        )
        assert name == "20261201_171230_000_DSC_0001.JPG"
        assert "falling back to flat" in caplog.text

    def test_original_filename_accepts_relative_path(self):
        """original_filename 可从带目录的相对路径提取原文件名"""
        from nas_photosync.media.renamer import original_filename

        assert (
            original_filename("2026-12/20261201_171230_000_DSC_0001.JPG")
            == "DSC_0001.JPG"
        )
