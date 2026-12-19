"""
重命名文件名校验与清洗测试

覆盖恶意/畸形原始文件名（控制字符、路径分隔符、引号、保留名、超长名）
在生成远端相对路径前的规范化与拒绝行为。
"""

from __future__ import annotations

import os
from datetime import datetime

import pytest

from nas_photosync.core.filenames import InvalidFilenameError
from nas_photosync.media.renamer import PhotoRenamer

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
            os.fsdecode(b"bad\xff.JPG"),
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
