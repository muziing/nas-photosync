"""
本地存储敏感文件权限、符号链接与 journal 清理边界测试

覆盖 SQLite/manifest 文件与 WAL 边车 0600、状态目录 0700、符号链接拒绝、
镜像重建跳过符号链接、journal 目录/文件权限及读写清理异常分支。
"""

from __future__ import annotations

import hashlib
import os
import stat
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import nas_photosync.storage.journal as journal_module
import nas_photosync.storage.ledger_store as ledger_store_module
from nas_photosync.core.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso
from nas_photosync.storage.journal import UploadJournal
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.storage.manifest import ManifestStore
from nas_photosync.storage.sqlite import connect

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
        exif_time="2026-12-01T17:12:30",
        tz="Asia/Shanghai",
        taken_at="2026-12-01T09:12:30Z",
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
