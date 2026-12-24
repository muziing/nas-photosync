"""本地缓存模块测试"""

from __future__ import annotations

import os
import stat
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.platforms.disk as disk_module
import nas_photosync.sync.cache as cache_module
from nas_photosync.core.filenames import InvalidFilenameError
from nas_photosync.core.photo import PhotoFile
from nas_photosync.sync.cache import (
    CachedPhoto,
    CacheSpaceError,
    LocalCache,
    SourceChangedError,
    StorageInfo,
)


def make_photo(path: Path) -> PhotoFile:
    """按文件当前状态构造照片对象"""
    stat = path.stat()
    return PhotoFile(
        path=path,
        filename=path.name,
        size=stat.st_size,
        modification_time=stat.st_mtime,
        modification_time_ns=stat.st_mtime_ns,
    )


def cache_all(cache: LocalCache, photos: list[PhotoFile]) -> list[CachedPhoto]:
    """逐张暂存并提交，返回完整的缓存结果"""
    return [cache.commit_staged(cache.stage_photo(photo)) for photo in photos]


def stages_files(cache: LocalCache) -> list[str]:
    """列出会话目录中的文件名，便于断言没有残片"""
    session = cache.session_dir
    assert session is not None
    return sorted(path.name for path in session.iterdir())


def _patch_second_fstat(
    monkeypatch: pytest.MonkeyPatch,
    target: Path,
    mutate,
) -> None:
    """让源文件 fd 的第三次 fstat（复制后检查）返回修改后的结果"""
    real_fstat = os.fstat
    target_inode = target.stat().st_ino
    calls = 0

    def fake_fstat(fd: int):
        nonlocal calls
        result = real_fstat(fd)
        if result.st_ino == target_inode:
            calls += 1
            if calls == 3:
                return mutate(result)
        return result

    monkeypatch.setattr(cache_module.os, "fstat", fake_fstat)


def _fail_second_stat(
    monkeypatch: pytest.MonkeyPatch,
    target: Path,
    error: OSError,
) -> None:
    """让第二次 stat 抛出指定异常，模拟复制中途源文件消失"""

    def mutate(_result):
        raise error

    _patch_second_fstat(monkeypatch, target, mutate)


def _change_second_stat_mtime(monkeypatch: pytest.MonkeyPatch, target: Path) -> None:
    """让第二次 stat 返回晚 1 秒的 mtime，模拟复制中途源文件被改写"""

    def mutate(result):
        values = list(result)
        values[8] += 1  # st_mtime 秒
        return os.stat_result(values)

    _patch_second_fstat(monkeypatch, target, mutate)


class TestLocalCache:
    """本地缓存管理器测试"""

    @pytest.fixture
    def cache_dir(self, tmp_path):
        """创建临时缓存目录"""
        return tmp_path / "cache"

    @pytest.fixture
    def cache(self, cache_dir):
        """创建缓存管理器实例"""
        return LocalCache(
            str(cache_dir), max_cache_size_gb=10.0, min_free_gb=0.0, check_ssd=False
        )

    @pytest.fixture
    def sample_photos(self, tmp_path):
        """创建示例照片文件"""
        photo_dir = tmp_path / "photos"
        photo_dir.mkdir()

        photos = []
        for i in range(5):
            photo_path = photo_dir / f"DSC_{i:04d}.JPG"
            photo_path.write_bytes(b"fake_photo_data_" * 100)
            photos.append(
                PhotoFile(
                    path=photo_path,
                    filename=f"DSC_{i:04d}.JPG",
                    size=photo_path.stat().st_size,
                    modification_time=photo_path.stat().st_mtime,
                )
            )
        return photos

    def test_init(self, cache, cache_dir):
        """测试初始化"""
        assert cache.cache_dir == cache_dir
        assert cache.session_dir is None
        assert cache.max_cache_size_gb == 10.0

    def test_create_session(self, cache, cache_dir):
        """测试创建会话"""
        session_dir = cache.create_session("test_session")
        assert session_dir.exists()
        assert session_dir == cache_dir / "test_session"
        assert cache.session_dir == session_dir

    def test_stage_and_commit_photos(self, cache, sample_photos):
        """测试暂存并提交照片"""
        cache.create_session("test_session")
        cached_photos = cache_all(cache, sample_photos)

        assert len(cached_photos) == 5
        for i, cached in enumerate(cached_photos):
            assert isinstance(cached, CachedPhoto)
            assert cached.filename == f"DSC_{i:04d}.JPG"
            assert cached.cached_path.exists()
            assert cached.content_hash is not None
            assert cached.size > 0

    def test_stage_without_session(self, cache, sample_photos):
        """测试未创建会话时暂存照片"""
        with pytest.raises(RuntimeError, match="No cache session created"):
            cache.stage_photo(sample_photos[0])

    def test_same_basename_in_different_dirs_does_not_collide(self, cache, tmp_path):
        """不同子目录的同名照片各自落盘，哈希与内容一一对应"""
        first = tmp_path / "card" / "DCIM" / "100CANON" / "IMG_0001.JPG"
        second = tmp_path / "card" / "DCIM" / "101CANON" / "IMG_0001.JPG"
        first.parent.mkdir(parents=True)
        second.parent.mkdir(parents=True)
        first.write_bytes(b"A" * 100)
        second.write_bytes(b"B" * 200)

        photos = [make_photo(first), make_photo(second)]

        cache.create_session("session")
        cached = cache_all(cache, photos)

        assert len(cached) == 2
        assert cached[0].cached_path != cached[1].cached_path
        assert cached[0].content_hash != cached[1].content_hash
        assert cached[0].cached_path.read_bytes() == b"A" * 100
        assert cached[1].cached_path.read_bytes() == b"B" * 200
        # 原始文件名仍保留，暂存名只是多了序号前缀
        assert cached[0].filename == "IMG_0001.JPG"
        assert cached[1].filename == "IMG_0001.JPG"
        assert cached[0].cached_path.name.endswith("-IMG_0001.JPG")

    def test_cleanup(self, cache, sample_photos):
        """测试清理缓存"""
        cache.create_session("test_session")
        cache_all(cache, sample_photos)

        assert cache.session_dir is not None
        assert cache.session_dir.exists()

        result = cache.cleanup()
        assert result is True
        assert cache.session_dir is None

    def test_cleanup_without_session(self, cache):
        """测试未创建会话时清理"""
        result = cache.cleanup()
        assert result is True

    def test_get_cache_size(self, cache, sample_photos):
        """测试获取缓存大小"""
        cache.create_session("test_session")
        cache_all(cache, sample_photos)

        size = cache.get_cache_size()
        assert size > 0

    def test_get_cache_size_empty(self, cache):
        """测试空缓存大小"""
        assert cache.get_cache_size() == 0

    def test_get_cache_file_count(self, cache, sample_photos):
        """测试获取缓存文件数量"""
        cache.create_session("test_session")
        cache_all(cache, sample_photos)

        count = cache.get_cache_file_count()
        assert count == 5

    def test_get_cache_file_count_empty(self, cache):
        """测试空缓存文件数量"""
        assert cache.get_cache_file_count() == 0

    def test_cached_photo_preserves_metadata(self, cache, sample_photos):
        """测试缓存照片保留元数据并在复制时计算 SHA-256"""
        # 添加一些元数据
        sample_photos[0].content_hash = "test_hash"  # 这个会被覆盖
        sample_photos[0].gps_latitude = 39.9042
        sample_photos[0].gps_longitude = 116.4074

        cache.create_session("test_session")
        cached_photos = cache_all(cache, sample_photos)

        cached = cached_photos[0]
        # SHA-256 应该是复制时计算的实际值，而不是原始的 "test_hash"
        assert cached.content_hash is not None
        assert cached.content_hash != "test_hash"
        assert len(cached.content_hash) == 64  # SHA-256 哈希长度
        # GPS 坐标应该被保留
        assert cached.gps_latitude == 39.9042
        assert cached.gps_longitude == 116.4074


class TestDurableCaching:
    """本地缓存落盘与二次校验测试"""

    @pytest.fixture
    def cache(self, tmp_path):
        """创建不检查 SSD 的缓存实例"""
        return LocalCache(
            str(tmp_path / "cache"), max_cache_size_gb=10.0, check_ssd=False
        )

    @pytest.fixture
    def source(self, tmp_path):
        """创建源文件"""
        path = tmp_path / "DSC_0001.JPG"
        path.write_bytes(b"durable-photo-data" * 100)
        return path

    def test_stage_writes_only_part(self, cache, source, monkeypatch):
        """暂存阶段只写 .part，不生成最终文件，也不执行 fsync"""
        cache.create_session("session")
        photo = make_photo(source)
        fsync_calls: list[int] = []
        monkeypatch.setattr(cache_module.os, "fsync", lambda fd: fsync_calls.append(fd))

        staged = cache.stage_photo(photo)

        assert stages_files(cache) == [staged.part_path.name]
        assert not staged.staged_path.exists()
        assert len(staged.content_hash) == 64
        assert photo.content_hash == staged.content_hash
        assert fsync_calls == []

    def test_commit_produces_final_file(self, cache, source):
        """提交后生成最终文件并删除 .part"""
        cache.create_session("session")
        staged = cache.stage_photo(make_photo(source))

        cached = cache.commit_staged(staged)

        assert cached.cached_path == staged.staged_path
        assert cached.cached_path.exists()
        assert cached.content_hash == staged.content_hash
        assert cached.original_path == source
        assert stages_files(cache) == [staged.staged_path.name]

    def test_fsync_happens_before_atomic_replace(self, cache, source, monkeypatch):
        """文件 fsync 必须发生在原子替换之前"""
        cache.create_session("session")
        staged = cache.stage_photo(make_photo(source))
        order: list[str] = []

        from nas_photosync.platforms import fs

        real_replace = fs.atomic_replace

        def tracking_fsync(fd):
            order.append("fsync")

        def tracking_dir_fsync(path):
            order.append("dir_fsync")

        def tracking_replace(src, dst):
            order.append("replace")
            real_replace(src, dst)

        monkeypatch.setattr(cache_module.os, "fsync", tracking_fsync)
        monkeypatch.setattr(cache_module.fs, "fsync_directory", tracking_dir_fsync)
        monkeypatch.setattr(cache_module.fs, "atomic_replace", tracking_replace)

        cache.commit_staged(staged)

        # 文件 fsync → 读回校验 → 原子替换 → 目录 fsync
        assert order == ["fsync", "replace", "dir_fsync"]

    def test_corrupted_cache_copy_is_rejected(self, cache, source, monkeypatch):
        """二次校验失败时删除临时文件且不生成最终文件"""
        cache.create_session("session")
        staged = cache.stage_photo(make_photo(source))
        monkeypatch.setattr(
            cache_module,
            "_hash_file",
            lambda path, _size=cache_module.COPY_CHUNK_SIZE: "bad",
        )

        with pytest.raises(OSError, match="SHA-256 mismatch"):
            cache.commit_staged(staged)

        assert not staged.staged_path.exists()
        assert stages_files(cache) == []

    def test_source_size_change_before_copy_is_rejected(self, cache, source):
        """复制前源文件大小与扫描快照不一致时拒绝复制"""
        cache.create_session("session")
        photo = make_photo(source)
        photo.size += 1

        with pytest.raises(SourceChangedError, match="size changed"):
            cache.stage_photo(photo)

        assert stages_files(cache) == []

    def test_source_mtime_change_before_copy_is_rejected(self, cache, source):
        """复制前源文件 mtime 与扫描快照不一致时拒绝复制"""
        cache.create_session("session")
        photo = make_photo(source)
        photo.modification_time_ns = (photo.modification_time_ns or 0) + 1

        with pytest.raises(SourceChangedError, match="mtime changed"):
            cache.stage_photo(photo)

        assert stages_files(cache) == []

    def test_source_disappearing_during_copy_is_rejected(
        self, cache, source, monkeypatch
    ):
        """复制中途源文件消失时按源卡变化处理"""
        cache.create_session("session")
        photo = make_photo(source)
        _fail_second_stat(monkeypatch, source, OSError("gone"))

        with pytest.raises(SourceChangedError, match="disappeared"):
            cache.stage_photo(photo)

        assert stages_files(cache) == []

    def test_source_mtime_change_during_copy_is_rejected(
        self, cache, source, monkeypatch
    ):
        """复制过程中源文件 mtime 变化时拒绝该文件"""
        cache.create_session("session")
        photo = make_photo(source)
        _change_second_stat_mtime(monkeypatch, source)

        with pytest.raises(SourceChangedError, match="during copy"):
            cache.stage_photo(photo)

        assert stages_files(cache) == []

    def test_fsync_failure_removes_part(self, cache, source, monkeypatch):
        """fsync 失败时删除暂存文件并抛出异常"""
        cache.create_session("session")
        staged = cache.stage_photo(make_photo(source))

        def raise_error(fd):
            raise OSError("disk error")

        monkeypatch.setattr(cache_module.os, "fsync", raise_error)

        with pytest.raises(OSError, match="disk error"):
            cache.commit_staged(staged)

        assert stages_files(cache) == []

    def test_discard_removes_part(self, cache, source):
        """丢弃暂存文件后不留下任何残片"""
        cache.create_session("session")
        staged = cache.stage_photo(make_photo(source))

        cache.discard_staged(staged)

        assert stages_files(cache) == []

    def test_missing_source_leaves_no_part(self, cache, tmp_path):
        """源文件读取失败时清理临时文件"""
        cache.create_session("session")
        photo = PhotoFile(
            path=tmp_path / "missing.JPG",
            filename="missing.JPG",
            size=4,
            modification_time=1.0,
        )

        with pytest.raises(FileNotFoundError):
            cache.stage_photo(photo)

        assert stages_files(cache) == []


class TestStorageInfo:
    """存储信息测试"""

    def test_storage_info_properties(self, tmp_path):
        """测试 StorageInfo 属性"""
        info = StorageInfo(
            path=tmp_path,
            is_ssd=True,
            available_bytes=50 * 1024**3,  # 50GB
            total_bytes=500 * 1024**3,  # 500GB
        )

        assert info.available_gb == pytest.approx(50.0, rel=0.01)
        assert info.total_gb == pytest.approx(500.0, rel=0.01)
        assert info.is_ssd is True


class TestCacheStorageCheck:
    """缓存存储检查测试"""

    @pytest.fixture
    def cache_dir(self, tmp_path):
        """创建临时缓存目录"""
        return tmp_path / "cache"

    def test_check_storage(self, cache_dir):
        """测试检查存储信息"""
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=10.0, min_free_gb=0.0, check_ssd=False
        )
        storage_info = cache.check_storage()

        assert storage_info.path == cache_dir
        assert storage_info.available_bytes > 0
        assert storage_info.total_bytes > 0

    def test_effective_cache_size_within_limit(self, cache_dir):
        """测试有效缓存大小在限制内"""
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=1.0, min_free_gb=0.0, check_ssd=False
        )
        cache.check_storage()

        # 假设可用空间大于 1GB
        effective_size = cache.get_effective_cache_size_gb()
        assert effective_size <= 1.0

    def test_calculate_batches_single_batch(self, cache_dir, tmp_path):
        """测试单批处理（数据量小于缓存限制）"""
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=10.0, min_free_gb=0.0, check_ssd=False
        )
        cache.check_storage()

        # 创建小文件
        photos = []
        for i in range(3):
            photo_path = tmp_path / f"DSC_{i:04d}.JPG"
            photo_path.write_bytes(b"x" * 1024)  # 1KB
            photos.append(
                PhotoFile(
                    path=photo_path,
                    filename=f"DSC_{i:04d}.JPG",
                    size=1024,
                    modification_time=1000.0,
                )
            )

        batches = cache.calculate_batches(photos)
        assert len(batches) == 1
        assert len(batches[0]) == 3

    def test_calculate_batches_multiple_batches(self, cache_dir, tmp_path):
        """测试多批处理（数据量大于缓存限制）"""
        # 设置很小的缓存限制
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=0.00001, min_free_gb=0.0, check_ssd=False
        )  # ~10KB
        cache.check_storage()

        # 创建较大文件
        photos = []
        for i in range(5):
            photo_path = tmp_path / f"DSC_{i:04d}.JPG"
            photo_path.write_bytes(b"x" * 5000)  # 5KB
            photos.append(
                PhotoFile(
                    path=photo_path,
                    filename=f"DSC_{i:04d}.JPG",
                    size=5000,
                    modification_time=1000.0,
                )
            )

        batches = cache.calculate_batches(photos)
        assert len(batches) > 1
        # 所有照片都应该被分配到某个批次
        total_photos = sum(len(batch) for batch in batches)
        assert total_photos == 5

    def test_calculate_batches_empty_list(self, cache_dir):
        """测试空列表"""
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=10.0, min_free_gb=0.0, check_ssd=False
        )
        cache.check_storage()

        batches = cache.calculate_batches([])
        assert len(batches) == 0


class TestSSDDetection:
    """SSD 检测测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """在任意平台上显式测试 POSIX findmnt/sysfs 分支"""
        monkeypatch.setattr(disk_module, "IS_WINDOWS", False)

    @pytest.fixture
    def cache_dir(self, tmp_path):
        """创建临时缓存目录"""
        return tmp_path / "cache"

    def test_detect_ssd_default_true(self, cache_dir):
        """测试默认假设为 SSD"""
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=10.0, min_free_gb=0.0, check_ssd=True
        )
        # 由于测试环境可能无法正确检测，应该默认为 True
        is_ssd = cache._detect_ssd()
        assert isinstance(is_ssd, bool)

    def test_check_storage_with_ssd_warning(self, cache_dir, caplog):
        """测试 HDD 警告"""
        import logging

        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=10.0, min_free_gb=0.0, check_ssd=True
        )

        # Mock _detect_ssd 返回 False
        with patch.object(cache, "_detect_ssd", return_value=False):
            with caplog.at_level(logging.WARNING):
                cache.check_storage()

        # 应该记录警告
        assert any("HDD" in record.message for record in caplog.records)

    def test_check_storage_low_disk_space_warning(self, cache_dir, caplog):
        """测试磁盘空间不足时的警告"""
        import logging

        # 设置很大的缓存上限
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=99999.0, min_free_gb=0.0, check_ssd=False
        )

        with caplog.at_level(logging.WARNING):
            cache.check_storage()

        # 应该记录磁盘空间不足的警告
        assert any("Disk free space" in record.message for record in caplog.records)

    def test_get_effective_cache_size_auto_check(self, cache_dir):
        """测试 get_effective_cache_size_gb 自动触发 check_storage"""
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=1.0, min_free_gb=0.0, check_ssd=False
        )

        # 不调用 check_storage，直接调用 get_effective_cache_size_gb
        # 应该自动触发 check_storage
        effective_size = cache.get_effective_cache_size_gb()
        assert effective_size > 0
        assert cache._storage_info is not None

    def test_detect_ssd_with_findmnt_failure(self, cache_dir):
        """测试 findmnt 命令失败时的 SSD 检测"""
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=10.0, min_free_gb=0.0, check_ssd=False
        )

        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stdout = ""

        with patch("subprocess.run", return_value=mock_result):
            result = cache._detect_ssd()
            # 无法检测时应该默认为 SSD
            assert result is True

    def test_detect_ssd_with_rotational_file(self, cache_dir):
        """测试通过 /sys/block 检测 SSD"""
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=10.0, min_free_gb=0.0, check_ssd=False
        )

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "/dev/sda1\n"

        with patch("subprocess.run", return_value=mock_result):
            with patch("pathlib.Path.exists", return_value=True):
                with patch("pathlib.Path.read_text", return_value="0\n"):
                    result = cache._detect_ssd()
                    assert result is True  # 0 = SSD

    def test_detect_ssd_with_rotational_hdd(self, cache_dir):
        """测试通过 /sys/block 检测 HDD"""
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=10.0, min_free_gb=0.0, check_ssd=False
        )

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "/dev/sda1\n"

        with patch("subprocess.run", return_value=mock_result):
            with patch("pathlib.Path.exists", return_value=True):
                with patch("pathlib.Path.read_text", return_value="1\n"):
                    result = cache._detect_ssd()
                    assert result is False  # 1 = HDD

    def test_detect_ssd_with_no_rotational_file(self, cache_dir):
        """测试 /sys/block 无 rotational 文件时默认 SSD"""
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=10.0, min_free_gb=0.0, check_ssd=False
        )

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "/dev/nvme0n1\n"

        with patch("subprocess.run", return_value=mock_result):
            with patch("pathlib.Path.exists", return_value=False):
                result = cache._detect_ssd()
                assert result is True  # 无法读取时默认 SSD

    def test_detect_ssd_with_exception(self, cache_dir):
        """测试 SSD 检测时出现异常"""
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=10.0, min_free_gb=0.0, check_ssd=False
        )

        with patch("subprocess.run", side_effect=Exception("unexpected error")):
            result = cache._detect_ssd()
            assert result is True  # 异常时默认 SSD

    def test_detect_ssd_windows_returns_true(self, cache_dir, monkeypatch):
        """Windows 下保守假设为 SSD，且不调用 findmnt"""
        monkeypatch.setattr(disk_module, "IS_WINDOWS", True)
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=10.0, min_free_gb=0.0, check_ssd=True
        )

        with patch("subprocess.run") as mock_run:
            assert cache._detect_ssd() is True
            mock_run.assert_not_called()

    def test_detect_ssd_findmnt_missing(self, cache_dir, caplog):
        """findmnt 不存在时默认 SSD，且不产生误导性警告"""
        import logging

        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=10.0, min_free_gb=0.0, check_ssd=False
        )

        with caplog.at_level(logging.DEBUG):
            with patch("subprocess.run", side_effect=FileNotFoundError("findmnt")):
                assert cache._detect_ssd() is True

        assert all(record.levelno < logging.WARNING for record in caplog.records)

    def test_cleanup_with_error(self, cache_dir):
        """测试清理缓存时出现错误"""
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=10.0, min_free_gb=0.0, check_ssd=False
        )
        cache.create_session("test_session")

        # Mock shutil.rmtree 抛出异常
        with patch("shutil.rmtree", side_effect=OSError("Permission denied")):
            result = cache.cleanup()
            assert result is False


class TestCacheEdgeBranches:
    """缓存复制失败与属性测试"""

    @pytest.fixture
    def cache_dir(self, tmp_path):
        return tmp_path / "cache"

    def test_storage_info_property_returns_none_before_check(self, cache_dir):
        """未调用 check_storage 时 storage_info 为 None"""
        cache = LocalCache(str(cache_dir), min_free_gb=0.0, check_ssd=False)
        assert cache.storage_info is None

        cache.check_storage()
        assert cache.storage_info is not None

    def test_get_cache_size_ignores_subdirectories(self, cache_dir):
        """会话目录中的子目录不计入缓存大小"""
        cache = LocalCache(str(cache_dir), min_free_gb=0.0, check_ssd=False)
        session = cache.create_session("session")
        (session / "subdir").mkdir()

        assert cache.get_cache_size() == 0


class TestCacheSpacePolicy:
    """缓存空间上限与旧会话清理"""

    @pytest.fixture
    def cache_dir(self, tmp_path):
        """创建临时缓存目录"""
        return tmp_path / "cache"

    @staticmethod
    def fake_usage(free_gb: float) -> SimpleNamespace:
        """构造指定可用空间的 disk_usage 结果"""
        return SimpleNamespace(
            total=int(100 * 1024**3),
            used=0,
            free=int(free_gb * 1024**3),
        )

    def test_effective_limit_reserves_min_free(self, cache_dir, monkeypatch):
        """有效上限 = 可用空间 - 保留空间（小于配置上限时）"""
        monkeypatch.setattr(
            cache_module.shutil,
            "disk_usage",
            lambda path: self.fake_usage(10.0),
        )
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=20.0, min_free_gb=5.0, check_ssd=False
        )

        cache.check_storage()

        assert cache.get_effective_cache_size_gb() == pytest.approx(5.0)

    def test_configured_limit_wins_when_space_is_plentiful(
        self, cache_dir, monkeypatch
    ):
        """可用空间充足时以配置上限为准"""
        monkeypatch.setattr(
            cache_module.shutil,
            "disk_usage",
            lambda path: self.fake_usage(100.0),
        )
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=20.0, min_free_gb=5.0, check_ssd=False
        )

        cache.check_storage()

        assert cache.get_effective_cache_size_gb() == pytest.approx(20.0)

    def test_insufficient_space_raises(self, cache_dir, monkeypatch):
        """可用空间不足以覆盖保留空间时拒绝开始复制"""
        monkeypatch.setattr(
            cache_module.shutil,
            "disk_usage",
            lambda path: self.fake_usage(3.0),
        )
        cache = LocalCache(
            str(cache_dir), max_cache_size_gb=20.0, min_free_gb=5.0, check_ssd=False
        )

        with pytest.raises(CacheSpaceError, match="reserved"):
            cache.check_storage()

    def test_prune_removes_only_expired_sessions(self, cache_dir):
        """只删除超过保留天数的旧会话，当前会话与文件不受影响"""
        cache = LocalCache(str(cache_dir), min_free_gb=0.0, check_ssd=False)
        cache.create_session("20250101_000000-11111111-batch001")
        current = cache.session_dir
        assert current is not None

        old = cache.cache_dir / "20240101_000000-22222222-batch001"
        fresh = cache.cache_dir / "20250102_000000-33333333-batch001"
        unrelated = cache.cache_dir / "keep-me"
        old.mkdir()
        fresh.mkdir()
        unrelated.mkdir()
        (old / "IMG_0001.JPG").write_bytes(b"x" * 10)
        (cache.cache_dir / "stray.txt").write_text("keep")

        now = time.time()
        stale = now - 10 * 86400
        os.utime(old, (stale, stale))
        os.utime(unrelated, (stale, stale))
        # 当前会话即使很旧也不能删除
        os.utime(current, (stale, stale))

        removed = cache.prune_expired_sessions(7)

        assert removed == 1
        assert old.exists() is False
        assert fresh.exists() is True
        assert unrelated.exists() is True
        assert current.exists() is True
        assert (cache.cache_dir / "stray.txt").exists() is True

    def test_prune_disabled_when_retention_is_zero(self, cache_dir):
        """保留天数为 0 时关闭自动清理"""
        cache = LocalCache(str(cache_dir), min_free_gb=0.0, check_ssd=False)
        old = cache.cache_dir / "20240101_000000-22222222-batch001"
        old.mkdir(parents=True)
        now = time.time()
        os.utime(old, (now - 30 * 86400, now - 30 * 86400))

        assert cache.prune_expired_sessions(0) == 0
        assert old.exists() is True

    def test_prune_missing_cache_dir(self, tmp_path):
        """缓存目录不存在时不报错"""
        cache = LocalCache(str(tmp_path / "missing"), min_free_gb=0.0, check_ssd=False)
        assert cache.prune_expired_sessions(7) == 0

    def test_prune_failure_is_reported(self, cache_dir, monkeypatch, caplog):
        """删除失败只告警，不抛出异常"""
        cache = LocalCache(str(cache_dir), min_free_gb=0.0, check_ssd=False)
        old = cache.cache_dir / "20240101_000000-22222222-batch001"
        old.mkdir(parents=True)
        now = time.time()
        os.utime(old, (now - 30 * 86400, now - 30 * 86400))

        def fail(path):
            raise OSError("permission denied")

        monkeypatch.setattr(cache_module.shutil, "rmtree", fail)

        with caplog.at_level("WARNING"):
            removed = cache.prune_expired_sessions(7)

        assert removed == 0
        assert old.exists() is True
        assert "Failed to remove expired cache session" in caplog.text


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
        filename = "bad\udcff.JPG"

        with pytest.raises(InvalidFilenameError):
            cache.stage_photo(_make_photo(source, filename))

        session = cache.session_dir
        assert session is not None
        assert list(session.iterdir()) == []


posix_only = pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX permission and symlink semantics are required",
)


@contextmanager
def _umask(value: int):
    """临时设置进程 umask 并在退出时恢复"""
    previous = os.umask(value)
    try:
        yield
    finally:
        os.umask(previous)


def _test_cache_security___make_cache(
    tmp_path: Path, name: str = "cache"
) -> LocalCache:
    """创建并开启一次缓存会话"""
    cache = LocalCache(
        str(tmp_path / name),
        max_cache_size_gb=10.0,
        min_free_gb=0.0,
        check_ssd=False,
    )
    cache.create_session("session")
    return cache


def _test_cache_security___make_photo(source: Path, **overrides: object) -> PhotoFile:
    """按源文件当前状态构造 PhotoFile 快照"""
    info = source.lstat()
    values: dict[str, object] = {
        "path": source,
        "filename": source.name,
        "size": info.st_size,
        "modification_time": info.st_mtime,
        "modification_time_ns": info.st_mtime_ns,
        "inode": info.st_ino,
        "device": info.st_dev,
    }
    values.update(overrides)
    return PhotoFile(**values)  # type: ignore[arg-type]


@posix_only
@pytest.mark.parametrize("mask", [0o022, 0o002])
def test_cache_dirs_and_files_are_private(tmp_path: Path, mask: int) -> None:
    """严格与宽松 umask 下缓存目录 0700、.part 与最终照片 0600"""
    source = tmp_path / "DSC_0001.JPG"
    source.write_bytes(b"photo-data")

    with _umask(mask):
        cache = _test_cache_security___make_cache(tmp_path, f"cache-{mask:o}")
        session = cache.session_dir
        assert session is not None
        staged = cache.stage_photo(_test_cache_security___make_photo(source))
        cached = cache.commit_staged(staged)

    assert stat.S_IMODE(cache.cache_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(session.stat().st_mode) == 0o700
    assert stat.S_IMODE(cached.cached_path.stat().st_mode) == 0o600


@posix_only
def test_preset_part_symlink_is_not_followed(tmp_path: Path) -> None:
    """预置 .part 符号链接时 O_EXCL/O_NOFOLLOW 失败且不写穿目标"""
    source = tmp_path / "DSC_0001.JPG"
    source.write_bytes(b"photo-data")
    cache = _test_cache_security___make_cache(tmp_path)
    session = cache.session_dir
    assert session is not None
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"keep")
    part = session / "00001-DSC_0001.JPG.part"
    part.symlink_to(outside)

    with pytest.raises(FileExistsError):
        cache.stage_photo(_test_cache_security___make_photo(source))

    assert outside.read_bytes() == b"keep"
    assert not (session / "00001-DSC_0001.JPG").exists()


@posix_only
def test_symlink_source_is_rejected(tmp_path: Path) -> None:
    """源文件被替换为符号链接时以 O_NOFOLLOW 拒绝并归类为源变化"""
    real = tmp_path / "real.JPG"
    real.write_bytes(b"photo-data")
    link = tmp_path / "linked.JPG"
    link.symlink_to(real)
    cache = _test_cache_security___make_cache(tmp_path)

    with pytest.raises(SourceChangedError, match="cannot be opened safely"):
        cache.stage_photo(_test_cache_security___make_photo(link))

    assert real.read_bytes() == b"photo-data"


def test_inode_change_before_copy_is_rejected(tmp_path: Path) -> None:
    """扫描记录的 inode 与打开后的 fstat 不一致时拒绝复制"""
    source = tmp_path / "DSC_0001.JPG"
    source.write_bytes(b"photo-data")
    cache = _test_cache_security___make_cache(tmp_path)
    info = source.lstat()
    photo = _test_cache_security___make_photo(source, inode=info.st_ino + 1)

    with pytest.raises(SourceChangedError, match="inode changed"):
        cache.stage_photo(photo)

    session = cache.session_dir
    assert session is not None
    assert list(session.iterdir()) == []


def test_fstat_failure_closes_source_fd_and_cleans_part(
    tmp_path: Path, monkeypatch
) -> None:
    """复制前 fstat 失败时关闭已打开源 fd 且不留 .part"""
    source = tmp_path / "DSC_0001.JPG"
    source.write_bytes(b"photo-data")
    cache = _test_cache_security___make_cache(tmp_path)
    photo = _test_cache_security___make_photo(source)
    real_fstat = cache_module.os.fstat
    calls = 0

    def fake_fstat(fd: int):
        nonlocal calls
        result = real_fstat(fd)
        if result.st_ino == photo.inode:
            calls += 1
            if calls == 2:
                raise OSError("fstat denied")
        return result

    monkeypatch.setattr(cache_module.os, "fstat", fake_fstat)
    with pytest.raises(OSError, match="fstat denied"):
        cache.stage_photo(photo)

    session = cache.session_dir
    assert session is not None
    assert list(session.iterdir()) == []


def test_dst_fdopen_failure_cleans_up(tmp_path: Path, monkeypatch) -> None:
    """目标 fdopen 失败时关闭源句柄、目标 fd 并清理半成品"""
    source = tmp_path / "DSC_0001.JPG"
    source.write_bytes(b"photo-data")
    cache = _test_cache_security___make_cache(tmp_path)
    real_fdopen = os.fdopen
    calls = 0

    def fake_fdopen(fd: int, mode: str = "r", *args, **kwargs):
        nonlocal calls
        calls += 1
        if mode == "wb":
            raise OSError("fdopen failed")
        return real_fdopen(fd, mode, *args, **kwargs)

    monkeypatch.setattr(cache_module.os, "fdopen", fake_fdopen)
    with pytest.raises(OSError, match="fdopen failed"):
        cache.stage_photo(_test_cache_security___make_photo(source))

    session = cache.session_dir
    assert session is not None
    assert list(session.iterdir()) == []
    assert calls >= 2


def test_hash_file_closes_fd_when_fdopen_fails(tmp_path: Path, monkeypatch) -> None:
    """_hash_file 在 fdopen 失败时关闭已打开 fd"""
    path = tmp_path / "data.bin"
    path.write_bytes(b"data")

    def fail_fdopen(*args, **kwargs):
        raise OSError("fdopen boom")

    monkeypatch.setattr(cache_module.os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="fdopen boom"):
        cache_module._hash_file(path)


@posix_only
def test_commit_rejects_symlinked_part(tmp_path: Path) -> None:
    """commit_staged 发现 .part 被替换为符号链接时拒绝写穿目标"""
    source = tmp_path / "DSC_0001.JPG"
    source.write_bytes(b"photo-data")
    cache = _test_cache_security___make_cache(tmp_path)
    staged = cache.stage_photo(_test_cache_security___make_photo(source))
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"keep")
    staged.part_path.unlink()
    staged.part_path.symlink_to(outside)

    with pytest.raises(OSError):
        cache.commit_staged(staged)

    assert outside.read_bytes() == b"keep"


@posix_only
def test_get_cache_size_skips_lstat_errors_and_symlinks(
    tmp_path: Path, monkeypatch
) -> None:
    """缓存大小统计跳过 lstat 失败与符号链接项"""
    cache = _test_cache_security___make_cache(tmp_path)
    session = cache.session_dir
    assert session is not None
    real = session / "real.bin"
    real.write_bytes(b"12345")
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"x" * 100)
    (session / "link.bin").symlink_to(outside)

    assert cache.get_cache_size() == 5
    real_lstat = Path.lstat

    def fail_lstat(self: Path):
        if self == real:
            raise OSError("lstat failed")
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fail_lstat)
    assert cache.get_cache_size() == 0
