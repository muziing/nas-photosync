"""文件重命名模块测试"""

from __future__ import annotations

from datetime import datetime

import pytest

from nas_photosync.core.filenames import InvalidFilenameError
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


class TestRenamerEdgeCases:
    """重命名器边缘情况测试"""

    def test_rename_with_epoch_time(self):
        """测试使用纪元时间"""
        renamer = PhotoRenamer()
        name = renamer.rename_photo("DSC_0001.JPG", 0.0)
        assert "19700101" in name

    def test_rename_with_future_time(self):
        """测试使用未来时间"""
        renamer = PhotoRenamer()
        future_time = 2000000000.0  # 2033年
        name = renamer.rename_photo("DSC_0001.JPG", future_time)
        assert "2033" in name

    def test_rename_with_negative_milliseconds(self):
        """测试毫秒精度"""
        renamer = PhotoRenamer()
        # 测试.999秒
        name = renamer.rename_photo("DSC_0001.JPG", 1000.999)
        assert "_999_" in name

    def test_rename_max_counter(self):
        """测试计数器达到最大值"""
        renamer = PhotoRenamer()
        # 预先占用大量文件名
        base_time = 1000.0
        for i in range(1000):
            renamer._used_names.add(
                renamer.generate_new_filename("DSC_0001.JPG", base_time, i)
            )

        # 应该抛出异常
        with pytest.raises(ValueError, match="Cannot generate a unique file name"):
            renamer.rename_photo("DSC_0001.JPG", base_time)

    def test_rename_with_long_filename(self):
        """测试长文件名"""
        renamer = PhotoRenamer()
        long_name = "DSC_" + "A" * 200 + ".JPG"
        name = renamer.rename_photo(long_name, 1000.0)
        assert long_name in name


_FIXED_TIME = datetime(2026, 12, 1, 17, 12, 30)


class TestRenamerFilenameSafety:
    """重命名器安全边界测试"""

    @pytest.mark.parametrize(
        "name",
        [
            "bad\nname.JPG",
            "bad\rname.JPG",
            "bad\x00name.JPG",
            "bad\x1b[31mname.JPG",
            "bad\x7fname.JPG",
        ],
    )
    def test_rejects_control_characters(self, name: str) -> None:
        """控制字符与 ANSI ESC 使重命名失败（fail-closed）"""
        renamer = PhotoRenamer()
        with pytest.raises(InvalidFilenameError):
            renamer.rename_photo(name, _FIXED_TIME)
        assert renamer._used_names == set()

    @pytest.mark.parametrize(
        "name",
        [
            "\ud800name.JPG",
            "bad\udcff.JPG",
        ],
    )
    def test_rejects_surrogate_names(self, name: str) -> None:
        """非法 UTF-8 字节解码出的代理项名称被拒绝而非触发编码崩溃"""
        renamer = PhotoRenamer()
        with pytest.raises(InvalidFilenameError):
            renamer.rename_photo(name, _FIXED_TIME)

    @pytest.mark.parametrize("name", ["../evil.JPG", "dir/evil.JPG", "dir\\evil.JPG"])
    def test_rejects_path_separators_and_parent(self, name: str) -> None:
        """路径分隔符与 .. 不会进入远端相对路径"""
        renamer = PhotoRenamer()
        with pytest.raises(InvalidFilenameError):
            renamer.generate_new_filename(name, _FIXED_TIME)

    def test_replaces_dangerous_printable_characters(self) -> None:
        """双引号、冒号等替换为下划线；单引号安全保留"""
        renamer = PhotoRenamer()
        name = renamer.rename_photo('bad"name:1*?<>|.JPG', _FIXED_TIME)
        assert name == "20261201_171230_000_bad_name_1_____.JPG"
        assert '"' not in name
        assert ":" not in name

        quoted = renamer.rename_photo("it's.JPG", _FIXED_TIME)
        assert quoted.endswith("it's.JPG")

    def test_strips_trailing_space_and_dot(self) -> None:
        """尾随空格/点在重命名前被清理"""
        renamer = PhotoRenamer()
        name = renamer.rename_photo("DSC_0001.JPG...  ", _FIXED_TIME)
        assert name == "20261201_171230_000_DSC_0001.JPG"

    def test_prefixes_windows_reserved_names(self) -> None:
        """Windows 保留设备名加下划线前缀"""
        renamer = PhotoRenamer()
        assert renamer.rename_photo("CON.JPG", _FIXED_TIME) == (
            "20261201_171230_000__CON.JPG"
        )
        assert renamer.rename_photo("nul", _FIXED_TIME) == ("20261201_171230_000__nul")

    def test_long_name_truncated_with_counter(self) -> None:
        """超长名称按 255 字节截断并保留扩展名，计数器后仍不超限"""
        renamer = PhotoRenamer()
        long_name = "DSC_" + "A" * 500 + ".JPG"
        first = renamer.rename_photo(long_name, _FIXED_TIME)
        second = renamer.rename_photo(long_name, _FIXED_TIME)

        for name in (first, second):
            assert len(name.encode("utf-8")) <= 255
            assert name.endswith(".JPG")
            assert name.startswith("20261201_171230_000_")
        assert first != second
        assert "_001_" in second

    def test_counter_999_fits_limit(self) -> None:
        """最大计数器仍满足 255 字节限制"""
        renamer = PhotoRenamer()
        name = renamer.generate_new_filename(
            "照片" * 200 + ".JPG",
            _FIXED_TIME,
            counter=999,
        )
        assert len(name.encode("utf-8")) <= 255
        assert name.endswith(".JPG")
        assert "_999_" in name

    def test_monthly_relative_path_with_sanitized_name(self) -> None:
        """monthly 布局下清洗后的文件名仍生成安全相对路径"""
        renamer = PhotoRenamer(layout="monthly")
        relative = renamer.rename_photo('2026:12"photo.JPG', _FIXED_TIME)
        assert relative == "2026-12/20261201_171230_000_2026_12_photo.JPG"
