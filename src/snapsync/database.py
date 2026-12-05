"""
数据库模块

管理SQLite数据库，记录已上传的照片信息
"""

import sqlite3
from pathlib import Path
from typing import Any


class PhotoDatabase:
    """照片数据库管理类"""

    def __init__(self, db_path: str) -> None:
        """
        初始化数据库

        Args:
            db_path: 数据库文件路径
        """
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_database()

    def _init_database(self) -> None:
        """初始化数据库表结构"""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS photos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    original_path TEXT NOT NULL,
                    renamed_filename TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    md5_hash TEXT NOT NULL UNIQUE,
                    modification_time REAL NOT NULL,
                    upload_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_md5 ON photos(md5_hash)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_upload_time ON photos(upload_time)
            """)
            conn.commit()

    def is_photo_exists(self, md5_hash: str) -> bool:
        """
        检查照片是否已存在

        Args:
            md5_hash: 文件的MD5哈希值

        Returns:
            是否已存在
        """
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                "SELECT 1 FROM photos WHERE md5_hash = ? LIMIT 1", (md5_hash,)
            )
            return cursor.fetchone() is not None

    def add_photo(
        self,
        original_path: str,
        renamed_filename: str,
        file_size: int,
        md5_hash: str,
        modification_time: float,
    ) -> int:
        """
        添加照片记录

        Args:
            original_path: SD卡上的原始路径
            renamed_filename: 重命名后的文件名
            file_size: 文件大小（字节）
            md5_hash: 文件MD5哈希
            modification_time: 文件修改时间（Unix时间戳）

        Returns:
            新记录的ID
        """
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                """
                INSERT INTO photos
                (original_path, renamed_filename, file_size, md5_hash,
                 modification_time)
                VALUES (?, ?, ?, ?, ?)
            """,
                (
                    original_path,
                    renamed_filename,
                    file_size,
                    md5_hash,
                    modification_time,
                ),
            )
            conn.commit()
            row_id = cursor.lastrowid
            if row_id is None:
                raise RuntimeError("Failed to get last row ID after insert")
            return row_id

    def get_all_hashes(self) -> list[str]:
        """
        获取所有已上传照片的哈希值

        Returns:
            哈希值列表
        """
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute("SELECT md5_hash FROM photos")
            return [row[0] for row in cursor.fetchall()]

    def get_photo_count(self) -> int:
        """
        获取已上传照片总数

        Returns:
            照片数量
        """
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute("SELECT COUNT(*) FROM photos")
            row = cursor.fetchone()
            if row is None:
                return 0
            return int(row[0])

    def get_recent_photos(self, limit: int = 10) -> list[dict[str, Any]]:
        """
        获取最近上传的照片

        Args:
            limit: 返回数量

        Returns:
            照片记录列表
        """
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.execute(
                """
                SELECT * FROM photos
                ORDER BY upload_time DESC
                LIMIT ?
            """,
                (limit,),
            )
            return [dict(row) for row in cursor.fetchall()]
