"""
本地缓存暂存路径文件名安全测试

验证暂存入口会拒绝控制字符/路径分隔符，并对可打印非法字符与超长名做
跨平台规范化，确保暂存路径不携带危险字符且不超过 255 字节。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from nas_photosync.core.filenames import InvalidFilenameError
from nas_photosync.core.photo import PhotoFile
from nas_photosync.sync.cache import LocalCache


def _make_cache(tmp_path: Path) -> LocalCache:
    """创建测试缓存实例"""
    cache = LocalCache(
        str(tmp_path / "cache"),
        max_cache_size_gb=10.0,
        min_free_gb=0.0,
        check_ssd=False,
    )
    cache.create_session("session")
    return cache


def _make_photo(source: Path, filename: str) -> PhotoFile:
    """按源文件状态构造可自定义文件名的照片对象"""
    stat = source.stat()
    return PhotoFile(
        path=source,
        filename=filename,
        size=stat.st_size,
        modification_time=stat.st_mtime,
        modification_time_ns=stat.st_mtime_ns,
    )


class TestCacheFilenameSafety:
    """本地缓存文件名清洗与拒绝测试"""

    def test_staged_path_sanitizes_and_truncates_filename(self, tmp_path: Path) -> None:
        """暂存文件名替换危险字符并截断到字节上限"""
        cache = _make_cache(tmp_path)
        source = tmp_path / "src.JPG"
        source.write_bytes(b"photo-bytes")
        filename = 'bad"name:' + "A" * 300 + ".JPG"

        staged = cache.stage_photo(_make_photo(source, filename))
        cached = cache.commit_staged(staged)

        assert staged.staged_path.name.startswith("00001-bad_name_")
        assert len(staged.staged_path.name.encode("utf-8")) <= 255
        assert staged.staged_path.name.endswith(".JPG")
        assert '"' not in staged.staged_path.name
        assert ":" not in staged.staged_path.name
        assert staged.staged_path.exists()

        assert len(cached.filename.encode("utf-8")) <= 255
        assert '"' not in cached.filename
        assert ":" not in cached.filename
        assert cached.filename.endswith(".JPG")

    def test_normal_filename_is_preserved(self, tmp_path: Path) -> None:
        """合法文件名在暂存与返回结果中保持不变"""
        cache = _make_cache(tmp_path)
        source = tmp_path / "DSC_0001.JPG"
        source.write_bytes(b"photo-bytes")

        staged = cache.stage_photo(_make_photo(source, "DSC_0001.JPG"))
        cached = cache.commit_staged(staged)

        assert staged.staged_path.name == "00001-DSC_0001.JPG"
        assert cached.filename == "DSC_0001.JPG"

    @pytest.mark.parametrize(
        "filename",
        [
            "bad\nname.JPG",
            "bad\rname.JPG",
            "bad\x1bname.JPG",
            "evil\x00name.JPG",
            "../evil.JPG",
            "dir/evil.JPG",
            "dir\\evil.JPG",
        ],
    )
    def test_unsafe_filename_rejected_before_creating_part(
        self, tmp_path: Path, filename: str
    ) -> None:
        """控制字符与路径分隔符在暂存复制前拒绝，不留下 .part 文件"""
        cache = _make_cache(tmp_path)
        source = tmp_path / "safe-source.JPG"
        source.write_bytes(b"photo-bytes")

        with pytest.raises(InvalidFilenameError):
            cache.stage_photo(_make_photo(source, filename))

        session = cache.session_dir
        assert session is not None
        assert list(session.iterdir()) == []

    def test_surrogateescape_filename_rejected_before_copy(
        self, tmp_path: Path
    ) -> None:
        """非法 UTF-8 字节解码出的代理项文件名被拒绝而非触发编码崩溃"""
        cache = _make_cache(tmp_path)
        source = tmp_path / "safe-source.JPG"
        source.write_bytes(b"photo-bytes")
        filename = os.fsdecode(b"bad\xff.JPG")

        with pytest.raises(InvalidFilenameError):
            cache.stage_photo(_make_photo(source, filename))

        session = cache.session_dir
        assert session is not None
        assert list(session.iterdir()) == []
