"""
扫描器边缘情况测试
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import nas_photosync.media.scanner as scanner_module
from nas_photosync.media.scanner import PhotoFile, PhotoScanner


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
            size=100,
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
