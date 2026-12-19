"""
扫描器文件名安全校验测试

覆盖卡片目录项包含控制字符、ANSI ESC、反斜杠与 Windows 非法字符时，
扫描器跳过危险文件并对可打印非法字符做统一规范化。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from nas_photosync.media.scanner import PhotoScanner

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
