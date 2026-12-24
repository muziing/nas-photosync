"""SQLite 公共连接测试"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import stat
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.storage.journal as journal_module
import nas_photosync.storage.ledger_store as ledger_store_module
import nas_photosync.storage.manifest as manifest_module
import nas_photosync.storage.sqlite as sqlite_module
from nas_photosync.core.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso
from nas_photosync.core.fsutil import InsecurePrivatePathError
from nas_photosync.storage.journal import UploadJournal
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.storage.manifest import CardRecord, ManifestEntry, ManifestStore
from nas_photosync.storage.sqlite import (
    backup_corrupt,
    connect,
    connect_readonly,
    database_permission_problems,
    database_untrusted_marker,
    discard_database_files,
    sqlite_schema_problems,
)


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


@posix_only
@pytest.mark.parametrize("mask", [0o022, 0o002])
def test_sqlite_store_and_manifest_permissions(tmp_path: Path, mask: int) -> None:
    """状态目录 0700，SQLite/manifest 及 WAL/SHM 边车 0600"""
    state = tmp_path / f"state-{mask:o}"
    db_path = state / "cache.db"
    manifest_path = state / "manifest.db"

    with _umask(mask):
        store = LedgerStore(db_path)
        manifest = ManifestStore(manifest_path)
        try:
            store._conn.execute(
                "INSERT INTO ledger_segments(path, size, fetched_at) "
                "VALUES ('h/a.jsonl', 1, 'now')"
            )
            store._conn.commit()
        finally:
            store.close()
            manifest.close()

    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    for path in (db_path, manifest_path):
        assert path.exists()
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    for sidecar in state.glob("*-wal"):
        assert stat.S_IMODE(sidecar.stat().st_mode) == 0o600
    for sidecar in state.glob("*-shm"):
        assert stat.S_IMODE(sidecar.stat().st_mode) == 0o600


@posix_only
def test_sqlite_existing_loose_permissions_are_tightened(tmp_path: Path) -> None:
    """已有宽松权限数据库与边车在连接时被收紧到 0600"""
    db_path = tmp_path / "cache.db"
    db_path.write_bytes(b"")
    os.chmod(db_path, 0o644)
    wal = tmp_path / "cache.db-wal"
    wal.write_bytes(b"")
    os.chmod(wal, 0o644)

    conn = connect(db_path)
    try:
        assert stat.S_IMODE(db_path.stat().st_mode) == 0o600
        assert stat.S_IMODE(wal.stat().st_mode) == 0o600
    finally:
        conn.close()


@posix_only
def test_sqlite_rejects_symlink_database_and_sidecar(tmp_path: Path) -> None:
    """符号链接数据库或边车不会被跟随写入"""
    outside = tmp_path / "outside.db"
    outside.write_bytes(b"keep")
    link = tmp_path / "cache.db"
    link.symlink_to(outside)
    with pytest.raises(OSError, match="not a regular file"):
        connect(link)
    assert outside.read_bytes() == b"keep"

    db = tmp_path / "other.db"
    db.write_bytes(b"")
    sidecar = tmp_path / "other.db-wal"
    sidecar.symlink_to(outside)
    with pytest.raises(OSError, match="not a regular file"):
        connect(db)
    assert outside.read_bytes() == b"keep"


@posix_only
def test_ledger_store_rejects_symlink_database(tmp_path: Path) -> None:
    """LedgerStore 初始化拒绝符号链接数据库路径"""
    outside = tmp_path / "outside.db"
    outside.write_bytes(b"keep")
    link = tmp_path / "cache.db"
    link.symlink_to(outside)
    with pytest.raises(OSError, match="not a regular file"):
        LedgerStore(link)
    assert outside.read_bytes() == b"keep"


def test_mirror_hash_closes_fd_when_fdopen_fails(tmp_path: Path, monkeypatch) -> None:
    """_sha256_file_candidates 在 fdopen 失败时关闭 fd"""
    path = tmp_path / "seg.jsonl"
    path.write_text("{}\n", encoding="utf-8")

    def fail_fdopen(*args, **kwargs):
        raise OSError("fdopen failed")

    monkeypatch.setattr(ledger_store_module.os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="fdopen failed"):
        ledger_store_module._sha256_file_candidates(path)


@posix_only
def test_rebuild_skips_symlink_returned_by_enumerator(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """遍历结果中混入符号链接时仍执行 resolve 包含性检查并拒绝"""
    mirror = tmp_path / "mirror"
    host_dir = mirror / "host-1"
    host_dir.mkdir(parents=True)
    outside = tmp_path / "outside.jsonl"
    outside.write_text("{}\n", encoding="utf-8")
    link = host_dir / "seg.jsonl"
    link.symlink_to(outside)
    monkeypatch.setattr(
        ledger_store_module,
        "iter_regular_files",
        lambda root, suffix="": [link],
    )
    store = LedgerStore(tmp_path / "cache.db")
    try:
        with caplog.at_level("ERROR"):
            assert store.rebuild_from_mirror(mirror) == 0
        assert "escapes its root" in caplog.text
    finally:
        store.close()


@posix_only
@pytest.mark.parametrize("mask", [0o022, 0o002])
def test_journal_permissions_and_symlink_ascii(tmp_path: Path, mask: int) -> None:
    """journal 根/主机目录 0700、文件 0600；预置符号链接目录安全失败"""
    with _umask(mask):
        journal = UploadJournal(tmp_path / f"journal-{mask:o}", "host-1")
        batch_id = journal.begin([], "/photos")
        assert batch_id is not None
    assert stat.S_IMODE(journal.root.stat().st_mode) == 0o700
    assert stat.S_IMODE(journal.host_dir.stat().st_mode) == 0o700
    path = journal.host_dir / f"{batch_id}.jsonl"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    outside = tmp_path / "outside-outbox"
    outside.mkdir()
    root = tmp_path / "symlink-journal"
    root.mkdir()
    (root / "host-1").symlink_to(outside)
    assert UploadJournal(root, "host-1").begin([], "/photos") is None
    assert list(outside.iterdir()) == []


@posix_only
def test_journal_rejects_symlink_file_write(tmp_path: Path, caplog) -> None:
    """journal 文件被替换为符号链接时拒绝写入且不写穿目标"""
    journal = UploadJournal(tmp_path / "journal", "host-1")
    journal.host_dir.mkdir(parents=True)
    outside = tmp_path / "outside.jsonl"
    outside.write_text("keep\n", encoding="utf-8")
    link = journal.host_dir / "link.jsonl"
    link.symlink_to(outside)

    with caplog.at_level("WARNING"):
        assert journal._append(link, {"a": 1}) is False
    assert outside.read_text(encoding="utf-8") == "keep\n"
    assert "Failed to write upload journal" in caplog.text


@posix_only
def test_journal_unlink_and_read_error_branches(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """覆盖 _unlink 的缺失/异常/非普通/失败分支与读取失败分支"""
    journal = UploadJournal(tmp_path / "journal", "host-1")
    journal.host_dir.mkdir(parents=True)
    missing = journal.host_dir / "missing.jsonl"
    assert journal._unlink(missing, "test") is True

    directory = journal.host_dir / "dir.jsonl"
    directory.mkdir()
    with caplog.at_level("WARNING"):
        assert journal._unlink(directory, "test") is False
    assert "Refusing to remove non-regular journal file" in caplog.text

    regular = journal.host_dir / "regular.jsonl"
    regular.write_text("{}\n", encoding="utf-8")
    real_lstat = Path.lstat

    def fail_lstat(self: Path):
        if self == regular:
            raise OSError("lstat denied")
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fail_lstat)
    with caplog.at_level("WARNING"):
        assert journal._unlink(regular, "test") is False
    assert "Failed to inspect journal" in caplog.text
    monkeypatch.setattr(Path, "lstat", real_lstat)

    monkeypatch.setattr(journal_module, "remove_regular_file", lambda path: False)
    with caplog.at_level("WARNING"):
        assert journal._unlink(regular, "test") is False
    assert "Failed to remove journal" in caplog.text
    monkeypatch.undo()

    bad = journal.host_dir / "bad.jsonl"
    bad.write_bytes(b"\xff\xfe")
    with caplog.at_level("WARNING"):
        assert journal.pending_temp_names() == []
    assert "Failed to read upload journal" in caplog.text

    def fail_open(*args, **kwargs):
        raise OSError("read denied")

    monkeypatch.setattr(journal_module, "open_regular_file", fail_open)
    with caplog.at_level("WARNING"):
        assert journal.pending_temp_names() == []
    monkeypatch.undo()


@posix_only
def test_journal_prune_skips_nonregular_and_handles_errors(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """prune 跳过符号链接/目录/stat 失败并处理 mtime 转换异常"""
    journal = UploadJournal(tmp_path / "journal", "host-1")
    journal.host_dir.mkdir(parents=True)
    outside = tmp_path / "outside.jsonl"
    outside.write_text("{}\n", encoding="utf-8")
    link = journal.host_dir / "link.jsonl"
    link.symlink_to(outside)
    dir_entry = journal.host_dir / "dir.jsonl"
    dir_entry.mkdir()

    old = journal.host_dir / "old.jsonl"
    old.write_text("{}\n", encoding="utf-8")
    old_time = datetime.now(UTC) - timedelta(days=30)
    os.utime(old, (old_time.timestamp(), old_time.timestamp()))

    real_lstat = Path.lstat

    def fail_old_lstat(self: Path):
        if self == old:
            raise OSError("lstat failed")
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fail_old_lstat)
    with caplog.at_level("DEBUG"):
        assert journal.prune() == 0
    assert "Failed to stat journal" in caplog.text
    monkeypatch.setattr(Path, "lstat", real_lstat)

    real_datetime = journal_module.datetime

    class BadDateTime(real_datetime):
        """让 fromtimestamp 抛错的日期类"""

        @classmethod
        def fromtimestamp(cls, timestamp, tz=None):
            raise ValueError("bad mtime")

    monkeypatch.setattr(journal_module, "datetime", BadDateTime)
    with caplog.at_level("DEBUG"):
        assert journal.prune() == 0
    assert "Failed to read journal mtime" in caplog.text
    assert outside.exists()


@posix_only
def test_connect_readonly_rejects_symlink_database_and_sidecar(
    tmp_path: Path,
) -> None:
    """只读连接校验数据库与边车为普通文件，拒绝符号链接"""
    from nas_photosync.storage.sqlite import connect_readonly

    outside = tmp_path / "outside.db"
    outside.write_bytes(b"keep")
    link = tmp_path / "cache.db"
    link.symlink_to(outside)
    with pytest.raises(OSError):
        connect_readonly(link)
    assert outside.read_bytes() == b"keep"

    db = tmp_path / "other.db"
    db.write_bytes(b"")
    sidecar = tmp_path / "other.db-wal"
    sidecar.symlink_to(outside)
    with pytest.raises(OSError):
        connect_readonly(db)
    assert outside.read_bytes() == b"keep"

    journal_db = tmp_path / "third.db"
    journal_db.write_bytes(b"")
    journal = tmp_path / "third.db-journal"
    journal.symlink_to(outside)
    with pytest.raises(OSError):
        connect_readonly(journal_db)
    assert outside.read_bytes() == b"keep"


@posix_only
def test_apply_segment_file_and_sidecar_reject_symlinks(tmp_path: Path, caplog) -> None:
    """apply_segment_file 与本地镜像边车读取使用 O_NOFOLLOW 拒绝符号链接"""
    event = LedgerEvent(
        event=EVENT_UPLOADED,
        hash=hashlib.sha256(b"a").hexdigest(),
        rev=1,
        host="host-1",
        ts=utc_now_iso(),
        name="2026-12/a.JPG",
        size=10,
        src="a.JPG",
        captured_local="2026-12-01T17:12:30",
        captured_at_utc="2026-12-01T09:12:30Z",
        utc_offset_minutes=480,
        offset_source="exif_offset",
        time_source="exif",
    )
    content = event.to_json() + "\n"
    segment = tmp_path / "segment.jsonl"
    segment.write_text(content, encoding="utf-8")
    link = tmp_path / "link.jsonl"
    link.symlink_to(segment)
    store = LedgerStore(tmp_path / "cache.db")
    try:
        with pytest.raises(OSError):
            store.apply_segment_file(link)
        assert store.count() == 0
    finally:
        store.close()

    mirror = tmp_path / "mirror"
    mirror_segment = mirror / "host-1" / "seg.jsonl"
    mirror_segment.parent.mkdir(parents=True)
    mirror_segment.write_text(content, encoding="utf-8")
    inside_sidecar = mirror / "host-1" / "real.sha256"
    inside_sidecar.write_text(
        hashlib.sha256(content.encode("utf-8")).hexdigest() + "\n",
        encoding="utf-8",
    )
    mirror_segment.with_name(mirror_segment.name + ".sha256").symlink_to(inside_sidecar)
    store = LedgerStore(tmp_path / "cache2.db")
    try:
        with caplog.at_level("ERROR"):
            assert store.rebuild_from_mirror(mirror) == 0
        assert "cannot read mirror sidecar" in caplog.text
    finally:
        store.close()


def test_ledger_store_fdopen_failure_closes_fd(tmp_path: Path, monkeypatch) -> None:
    """镜像边车与 apply_segment_file 在 fdopen 失败时关闭 fd"""
    segment = tmp_path / "segment.jsonl"
    segment.write_text("{}\n", encoding="utf-8")
    real_fdopen = ledger_store_module.os.fdopen

    def fail_fdopen(*args, **kwargs):
        raise OSError("fdopen failed")

    monkeypatch.setattr(ledger_store_module.os, "fdopen", fail_fdopen)
    store = LedgerStore(tmp_path / "cache.db")
    try:
        with pytest.raises(OSError, match="fdopen failed"):
            store.apply_segment_file(segment)
    finally:
        store.close()

    mirror = tmp_path / "mirror"
    mirror_segment = mirror / "host-1" / "seg.jsonl"
    mirror_segment.parent.mkdir(parents=True)
    mirror_segment.write_text("{}\n", encoding="utf-8")
    mirror_segment.with_name(mirror_segment.name + ".sha256").write_text(
        "a" * 64 + "\n", encoding="utf-8"
    )
    store = LedgerStore(tmp_path / "cache2.db")
    try:
        assert store.rebuild_from_mirror(mirror) == 0
    finally:
        store.close()
    monkeypatch.setattr(ledger_store_module.os, "fdopen", real_fdopen)


@posix_only
def test_connect_readonly_rejects_parent_symlink(tmp_path: Path) -> None:
    """只读连接拒绝经过符号链接父目录的数据库路径"""
    from nas_photosync.storage.sqlite import connect_readonly

    real_dir = tmp_path / "real"
    real_dir.mkdir()
    db = real_dir / "test.db"
    db.write_bytes(b"placeholder")
    link_dir = tmp_path / "linkdir"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    with pytest.raises(OSError, match="parent path contains a symlink"):
        connect_readonly(link_dir / "test.db")


@posix_only
def test_loose_sqlite_files_warn_and_tighten(tmp_path: Path, caplog) -> None:
    """连接前已存在宽松权限的数据库/边车会告警并收紧到 0600"""
    db_path = tmp_path / "cache.db"
    db_path.write_bytes(b"")
    os.chmod(db_path, 0o644)
    wal_path = tmp_path / "cache.db-wal"
    wal_path.write_bytes(b"")
    os.chmod(wal_path, 0o664)

    with caplog.at_level("WARNING"):
        conn = connect(db_path)
    try:
        assert stat.S_IMODE(db_path.stat().st_mode) == 0o600
        assert stat.S_IMODE(wal_path.stat().st_mode) == 0o600
    finally:
        conn.close()
    assert "Tightening permissions of SQLite database" in caplog.text
    assert "Tightening permissions of SQLite sidecar" in caplog.text


@posix_only
def test_database_permission_problems_covers_anomalies(
    tmp_path: Path, monkeypatch
) -> None:
    """覆盖权限/属主/类型/符号链接/检查失败与 Windows/当前目录跳过分支"""
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    db_path = state / "cache.db"
    db_path.write_bytes(b"")
    os.chmod(db_path, 0o600)
    assert database_permission_problems(db_path) == []

    # 文件权限过宽、边车权限过宽
    os.chmod(db_path, 0o640)
    wal = state / "cache.db-wal"
    wal.write_bytes(b"")
    os.chmod(wal, 0o660)
    problems = database_permission_problems(db_path)
    assert any(
        "SQLite database" in item and "broader than 0600" in item for item in problems
    )
    assert any(
        "SQLite WAL sidecar" in item and "broader than 0600" in item
        for item in problems
    )

    # 侧车是目录（非普通文件）与符号链接
    wal.unlink()
    wal.mkdir()
    problems = database_permission_problems(db_path)
    assert any("not a regular file" in item for item in problems)
    wal.rmdir()
    link = state / "cache.db-shm"
    link.symlink_to(db_path)
    problems = database_permission_problems(db_path)
    assert any("is a symlink" in item for item in problems)
    link.unlink()

    # 父目录权限过宽、父路径不是目录
    os.chmod(state, 0o755)
    problems = database_permission_problems(db_path)
    assert any("broader than 0700" in item for item in problems)
    file_as_parent = tmp_path / "not_a_dir"
    file_as_parent.write_bytes(b"x")
    os.chmod(file_as_parent, 0o600)
    problems = database_permission_problems(file_as_parent / "cache.db")
    assert any("is not a directory" in item for item in problems)

    # 属主不匹配
    os.chmod(state, 0o700)
    os.chmod(db_path, 0o600)
    real_geteuid = sqlite_module.os.geteuid
    monkeypatch.setattr(
        sqlite_module.os,
        "geteuid",
        lambda: real_geteuid() + 1,
    )
    problems = database_permission_problems(db_path)
    assert any("owned by uid" in item for item in problems)
    monkeypatch.setattr(sqlite_module.os, "geteuid", real_geteuid)
    monkeypatch.undo()

    # lstat 失败与 Windows 直接跳过
    real_lstat = Path.lstat

    def fail_lstat(self: Path):
        if self == db_path:
            raise OSError("lstat denied")
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fail_lstat)
    problems = database_permission_problems(db_path)
    assert any("cannot be inspected" in item for item in problems)
    monkeypatch.setattr(Path, "lstat", real_lstat)

    monkeypatch.setattr(sqlite_module, "IS_WINDOWS", True)
    assert database_permission_problems(db_path) == []
    assert (
        sqlite_module._private_path_problems(db_path, directory=False, label="probe")
        == []
    )
    monkeypatch.undo()

    # 当前目录不检查权限
    monkeypatch.chdir(tmp_path)
    assert database_permission_problems(Path("missing.db")) == []


@posix_only
def test_readonly_stores_reject_loose_permissions(tmp_path: Path) -> None:
    """只读打开清单/账本缓存时拒绝权限过宽的历史文件"""
    manifest_path = tmp_path / "manifest.db"
    store = ManifestStore(manifest_path)
    store.close()
    os.chmod(manifest_path, 0o644)
    with pytest.raises(InsecurePrivatePathError, match="manifest database"):
        ManifestStore(manifest_path, read_only=True)

    cache_path = tmp_path / "cache.db"
    cache = LedgerStore(cache_path)
    cache.close()
    os.chmod(cache_path, 0o644)
    with pytest.raises(InsecurePrivatePathError, match="ledger cache database"):
        LedgerStore(cache_path, read_only=True)


def _injected_event(content_hash: str) -> LedgerEvent:
    """构造用于模拟注入缓存的事件"""
    return LedgerEvent(
        event=EVENT_UPLOADED,
        hash=content_hash,
        rev=1,
        host="evil",
        ts=utc_now_iso(),
        name="evil.JPG",
        size=10,
        src="evil.JPG",
        captured_local="2026-12-01T17:12:30",
        captured_at_utc="2026-12-01T09:12:30Z",
        utc_offset_minutes=480,
        offset_source="exif_offset",
        time_source="exif",
    )


@posix_only
def test_untrusted_ledger_cache_is_isolated_and_marked_until_strict_rebuild(
    tmp_path: Path,
) -> None:
    """权限异常后立即清空并持久化不可信标记，严格重建成功前不会恢复信任"""
    db_path = tmp_path / "cache.db"
    store = LedgerStore(db_path)
    store.apply_events([_injected_event("a" * 64)])
    assert store.processed_hashes() == {"a" * 64}
    store.close()
    os.chmod(db_path, 0o644)

    first = LedgerStore(db_path)
    try:
        assert first.trusted_permissions is False
        assert first.processed_hashes() == set()
        assert stat.S_IMODE(db_path.stat().st_mode) == 0o600
        marker = database_untrusted_marker(db_path)
        assert marker.exists()
        assert stat.S_IMODE(marker.stat().st_mode) == 0o600
    finally:
        first.close()

    # 重新打开（权限已收紧）仍不可信；注入行已被清空
    second = LedgerStore(db_path)
    try:
        assert second.trusted_permissions is False
        assert second.processed_hashes() == set()
    finally:
        second.close()

    with pytest.raises(InsecurePrivatePathError, match="untrusted"):
        LedgerStore(db_path, read_only=True)

    # 严格重建成功后才能清除标记并恢复信任
    third = LedgerStore(db_path)
    try:
        third.clear_cache()
        third.mark_strict_rebuild_complete()
    finally:
        third.close()
    assert not database_untrusted_marker(db_path).exists()

    fourth = LedgerStore(db_path)
    try:
        assert fourth.trusted_permissions is True
        assert fourth.processed_hashes() == set()
    finally:
        fourth.close()


@posix_only
def test_readonly_anomaly_persists_marker_for_later_writable_open(
    tmp_path: Path,
) -> None:
    """只读打开检测到权限异常也会持久化标记，外部修正权限后仍不可信"""
    db_path = tmp_path / "cache.db"
    store = LedgerStore(db_path)
    store.apply_events([_injected_event("b" * 64)])
    store.close()
    os.chmod(db_path, 0o644)

    with pytest.raises(InsecurePrivatePathError, match="untrusted"):
        LedgerStore(db_path, read_only=True)
    assert database_untrusted_marker(db_path).exists()

    os.chmod(db_path, 0o600)
    reopened = LedgerStore(db_path)
    try:
        assert reopened.trusted_permissions is False
        assert reopened.processed_hashes() == set()
    finally:
        reopened.close()


@posix_only
def test_mark_strict_rebuild_complete_keeps_untrusted_on_clear_failure(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """清除标记失败时不恢复信任并记录告警"""
    db_path = tmp_path / "cache.db"
    marker = database_untrusted_marker(db_path)
    store = LedgerStore(db_path)
    store.close()
    marker.write_text("untrusted\n", encoding="utf-8")
    os.chmod(marker, 0o600)
    reopened = LedgerStore(db_path)
    try:
        monkeypatch.setattr(
            ledger_store_module,
            "clear_database_untrusted_marker",
            lambda _path: False,
        )
        with caplog.at_level("WARNING"):
            reopened.mark_strict_rebuild_complete()
        assert reopened.trusted_permissions is False
        assert "Failed to clear untrusted cache marker" in caplog.text
    finally:
        reopened.close()


@posix_only
def test_untrusted_ledger_cache_rebuilds_fresh_schema_and_removes_triggers(
    tmp_path: Path,
) -> None:
    """不可信缓存带恶意 trigger 时重建为受控 schema，重建后不残留注入行"""
    db_path = tmp_path / "cache.db"
    store = LedgerStore(db_path)
    store.close()
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TRIGGER sqliteXtr AFTER INSERT ON photos
        BEGIN
            INSERT OR IGNORE INTO photos
                (hash, algo, state, rev, last_event, event_ts)
            VALUES (
                'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff',
                'sha256', 'processed', 1, 'uploaded',
                '2026-12-01T00:00:00Z'
            );
        END
        """
    )
    conn.commit()
    conn.close()
    os.chmod(db_path, 0o644)

    reopened = LedgerStore(db_path)
    try:
        assert reopened.trusted_permissions is False
        reopened.apply_events([_injected_event("a" * 64)])
        assert reopened.processed_hashes() == {"a" * 64}
        assert (
            "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
            not in reopened.processed_hashes()
        )
        reopened.mark_strict_rebuild_complete()
        assert reopened.trusted_permissions is True
    finally:
        reopened.close()

    again = LedgerStore(db_path)
    try:
        assert again.trusted_permissions is True
        assert again.processed_hashes() == {"a" * 64}
    finally:
        again.close()


@posix_only
def test_ledger_malicious_trigger_with_normal_permissions_is_quarantined(
    tmp_path: Path,
) -> None:
    """writable_schema 预置 sqlite_evil trigger 的缓存也会被隔离并阻止注入"""
    db_path = tmp_path / "cache.db"
    store = LedgerStore(db_path)
    store.close()
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA writable_schema=ON")
    trigger_sql = """
        CREATE TRIGGER sqlite_evil AFTER INSERT ON photos
        BEGIN
            INSERT OR IGNORE INTO photos
                (hash, algo, state, rev, last_event, event_ts)
            VALUES (
                'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff',
                'sha256', 'processed', 1, 'uploaded',
                '2026-12-01T00:00:00Z'
            );
        END
    """.strip()
    conn.execute(
        """
        INSERT INTO sqlite_master(type, name, tbl_name, rootpage, sql)
        VALUES ('trigger', 'sqlite_evil', 'photos', 0, ?)
        """,
        (trigger_sql,),
    )
    conn.commit()
    conn.execute("PRAGMA writable_schema=OFF")
    conn.close()

    reopened = LedgerStore(db_path)
    try:
        assert reopened.trusted_permissions is False
        assert any(
            "unexpected SQLite schema objects" in item
            for item in reopened.permission_anomalies
        )
        assert reopened.processed_hashes() == set()
        triggers = reopened._conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger'"
        ).fetchall()
        assert triggers == []
        reopened.apply_events([_injected_event("a" * 64)])
        assert reopened.processed_hashes() == {"a" * 64}
        assert (
            "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
            not in reopened.processed_hashes()
        )
        reopened.mark_strict_rebuild_complete()
        assert reopened.trusted_permissions is True
    finally:
        reopened.close()

    again = LedgerStore(db_path)
    try:
        assert again.trusted_permissions is True
        assert again.processed_hashes() == {"a" * 64}
        assert (
            "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
            not in again.processed_hashes()
        )
    finally:
        again.close()


@posix_only
def test_writable_schema_internal_prefix_objects_are_rejected(tmp_path: Path) -> None:
    """writable_schema 预置 sqlite_evil/SQLITE_evil 各类对象均被 schema 校验拒绝"""
    entries = [
        (
            "table",
            "sqlite_evil_table",
            "sqlite_evil_table",
            "CREATE TABLE sqlite_evil_table(x)",
        ),
        (
            "table",
            "SQLITE_evil_upper_table",
            "SQLITE_evil_upper_table",
            "CREATE TABLE SQLITE_evil_upper_table(x)",
        ),
        (
            "view",
            "sqlite_evil_view",
            "sqlite_evil_view",
            "CREATE VIEW sqlite_evil_view AS SELECT * FROM photos",
        ),
        (
            "view",
            "SQLITE_evil_upper_view",
            "SQLITE_evil_upper_view",
            "CREATE VIEW SQLITE_evil_upper_view AS SELECT * FROM photos",
        ),
        (
            "trigger",
            "sqlite_evil_trigger",
            "photos",
            "CREATE TRIGGER sqlite_evil_trigger AFTER INSERT ON photos "
            "BEGIN SELECT 1; END",
        ),
        (
            "trigger",
            "SQLITE_evil_upper_trigger",
            "photos",
            "CREATE TRIGGER SQLITE_evil_upper_trigger AFTER INSERT ON photos "
            "BEGIN SELECT 1; END",
        ),
        (
            "index",
            "sqlite_evil_idx",
            "photos",
            "CREATE INDEX sqlite_evil_idx ON photos(hash)",
        ),
        (
            "index",
            "SQLITE_evil_upper_idx",
            "photos",
            "CREATE INDEX SQLITE_evil_upper_idx ON photos(hash)",
        ),
    ]
    for index, (object_type, name, tbl_name, sql) in enumerate(entries, 1):
        db_path = tmp_path / f"schema_{index}.db"
        conn = sqlite3.connect(db_path)
        conn.execute(
            """
            CREATE TABLE photos (
                hash TEXT PRIMARY KEY,
                algo TEXT,
                state TEXT,
                rev INTEGER,
                last_event TEXT,
                event_ts TEXT
            )
            """
        )
        conn.execute("PRAGMA writable_schema=ON")
        conn.execute(
            """
            INSERT INTO sqlite_master(type, name, tbl_name, rootpage, sql)
            VALUES (?, ?, ?, 0, ?)
            """,
            (object_type, name, tbl_name, sql),
        )
        conn.commit()
        conn.execute("PRAGMA writable_schema=OFF")
        conn.close()

        check = sqlite3.connect(db_path)
        try:
            problems = sqlite_schema_problems(
                check,
                allowed_tables=frozenset({"photos"}),
                allowed_indexes=frozenset(),
            )
        finally:
            check.close()
        assert any(name in item for item in problems)

    # 真实内部对象 sqlite_sequence/sqlite_stat*/sqlite_autoindex_* 仍被放行
    internal = sqlite3.connect(":memory:")
    internal.execute(
        "CREATE TABLE photos (id INTEGER PRIMARY KEY AUTOINCREMENT, hash TEXT UNIQUE)"
    )
    internal.execute("ANALYZE")
    try:
        assert (
            sqlite_schema_problems(
                internal,
                allowed_tables=frozenset({"photos"}),
                allowed_indexes=frozenset(),
            )
            == []
        )
    finally:
        internal.close()


@posix_only
def test_readonly_ledger_rejects_unexpected_schema_objects(tmp_path: Path) -> None:
    """只读打开账本缓存时拒绝预置 view 等非受控 schema 对象"""
    db_path = tmp_path / "cache.db"
    store = LedgerStore(db_path)
    store.close()
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE VIEW evil_view AS SELECT * FROM photos")
    conn.commit()
    conn.close()
    os.chmod(db_path, 0o600)

    with pytest.raises(sqlite3.DatabaseError, match="unexpected"):
        LedgerStore(db_path, read_only=True)


@posix_only
def test_mark_strict_rebuild_complete_rechecks_schema(tmp_path: Path) -> None:
    """清标记前若 schema 出现 trigger 则继续保持不可信"""
    db_path = tmp_path / "cache.db"
    store = LedgerStore(db_path)
    store.close()
    marker = database_untrusted_marker(db_path)
    marker.write_text("untrusted\n", encoding="utf-8")
    os.chmod(marker, 0o600)
    reopened = LedgerStore(db_path)
    try:
        reopened._conn.execute(
            "CREATE TRIGGER late AFTER INSERT ON photos BEGIN SELECT 1; END"
        )
        reopened._conn.commit()
        reopened.mark_strict_rebuild_complete()
        assert reopened.trusted_permissions is False
        assert marker.exists()
    finally:
        reopened.close()


@posix_only
def test_nonregular_cache_path_marks_untrusted_before_connect_error(
    tmp_path: Path,
) -> None:
    """数据库路径不是普通文件时在 connect 抛错前先写不可信标记"""
    db_path = tmp_path / "cache.db"
    db_path.mkdir()
    with pytest.raises(OSError):
        LedgerStore(db_path)
    marker = database_untrusted_marker(db_path)
    assert marker.exists()
    assert stat.S_IMODE(marker.stat().st_mode) == 0o600


@posix_only
def test_readonly_marker_write_does_not_follow_symlink_parent(
    tmp_path: Path, caplog
) -> None:
    """只读异常时父目录是符号链接则不跟随写标记，仅告警"""
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    db_path = real / "cache.db"
    store = LedgerStore(db_path)
    store.close()
    os.chmod(db_path, 0o644)
    link_dir = tmp_path / "link"
    link_dir.symlink_to(real, target_is_directory=True)

    with caplog.at_level("WARNING"):
        with pytest.raises(InsecurePrivatePathError, match="untrusted"):
            LedgerStore(link_dir / "cache.db", read_only=True)

    assert not (real / "cache.db.untrusted").exists()
    assert "Failed to persist untrusted cache marker" in caplog.text


@posix_only
def test_untrusted_marker_failure_paths(tmp_path: Path, monkeypatch, caplog) -> None:
    """覆盖只读标记写入失败、可写标记写入失败与标记检查异常"""
    db_path = tmp_path / "cache.db"
    store = LedgerStore(db_path)
    store.close()
    os.chmod(db_path, 0o644)

    def fail_mark(*_args, **_kwargs):
        raise OSError("marker write failed")

    monkeypatch.setattr(ledger_store_module, "mark_database_untrusted", fail_mark)
    with caplog.at_level("WARNING"):
        with pytest.raises(InsecurePrivatePathError, match="untrusted"):
            LedgerStore(db_path, read_only=True)
    assert "Failed to persist untrusted cache marker" in caplog.text

    with pytest.raises(OSError, match="marker write failed"):
        LedgerStore(db_path)
    monkeypatch.undo()

    os.chmod(db_path, 0o600)
    marker = database_untrusted_marker(db_path)
    marker.unlink(missing_ok=True)
    real_lstat = Path.lstat

    def fail_marker_lstat(self: Path):
        if self == marker:
            raise OSError("permission denied")
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fail_marker_lstat)
    with caplog.at_level("WARNING"):
        assert sqlite_module.database_is_marked_untrusted(db_path) is True
    assert "Cannot inspect untrusted cache marker" in caplog.text


@posix_only
def test_ledger_connect_recovery_failure_closes_connection(
    tmp_path: Path, monkeypatch
) -> None:
    """损坏缓存重建连接再次失败时关闭连接并抛出"""
    db_path = tmp_path / "cache.db"
    store = LedgerStore(db_path)
    store.close()
    calls = 0

    def fake_connect(_path):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise sqlite3.DatabaseError("corrupt")
        raise OSError("reconnect failed")

    monkeypatch.setattr(ledger_store_module, "connect", fake_connect)
    with pytest.raises(OSError, match="reconnect failed"):
        LedgerStore(db_path)
    assert calls == 2


@posix_only
def test_manifest_permission_anomaly_discards_injected_entries_across_reopen(
    tmp_path: Path,
) -> None:
    """清单权限异常隔离重建为全新空清单，跨进程重开不恢复伪造条目"""
    path = tmp_path / "manifest.db"
    manifest = ManifestStore(path)
    manifest.upsert_card(
        CardRecord(
            card_id="card-1",
            identity_source="linux_uuid",
            reliable=True,
            label="SD",
            total_bytes=1024,
            initialized=True,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
    )
    manifest.upsert_entry(
        ManifestEntry(
            card_id="card-1",
            relpath="DCIM/100TEST/IMG_0001.JPG",
            size=10,
            mtime_ns=1000,
            content_hash="a" * 64,
            source="full_hash",
            verified_ts="2026-12-01T00:00:00Z",
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
    )
    assert manifest.entries_for_card("card-1")
    manifest.close()
    os.chmod(path, 0o644)

    first = ManifestStore(path)
    try:
        assert first.trusted_permissions is False
        assert first.entries_for_card("card-1") == {}
        assert first.count_cards() == 0
    finally:
        first.close()

    second = ManifestStore(path)
    try:
        assert second.trusted_permissions is True
        assert second.entries_for_card("card-1") == {}
        assert second.count_cards() == 0
    finally:
        second.close()


@posix_only
def test_manifest_trigger_is_quarantined_and_readonly_rejects_it(
    tmp_path: Path,
) -> None:
    """sqliteX* trigger 注入的清单被只读拒绝，可写/重开均不会保留伪造条目"""
    path = tmp_path / "manifest.db"
    manifest = ManifestStore(path)
    manifest.close()
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA writable_schema=ON")
    trigger_sql = """
        CREATE TRIGGER sqlite_evil AFTER INSERT ON cards
        BEGIN
            INSERT OR REPLACE INTO card_files
                (card_id, relpath, size, mtime_ns, content_hash, source,
                 verified_ts, first_seen_ts, last_seen_ts)
            VALUES (
                NEW.card_id, 'DCIM/EVIL.JPG', 10, 1000,
                'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
                'full_hash', '2026-12-01T00:00:00Z',
                '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z'
            );
        END
    """.strip()
    conn.execute(
        """
        INSERT INTO sqlite_master(type, name, tbl_name, rootpage, sql)
        VALUES ('trigger', 'sqlite_evil', 'cards', 0, ?)
        """,
        (trigger_sql,),
    )
    conn.commit()
    conn.execute("PRAGMA writable_schema=OFF")
    conn.close()
    os.chmod(path, 0o600)

    with pytest.raises(sqlite3.DatabaseError, match="unexpected"):
        ManifestStore(path, read_only=True)

    reopened = ManifestStore(path)
    try:
        assert reopened.trusted_permissions is False
        assert any(
            "unexpected SQLite schema objects" in item
            for item in reopened.permission_anomalies
        )
        triggers = reopened._conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger'"
        ).fetchall()
        assert triggers == []
        reopened.upsert_card(
            CardRecord(
                card_id="card-1",
                identity_source="linux_uuid",
                reliable=True,
                label="SD",
                total_bytes=1024,
                initialized=True,
                first_seen_ts="2026-12-01T00:00:00Z",
                last_seen_ts="2026-12-01T00:00:00Z",
            )
        )
        assert reopened.entries_for_card("card-1") == {}
    finally:
        reopened.close()

    again = ManifestStore(path)
    try:
        assert again.trusted_permissions is True
        assert again.entries_for_card("card-1") == {}
    finally:
        again.close()


@posix_only
def test_untrusted_manifest_refuses_mark_verified(tmp_path: Path, caplog) -> None:
    """清单不可信时 mark_verified 拒绝写入验证时间"""
    path = tmp_path / "manifest.db"
    ManifestStore(path).close()
    os.chmod(path, 0o644)
    store = ManifestStore(path)
    try:
        assert store.trusted_permissions is False
        store.upsert_card(
            CardRecord(
                card_id="card-1",
                identity_source="linux_uuid",
                reliable=True,
                label="SD",
                total_bytes=1024,
                initialized=True,
                first_seen_ts="2026-12-01T00:00:00Z",
                last_seen_ts="2026-12-01T00:00:00Z",
            )
        )
        store.upsert_entry(
            ManifestEntry(
                card_id="card-1",
                relpath="DCIM/100TEST/IMG_0001.JPG",
                size=10,
                mtime_ns=1000,
                content_hash="a" * 64,
                source="full_hash",
                verified_ts=None,
                first_seen_ts="2026-12-01T00:00:00Z",
                last_seen_ts="2026-12-01T00:00:00Z",
            )
        )
        with caplog.at_level("WARNING"):
            store.mark_verified(
                "card-1",
                "DCIM/100TEST/IMG_0001.JPG",
                "b" * 64,
                ts="2026-12-02T00:00:00Z",
            )
        entry = store.get_entry("card-1", "DCIM/100TEST/IMG_0001.JPG")
        assert entry is not None
        assert entry.content_hash == "a" * 64
        assert entry.verified_ts is None
        assert "Refusing to mark manifest entry as verified" in caplog.text
    finally:
        store.close()


@posix_only
def test_nonregular_manifest_path_marks_untrusted_before_connect_error(
    tmp_path: Path,
) -> None:
    """清单路径不是普通文件时在 connect 抛错前先写不可信标记"""
    path = tmp_path / "manifest.db"
    path.mkdir()
    with pytest.raises(OSError):
        ManifestStore(path)
    marker = database_untrusted_marker(path)
    assert marker.exists()
    assert stat.S_IMODE(marker.stat().st_mode) == 0o600


@posix_only
def test_sqlite_helpers_cover_discard_schema_and_fdopen_errors(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """覆盖非普通文件拒绝、删除竞态、未知对象与标记 fdopen 失败分支"""
    db_path = tmp_path / "cache.db"
    db_path.mkdir()
    with pytest.raises(OSError, match="Refusing to remove"):
        discard_database_files(db_path)
    db_path.rmdir()
    db_path.write_bytes(b"")
    real_unlink = Path.unlink

    def raise_missing(self: Path, *args, **kwargs):
        if self == db_path:
            raise FileNotFoundError
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", raise_missing)
    discard_database_files(db_path)
    monkeypatch.undo()

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE photos (a TEXT)")
    conn.execute("CREATE INDEX extra_idx ON photos(a)")
    conn.execute("CREATE TABLE unknown_table (a TEXT)")
    problems = sqlite_schema_problems(
        conn,
        allowed_tables=frozenset({"photos"}),
        allowed_indexes=frozenset(),
    )
    assert any("unexpected index" in item for item in problems)
    assert any("unexpected table" in item for item in problems)
    conn.close()

    def fail_fdopen(_fd, *_args, **_kwargs):
        raise OSError("fdopen failed")

    monkeypatch.setattr(sqlite_module.os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="fdopen failed"):
        sqlite_module.mark_database_untrusted(db_path, "reason")
    monkeypatch.undo()

    # sqliteX* 名称不能被误当作 sqlite_ 内部对象跳过；真实 sqlite_* 仍跳过
    bad = sqlite3.connect(":memory:")
    bad.execute("CREATE TABLE sqliteXtable (a)")
    bad.execute("CREATE VIEW sqliteXv AS SELECT * FROM sqliteXtable")
    bad.execute(
        "CREATE TRIGGER sqliteXtr AFTER INSERT ON sqliteXtable BEGIN SELECT 1; END"
    )
    bad.execute("CREATE INDEX sqliteXidx ON sqliteXtable(a)")
    bad_problems = sqlite_schema_problems(
        bad,
        allowed_tables=frozenset(),
        allowed_indexes=frozenset(),
    )
    joined = "; ".join(bad_problems)
    for name in ("sqliteXtable", "sqliteXv", "sqliteXtr", "sqliteXidx"):
        assert name in joined
    bad.close()

    internal = sqlite3.connect(":memory:")
    internal.execute(
        "CREATE TABLE allowed (id INTEGER PRIMARY KEY AUTOINCREMENT, a TEXT)"
    )
    assert (
        sqlite_schema_problems(
            internal,
            allowed_tables=frozenset({"allowed"}),
            allowed_indexes=frozenset(),
        )
        == []
    )
    internal.close()

    # -journal 边车也纳入权限检查与隔离清理
    db_path.write_bytes(b"")
    journal = db_path.with_name(db_path.name + "-journal")
    journal.write_bytes(b"")
    os.chmod(journal, 0o660)
    assert any(
        "journal sidecar" in item and "broader than 0600" in item
        for item in database_permission_problems(db_path)
    )
    discard_database_files(db_path)
    assert not db_path.exists()
    assert not journal.exists()


@posix_only
def test_ledger_schema_check_and_rebuild_failure_branches(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """覆盖 schema 查询异常、重建复核失败、标记/重连失败分支"""
    db_path = tmp_path / "cache.db"
    store = LedgerStore(db_path)
    store.close()
    with caplog.at_level("WARNING"):
        assert store._schema_is_controlled() is False
    assert "Cannot inspect ledger cache schema" in caplog.text

    os.chmod(db_path, 0o644)
    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(LedgerStore, "_schema_is_controlled", lambda _self: False)
        with pytest.raises(OSError, match="not controlled"):
            LedgerStore(db_path)
    database_untrusted_marker(db_path).unlink(missing_ok=True)
    os.chmod(db_path, 0o600)

    # 权限正常但 schema 含 trigger：标记写入失败分支
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TRIGGER evil AFTER INSERT ON photos BEGIN SELECT 1; END")
    conn.commit()
    conn.close()
    caplog.clear()
    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(
            ledger_store_module,
            "mark_database_untrusted",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("mark fail")),
        )
        with caplog.at_level("WARNING"):
            reopened = LedgerStore(db_path)
        try:
            assert reopened.trusted_permissions is False
        finally:
            reopened.close()
    assert "Failed to persist untrusted cache marker" in caplog.text

    # schema 含 trigger 且二次连接失败
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TRIGGER evil2 AFTER INSERT ON photos BEGIN SELECT 1; END")
    conn.commit()
    conn.close()
    real_connect = ledger_store_module.connect
    calls = 0

    def fail_second_connect(path):
        nonlocal calls
        calls += 1
        if calls == 1:
            return real_connect(path)
        raise OSError("reconnect failed")

    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(ledger_store_module, "connect", fail_second_connect)
        with pytest.raises(OSError, match="reconnect failed"):
            LedgerStore(db_path)
    database_untrusted_marker(db_path).unlink(missing_ok=True)

    # 重建后的二次 schema 复核失败
    fresh = LedgerStore(db_path)
    fresh.close()
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TRIGGER evil3 AFTER INSERT ON photos BEGIN SELECT 1; END")
    conn.commit()
    conn.close()
    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(LedgerStore, "_schema_is_controlled", lambda _self: False)
        with pytest.raises(OSError, match="not controlled"):
            LedgerStore(db_path)
    database_untrusted_marker(db_path).unlink(missing_ok=True)


@posix_only
def test_manifest_failure_branches(tmp_path: Path, monkeypatch, caplog) -> None:
    """覆盖 manifest 只读标记、标记/清除/重连失败与 schema 复核分支"""
    path = tmp_path / "manifest.db"
    ManifestStore(path).close()

    # 只读：标记存在、标记写入失败
    marker = database_untrusted_marker(path)
    marker.write_text("bad\n", encoding="utf-8")
    os.chmod(marker, 0o600)
    with pytest.raises(InsecurePrivatePathError, match="untrusted"):
        ManifestStore(path, read_only=True)
    marker.unlink()
    os.chmod(path, 0o644)
    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(
            manifest_module,
            "mark_database_untrusted",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("mark fail")),
        )
        with caplog.at_level("WARNING"):
            with pytest.raises(InsecurePrivatePathError, match="untrusted"):
                ManifestStore(path, read_only=True)
    assert "Failed to persist untrusted manifest marker" in caplog.text
    os.chmod(path, 0o600)

    # 可写：已有标记、标记写入失败、清除标记失败
    marker.write_text("bad\n", encoding="utf-8")
    os.chmod(marker, 0o600)
    caplog.clear()
    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(
            manifest_module,
            "mark_database_untrusted",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("mark fail")),
        )
        patch_ctx.setattr(
            manifest_module,
            "clear_database_untrusted_marker",
            lambda _path: False,
        )
        with caplog.at_level("WARNING"):
            store = ManifestStore(path)
        try:
            assert store.trusted_permissions is False
        finally:
            store.close()
    assert "Failed to persist untrusted manifest marker" in caplog.text
    assert "Failed to clear untrusted manifest marker" in caplog.text
    marker.unlink(missing_ok=True)

    # 正常权限但 schema 含 trigger：标记/清除失败、重连失败与二次复核失败
    conn = sqlite3.connect(path)
    conn.execute("CREATE TRIGGER evil AFTER INSERT ON cards BEGIN SELECT 1; END")
    conn.commit()
    conn.close()
    caplog.clear()
    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(
            manifest_module,
            "mark_database_untrusted",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("mark fail")),
        )
        patch_ctx.setattr(
            manifest_module,
            "clear_database_untrusted_marker",
            lambda _path: False,
        )
        with caplog.at_level("WARNING"):
            store = ManifestStore(path)
        try:
            assert store.trusted_permissions is False
        finally:
            store.close()
    assert "Failed to persist untrusted manifest marker" in caplog.text
    assert "Failed to clear untrusted manifest marker" in caplog.text

    conn = sqlite3.connect(path)
    conn.execute("CREATE TRIGGER evil2 AFTER INSERT ON cards BEGIN SELECT 1; END")
    conn.commit()
    conn.close()
    real_connect = manifest_module.connect
    calls = 0

    def fail_second_connect(target):
        nonlocal calls
        calls += 1
        if calls == 1:
            return real_connect(target)
        raise OSError("reconnect failed")

    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(manifest_module, "connect", fail_second_connect)
        with pytest.raises(OSError, match="reconnect failed"):
            ManifestStore(path)
    database_untrusted_marker(path).unlink(missing_ok=True)

    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS cards (card_id TEXT PRIMARY KEY)")
    conn.execute("CREATE TRIGGER evil3 AFTER INSERT ON cards BEGIN SELECT 1; END")
    conn.commit()
    conn.close()
    os.chmod(path, 0o600)
    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(ManifestStore, "_schema_is_controlled", lambda _self: False)
        with pytest.raises(OSError, match="not controlled"):
            ManifestStore(path)
    database_untrusted_marker(path).unlink(missing_ok=True)

    # 不可信路径重建后的 schema 复核失败
    os.chmod(path, 0o644)
    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(ManifestStore, "_schema_is_controlled", lambda _self: False)
        with pytest.raises(OSError, match="not controlled"):
            ManifestStore(path)
    database_untrusted_marker(path).unlink(missing_ok=True)

    # 损坏缓存重连失败
    corrupt = tmp_path / "corrupt-manifest.db"
    corrupt.write_bytes(b"not sqlite")
    corrupt.chmod(0o600)
    calls = 0

    def fail_corrupt_reconnect(_target):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise sqlite3.DatabaseError("corrupt")
        raise OSError("reconnect failed")

    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(manifest_module, "connect", fail_corrupt_reconnect)
        with pytest.raises(OSError, match="reconnect failed"):
            ManifestStore(corrupt)


@posix_only
def test_manifest_schema_check_handles_sqlite_error(tmp_path: Path, caplog) -> None:
    """清单 schema 查询失败按不可信处理"""
    store = ManifestStore(tmp_path / "manifest.db")
    store.close()
    with caplog.at_level("WARNING"):
        assert store._schema_is_controlled() is False
    assert "Cannot inspect manifest schema" in caplog.text


@posix_only
def test_manifest_open_tightens_loose_state_dir_with_anomaly(tmp_path: Path) -> None:
    """清单父目录权限过宽时收紧、告警，并标记权限不可信"""
    state = tmp_path / "state"
    state.mkdir()
    os.chmod(state, 0o755)
    store = ManifestStore(state / "manifest.db")
    try:
        assert not store.trusted_permissions
        assert any("broader than 0700" in item for item in store.permission_anomalies)
        assert stat.S_IMODE(state.stat().st_mode) == 0o700
        assert stat.S_IMODE(store.db_path.stat().st_mode) == 0o600
    finally:
        store.close()
