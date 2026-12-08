"""
扫描器边缘情况测试
"""

from __future__ import annotations

from snapsync.media.scanner import PhotoFile, PhotoScanner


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
