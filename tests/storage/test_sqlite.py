"""
SQLite 公共连接测试
"""

from __future__ import annotations

import sqlite3

from snapsync.storage.sqlite import connect


class TestSQLiteConnect:
    """统一连接参数测试"""

    def test_connect_configures_row_factory(self, tmp_path):
        """连接返回可按列名访问的 Row"""
        conn = connect(tmp_path / "test.db")
        try:
            row = conn.execute("SELECT 1 AS value").fetchone()
            assert isinstance(row, sqlite3.Row)
            assert row["value"] == 1
        finally:
            conn.close()

    def test_connect_uses_wal(self, tmp_path):
        """连接启用 WAL 日志模式"""
        conn = connect(tmp_path / "test.db")
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            assert mode.lower() == "wal"
        finally:
            conn.close()
