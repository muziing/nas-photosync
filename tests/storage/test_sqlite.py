"""
SQLite 公共连接测试
"""

from __future__ import annotations

import sqlite3
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.storage.sqlite as sqlite_module
from nas_photosync.storage.sqlite import connect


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

    def test_connect_closes_when_pragma_fails(self, tmp_path):
        """PRAGMA 执行失败时先关闭连接再抛出"""
        broken = MagicMock()
        broken.execute.side_effect = sqlite3.DatabaseError("corrupt")

        with patch.object(sqlite_module.sqlite3, "connect", return_value=broken):
            with pytest.raises(sqlite3.DatabaseError, match="corrupt"):
                connect(tmp_path / "test.db")

        broken.close.assert_called_once_with()
