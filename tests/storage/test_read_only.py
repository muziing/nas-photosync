"""
SQLite 与本地状态只读打开测试

覆盖 ``preview`` 使用的只读连接、表结构探针与损坏降级路径。
"""

from __future__ import annotations

import sqlite3
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.storage.sqlite as sqlite_module
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.storage.manifest import ManifestStore
from nas_photosync.storage.sqlite import connect_readonly


def test_connect_readonly_rejects_writes(tmp_path):
    """只读连接允许查询但拒绝写入"""
    path = tmp_path / "test.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE items (value TEXT)")
    conn.commit()
    conn.close()

    ro = connect_readonly(path)
    try:
        assert ro.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO items VALUES ('x')")
    finally:
        ro.close()


def test_connect_readonly_closes_when_pragma_fails(tmp_path):
    """只读连接初始化失败时关闭连接"""
    path = tmp_path / "test.db"
    path.write_bytes(b"placeholder")
    broken = MagicMock()
    broken.execute.side_effect = sqlite3.DatabaseError("corrupt")

    with patch.object(sqlite_module.sqlite3, "connect", return_value=broken):
        with pytest.raises(sqlite3.DatabaseError, match="corrupt"):
            connect_readonly(path)

    broken.close.assert_called_once_with()


def test_ledger_store_read_only_reads_existing_database(tmp_path):
    """LedgerStore 只读模式读取已有缓存且不创建文件"""
    path = tmp_path / "cache.db"
    store = LedgerStore(path)
    store.close()

    ro = LedgerStore(path, read_only=True)
    try:
        assert ro.read_only is True
        assert ro.processed_hashes() == set()
    finally:
        ro.close()


def test_ledger_store_read_only_missing_or_corrupt(tmp_path):
    """LedgerStore 只读模式不创建缺失文件、不修复损坏文件"""
    missing = tmp_path / "missing" / "cache.db"
    with pytest.raises(sqlite3.OperationalError):
        LedgerStore(missing, read_only=True)
    assert not missing.parent.exists()

    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"not sqlite")
    corrupt.chmod(0o600)
    with pytest.raises(sqlite3.DatabaseError):
        LedgerStore(corrupt, read_only=True)
    assert corrupt.read_bytes() == b"not sqlite"
    assert not list(tmp_path.glob("corrupt.db.corrupt.*"))


def test_ledger_store_read_only_old_schema_rejected(tmp_path):
    """旧 schema 缺少 kind 列时只读校验失败"""
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE photos (hash TEXT)")
    conn.commit()
    conn.close()
    path.chmod(0o600)

    with pytest.raises(sqlite3.OperationalError):
        LedgerStore(path, read_only=True)


def test_manifest_store_read_only_reads_existing_database(tmp_path):
    """ManifestStore 只读模式读取已有清单"""
    path = tmp_path / "manifest.db"
    store = ManifestStore(path)
    store.close()

    ro = ManifestStore(path, read_only=True)
    try:
        assert ro.read_only is True
        assert ro.count_cards() == 0
    finally:
        ro.close()


def test_manifest_store_read_only_missing_or_corrupt(tmp_path):
    """ManifestStore 只读模式不创建缺失文件、不修复损坏文件"""
    missing = tmp_path / "missing" / "manifest.db"
    with pytest.raises(sqlite3.OperationalError):
        ManifestStore(missing, read_only=True)
    assert not missing.parent.exists()

    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"not sqlite")
    corrupt.chmod(0o600)
    with pytest.raises(sqlite3.DatabaseError):
        ManifestStore(corrupt, read_only=True)
    assert corrupt.read_bytes() == b"not sqlite"
    assert not list(tmp_path.glob("corrupt.db.corrupt.*"))


def test_manifest_store_read_only_missing_tables_rejected(tmp_path):
    """只读清单缺少表时校验失败"""
    path = tmp_path / "empty.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE other (id INTEGER)")
    conn.commit()
    conn.close()
    path.chmod(0o600)

    with pytest.raises(sqlite3.DatabaseError):
        ManifestStore(path, read_only=True)
