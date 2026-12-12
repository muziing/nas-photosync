"""
SQLite 损坏恢复测试
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from nas_photosync.storage.sqlite import backup_corrupt


class TestBackupCorrupt:
    """损坏数据库备份与清理测试"""

    def test_backs_up_database_and_removes_sidecars(self, tmp_path):
        """正常备份原文件并清理 WAL/SHM 边车文件"""
        db_path = tmp_path / "cache.db"
        db_path.write_bytes(b"broken")
        wal = tmp_path / "cache.db-wal"
        shm = tmp_path / "cache.db-shm"
        wal.write_bytes(b"wal")
        shm.write_bytes(b"shm")

        backup_corrupt(db_path)

        assert not db_path.exists()
        assert not wal.exists()
        assert not shm.exists()
        backups = list(tmp_path.glob("cache.db.corrupt.*"))
        assert len(backups) == 1
        assert backups[0].read_bytes() == b"broken"

    def test_removes_database_when_backup_fails(self, tmp_path):
        """备份失败时尽力删除原文件，避免后续继续读取坏库"""
        db_path = tmp_path / "cache.db"
        db_path.write_bytes(b"broken")

        with patch.object(Path, "replace", side_effect=OSError("permission denied")):
            backup_corrupt(db_path)

        assert not db_path.exists()

    def test_ignores_sidecar_removal_errors(self, tmp_path):
        """边车文件删除失败不影响恢复流程"""
        db_path = tmp_path / "cache.db"
        db_path.write_bytes(b"broken")

        with patch.object(Path, "unlink", side_effect=OSError("busy")):
            backup_corrupt(db_path)

        # 原文件备份成功，异常只发生在边车清理阶段
        assert list(tmp_path.glob("cache.db.corrupt.*"))

    def test_ignores_database_removal_error(self, tmp_path):
        """备份和删除都失败时也不抛出异常"""
        db_path = tmp_path / "cache.db"
        db_path.write_bytes(b"broken")

        with (
            patch.object(Path, "replace", side_effect=OSError("denied")),
            patch.object(Path, "unlink", side_effect=OSError("busy")),
        ):
            backup_corrupt(db_path)

        assert db_path.exists()
