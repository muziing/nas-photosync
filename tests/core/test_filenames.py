"""
文件名规范化与安全校验测试

覆盖控制字符拒绝、路径分隔符拒绝、Windows 非法字符替换、保留设备名、
尾随空格/点处理与超长文件名截断。
"""

from __future__ import annotations

import os
import re

import pytest

from nas_photosync.core.filenames import (
    MAX_FILENAME_BYTES,
    InvalidFilenameError,
    InvalidHostIdError,
    contains_control_character,
    escape_control_characters,
    is_control_character,
    sanitize_filename,
    validate_basename,
    validate_host_id,
)


def _invalid_utf8_name() -> str:
    """返回跨平台的非法 UTF-8 代理项名称（Windows 无法 fsdecode 非法字节）"""
    if os.name == "posix":
        return os.fsdecode(b"bad\xff.JPG")
    return "bad\udcff.JPG"


class TestControlCharacters:
    """控制字符判定测试"""

    @pytest.mark.parametrize(
        "char",
        ["\n", "\r", "\0", "\x1b", "\x7f", "\x85", "\u2028", "\u2029"],
    )
    def test_detects_control_and_line_separators(self, char: str) -> None:
        """C0/C1/DEL 与 Unicode 行分隔符均视为控制字符"""
        assert is_control_character(char) is True

    def test_allows_regular_printable_characters(self) -> None:
        """可打印字符（含中文与单引号）不是控制字符"""
        assert is_control_character("A") is False
        assert is_control_character("'") is False
        assert is_control_character("照") is False
        assert is_control_character("\ue000") is False

    def test_detects_surrogateescape_characters(self) -> None:
        """非法 UTF-8 字节解码出的 surrogateescape 代理项视为非法字符"""
        assert is_control_character("\ud800") is True
        assert is_control_character("\udcff") is True
        assert is_control_character("\udfff") is True
        assert contains_control_character(_invalid_utf8_name()) is True

    def test_contains_control_character(self) -> None:
        """整串检查命中任意控制字符即返回 True"""
        assert contains_control_character("safe.JPG") is False
        assert contains_control_character("bad\nname.JPG") is True
        assert contains_control_character("evil\x1b[31m.JPG") is True


class TestEscapeControlCharacters:
    """终端/日志输出文本转义测试"""

    def test_keeps_readable_paths_unchanged(self) -> None:
        """普通文件名、中文与 Windows 反斜杠路径保持可读"""
        assert escape_control_characters("DSC_0001.JPG") == "DSC_0001.JPG"
        assert escape_control_characters("照片 01.JPG") == "照片 01.JPG"
        assert (
            escape_control_characters(r"C:\Users\照片\a b.jpg")
            == r"C:\Users\照片\a b.jpg"
        )

    def test_escapes_common_control_characters(self) -> None:
        """换行、回车、制表符与 C0/C1 控制字符转义为可见序列"""
        text = "a\nb\rc\td\x00e\x1b[31mf\x7fg\x85h"
        assert (
            escape_control_characters(text)
            == "a\\nb\\rc\\td\\x00e\\x1b[31mf\\x7fg\\x85h"
        )

    def test_escapes_line_separators_surrogates_and_format_characters(self) -> None:
        """行分隔符、代理项、双向覆盖符与辅助平面格式字符均可安全输出"""
        assert escape_control_characters("\u2028\u2029") == "\\u2028\\u2029"
        assert escape_control_characters("\udcff") == "\\udcff"
        assert escape_control_characters("a\u202eb") == "a\\u202eb"
        assert escape_control_characters("\U000e0001") == "\\U000e0001"

    def test_escaped_text_has_no_raw_control_characters(self) -> None:
        """转义结果不包含原始控制字符、代理项或格式控制字符"""
        escaped = escape_control_characters(
            "bad\x1b[31m\r\n\tname\udcff\u202e\u2028\U000e0001"
        )
        assert "\x1b" not in escaped
        assert "\r" not in escaped
        assert "\n" not in escaped
        assert "\t" not in escaped
        assert not contains_control_character(escaped)


class TestValidateBasename:
    """严格 basename 校验测试"""

    def test_accepts_regular_names(self) -> None:
        """普通文件名原样返回"""
        assert validate_basename("DSC_0001.JPG") == "DSC_0001.JPG"
        assert validate_basename("照片 01.JPG") == "照片 01.JPG"

    @pytest.mark.parametrize(
        "name",
        ["", ".", "..", "dir/file.JPG", "dir\\file.JPG", "a\nb.JPG", "a\x00b.JPG"],
    )
    def test_rejects_dangerous_names(self, name: str) -> None:
        """空名、路径特殊项、分隔符与控制字符全部拒绝"""
        with pytest.raises(InvalidFilenameError):
            validate_basename(name)

    @pytest.mark.parametrize(
        "name",
        ["\ud800", _invalid_utf8_name()],
    )
    def test_rejects_surrogateescape_names(self, name: str) -> None:
        """代理项字符不会被 encode("utf-8") 崩溃，而是统一按非法名拒绝"""
        with pytest.raises(InvalidFilenameError):
            validate_basename(name)
        with pytest.raises(InvalidFilenameError):
            sanitize_filename(name)


class TestSanitizeFilename:
    """文件名规范化测试"""

    def test_regular_name_unchanged(self) -> None:
        """合法文件名保持原样"""
        assert sanitize_filename("DSC_0001.JPG") == "DSC_0001.JPG"
        assert sanitize_filename("照片's.JPG") == "照片's.JPG"

    @pytest.mark.parametrize("char", [":", "<", ">", '"', "|", "?", "*", "[", "]"])
    def test_replaces_illegal_and_glob_characters(self, char: str) -> None:
        """Windows 非法字符与 SFTP glob 通配符统一替换为下划线"""
        result = sanitize_filename(f"a{char}b.JPG")
        assert result == "a_b.JPG"
        assert char not in result

    def test_replaces_bracket_glob_characters(self) -> None:
        """方括号成对出现时同样逐个替换，避免与目标端规则不一致"""
        result = sanitize_filename("photo[1].JPG")
        assert result == "photo_1_.JPG"
        assert "[" not in result
        assert "]" not in result

    def test_strips_trailing_spaces_and_dots(self) -> None:
        """去掉尾随空格与点，避免 Windows 静默改写"""
        assert sanitize_filename("DSC_0001.JPG  ") == "DSC_0001.JPG"
        assert sanitize_filename("DSC_0001.JPG.") == "DSC_0001.JPG"
        assert sanitize_filename("DSC_0001.JPG . .") == "DSC_0001.JPG"

    def test_replaces_ads_colon(self) -> None:
        """冒号（Windows ADS 分隔符）替换为下划线"""
        assert sanitize_filename("photo:stream.JPG") == "photo_stream.JPG"
        assert ":" not in sanitize_filename("photo:stream.JPG")

    def test_reserved_name_with_trailing_space_and_dot(self) -> None:
        """保留设备名在清理尾随空格/点后仍加下划线前缀"""
        assert sanitize_filename("NUL.txt... ") == "_NUL.txt"
        assert sanitize_filename("con .JPG.") == "_con .JPG"

    @pytest.mark.parametrize("name", ["...", " . ", "   "])
    def test_rejects_name_empty_after_normalization(self, name: str) -> None:
        """规范化后为空的名称拒绝"""
        with pytest.raises(InvalidFilenameError, match="empty after normalization"):
            sanitize_filename(name)

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("CON", "_CON"),
            ("con.JPG", "_con.JPG"),
            ("NUL.txt", "_NUL.txt"),
            ("COM1.JPG", "_COM1.JPG"),
            ("lpt9", "_lpt9"),
            ("CON .JPG", "_CON .JPG"),
            ("CONIN$", "_CONIN$"),
            ("CONOUT$.JPG", "_CONOUT$.JPG"),
            ("COM10.JPG", "COM10.JPG"),
            ("console.JPG", "console.JPG"),
        ],
    )
    def test_handles_windows_reserved_names(self, name: str, expected: str) -> None:
        """Windows 保留设备名加下划线前缀，普通近似名不变"""
        assert sanitize_filename(name) == expected

    @pytest.mark.parametrize(
        "name",
        ["bad\nname.JPG", "bad\rname.JPG", "bad\x00name.JPG", "bad\x1b[0m.JPG"],
    )
    def test_rejects_control_characters(self, name: str) -> None:
        """控制字符与 ANSI ESC 直接拒绝"""
        with pytest.raises(InvalidFilenameError, match="control character"):
            sanitize_filename(name)

    @pytest.mark.parametrize("name", ["../evil.JPG", "dir/evil.JPG", "dir\\x.JPG"])
    def test_rejects_path_traversal_and_separators(self, name: str) -> None:
        """路径分隔与 .. 组成的名称直接拒绝"""
        with pytest.raises(InvalidFilenameError):
            sanitize_filename(name)

    def test_rejects_non_positive_max_bytes(self) -> None:
        """max_bytes 必须为正整数"""
        with pytest.raises(ValueError, match="max_bytes must be positive"):
            sanitize_filename("a.JPG", max_bytes=0)

    def test_truncates_long_name_preserving_extension(self) -> None:
        """超长文件名按字节截断、保留扩展名且结果确定"""
        long_name = "DSC_" + "A" * 400 + ".JPG"
        result = sanitize_filename(long_name, max_bytes=64)

        assert len(result.encode("utf-8")) <= 64
        assert result.endswith(".JPG")
        assert result == sanitize_filename(long_name, max_bytes=64)
        assert result != sanitize_filename("DSC_" + "B" * 400 + ".JPG", max_bytes=64)

    def test_truncates_without_extension(self) -> None:
        """没有扩展名时保留摘要后缀"""
        result = sanitize_filename("A" * 300, max_bytes=32)
        assert len(result.encode("utf-8")) == 32
        assert re.fullmatch(r"A{23}-[0-9a-f]{8}", result)

    def test_truncates_multibyte_characters_safely(self) -> None:
        """UTF-8 多字节字符截断不会产生半个字符"""
        result = sanitize_filename("照片" * 100 + ".JPG", max_bytes=25)
        assert len(result.encode("utf-8")) <= 25
        assert result.endswith(".JPG")
        assert result.encode("utf-8").decode("utf-8") == result

    def test_truncates_when_extension_exceeds_budget(self) -> None:
        """极小的字节预算下放弃扩展名并硬截断摘要"""
        result = sanitize_filename("A" * 50 + ".verylongextension", max_bytes=9)
        assert len(result.encode("utf-8")) <= 9
        assert result.startswith("-")

        tiny = sanitize_filename("A" * 50 + ".longext", max_bytes=5)
        assert len(tiny.encode("utf-8")) == 5
        assert re.fullmatch(r"-[0-9a-f]{4}", tiny)

    def test_truncates_when_short_stem_and_long_extension(self) -> None:
        """主名很短但扩展名过长时保留完整主名与摘要后缀"""
        result = sanitize_filename("a.verylongextension", max_bytes=12)
        assert len(result.encode("utf-8")) <= 12
        assert re.fullmatch(r"a-[0-9a-f]{8}", result)

    def test_default_limit_is_255_bytes(self) -> None:
        """默认上限为 255 字节"""
        result = sanitize_filename("A" * 400 + ".JPG")
        assert MAX_FILENAME_BYTES == 255
        assert len(result.encode("utf-8")) <= 255
        assert result.endswith(".JPG")

    def test_combination_of_replacements_and_truncation(self) -> None:
        """非法字符替换、尾随清理与截断可以组合生效"""
        result = sanitize_filename("CON.bad:name?.JPG...   ", max_bytes=48)
        assert result == "_CON.bad_name_.JPG"
        assert ":" not in result
        assert not result.endswith(".")
        assert len(result.encode("utf-8")) <= 48

    def test_multibyte_long_extension_respects_byte_budget(self) -> None:
        """超长多字节扩展名在任意预算下都不突破 UTF-8 字节上限"""
        for max_bytes in (9, 10, 11, 12, 13, 25):
            result = sanitize_filename("a." + "照" * 20, max_bytes=max_bytes)
            assert len(result.encode("utf-8")) <= max_bytes
            assert result


class TestValidateHostId:
    """主机标识校验测试"""

    @pytest.mark.parametrize(
        "value",
        ["a", "host-1", "host_a.b", "A" * 64, "abc.def-ghi_jkl"],
    )
    def test_accepts_valid_host_ids(self, value: str) -> None:
        """字母、数字、点、下划线、连字符且非路径特殊项均通过"""
        assert validate_host_id(value) == value

    @pytest.mark.parametrize(
        "value",
        [
            "",
            ".",
            "..",
            "a/b",
            "a\\b",
            "bad name",
            "a:b",
            "A" * 65,
            "bad\nname",
            "bad\x00name",
            "中文",
            "\ud800",
        ],
    )
    def test_rejects_invalid_host_ids(self, value: str) -> None:
        """空值、路径特殊项、非法字符、超长与代理项全部拒绝"""
        with pytest.raises(InvalidHostIdError):
            validate_host_id(value)
