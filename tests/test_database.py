"""
数据库模块测试
"""

import pytest
from snapsync.database import PhotoDatabase


class TestPhotoDatabase:
    """照片数据库测试"""

    @pytest.fixture
    def db(self, tmp_path):
        """创建测试数据库"""
        db_path = tmp_path / "test.db"
        return PhotoDatabase(str(db_path))

    def test_database_initialization(self, db):
        """测试数据库初始化"""
        # 验证数据库文件已创建
        assert db.db_path.exists()

        # 验证表已创建
        import sqlite3

        with sqlite3.connect(db.db_path) as conn:
            cursor = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='photos'"
            )
            assert cursor.fetchone() is not None

    def test_add_and_check_photo(self, db):
        """测试添加和检查照片"""
        # 添加照片
        photo_id = db.add_photo(
            original_path="/sd/DCIM/DSC_0001.JPG",
            renamed_filename="20261112_231637_810_DSC_0001.JPG",
            file_size=5331429,
            md5_hash="abc123def456",
            modification_time=1794496597.81,
        )

        assert photo_id > 0

        # 检查照片存在
        assert db.is_photo_exists("abc123def456") is True
        assert db.is_photo_exists("nonexistent") is False

    def test_get_all_hashes(self, db):
        """测试获取所有哈希值"""
        # 添加多张照片
        db.add_photo(
            original_path="/sd/DSC_0001.JPG",
            renamed_filename="20261112_231637_810_DSC_0001.JPG",
            file_size=1000,
            md5_hash="hash1",
            modification_time=1000.0,
        )
        db.add_photo(
            original_path="/sd/DSC_0002.JPG",
            renamed_filename="20261112_231638_810_DSC_0002.JPG",
            file_size=2000,
            md5_hash="hash2",
            modification_time=2000.0,
        )
        db.add_photo(
            original_path="/sd/DSC_0003.JPG",
            renamed_filename="20261112_231639_810_DSC_0003.JPG",
            file_size=3000,
            md5_hash="hash3",
            modification_time=3000.0,
        )

        # 获取所有哈希值
        hashes = db.get_all_hashes()
        assert len(hashes) == 3
        assert "hash1" in hashes
        assert "hash2" in hashes
        assert "hash3" in hashes

    def test_get_photo_count(self, db):
        """测试获取照片数量"""
        # 初始为0
        assert db.get_photo_count() == 0

        # 添加照片
        db.add_photo(
            original_path="/sd/DSC_0001.JPG",
            renamed_filename="20261112_231637_810_DSC_0001.JPG",
            file_size=1000,
            md5_hash="hash1",
            modification_time=1000.0,
        )
        assert db.get_photo_count() == 1

        db.add_photo(
            original_path="/sd/DSC_0002.JPG",
            renamed_filename="20261112_231638_810_DSC_0002.JPG",
            file_size=2000,
            md5_hash="hash2",
            modification_time=2000.0,
        )
        assert db.get_photo_count() == 2

    def test_get_recent_photos(self, db):
        """测试获取最近上传的照片"""
        # 添加多张照片
        for i in range(5):
            db.add_photo(
                original_path=f"/sd/DSC_{i:04d}.JPG",
                renamed_filename=f"20261112_23163{i}_810_DSC_{i:04d}.JPG",
                file_size=1000 * (i + 1),
                md5_hash=f"hash{i}",
                modification_time=1000.0 + i,
            )

        # 获取最近3张
        recent = db.get_recent_photos(limit=3)
        assert len(recent) == 3

        # 验证按时间倒序
        assert recent[0]["upload_time"] >= recent[1]["upload_time"]
        assert recent[1]["upload_time"] >= recent[2]["upload_time"]

    def test_duplicate_hash_handling(self, db):
        """测试重复哈希处理"""
        import sqlite3

        # 添加第一张照片
        db.add_photo(
            original_path="/sd/DSC_0001.JPG",
            renamed_filename="20261112_231637_810_DSC_0001.JPG",
            file_size=1000,
            md5_hash="duplicate_hash",
            modification_time=1000.0,
        )

        # 尝试添加相同哈希的照片，应该抛出异常
        with pytest.raises(sqlite3.IntegrityError):
            db.add_photo(
                original_path="/sd/DSC_0002.JPG",
                renamed_filename="20261112_231638_810_DSC_0002.JPG",
                file_size=2000,
                md5_hash="duplicate_hash",
                modification_time=2000.0,
            )
