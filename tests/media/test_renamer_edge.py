"""
重命名器边缘情况测试
"""

from __future__ import annotations

import pytest

from nas_photosync.media.renamer import PhotoRenamer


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
