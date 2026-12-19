"""
账本本地镜像、outbox 与 host_id 敏感权限测试

覆盖状态/镜像/outbox 目录 0700、段/边车/outbox 文件 0600（umask 022/002）、
符号链接防护与临时文件清理失败分支。
"""

from __future__ import annotations

import hashlib
import os
import stat
from contextlib import contextmanager
from pathlib import Path

import pytest

import nas_photosync.ledger.client as ledger_module
from nas_photosync.core.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso
from nas_photosync.ledger.client import (
    LedgerClient,
    LedgerPaths,
    load_or_create_host_id,
)
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.target.local import LocalBackend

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


def _event() -> LedgerEvent:
    """构造合法上传事件"""
    return LedgerEvent(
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


@posix_only
@pytest.mark.parametrize("mask", [0o022, 0o002])
def test_ledger_paths_permissions(tmp_path: Path, mask: int) -> None:
    """状态/镜像/outbox 目录 0700，host_id/段/边车/outbox 文件 0600"""
    state = tmp_path / f"state-{mask:o}"
    backend = LocalBackend(tmp_path / f"nas-{mask:o}")
    paths = LedgerPaths(
        remote_root="/ledger",
        local_root=state / "ledger",
        outbox_dir=state / "outbox",
        host_id="host-1",
        verify_segments=False,
    )
    with _umask(mask):
        host_id = load_or_create_host_id(paths.local_root)
        store = LedgerStore(state / "cache.db")
        client = LedgerClient(backend, paths, store)
        try:
            pushed = client.append([_event()])
            assert len(pushed) == 1
        finally:
            store.close()

    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    assert stat.S_IMODE(paths.local_root.stat().st_mode) == 0o700
    assert stat.S_IMODE(paths.outbox_dir.stat().st_mode) == 0o700
    mirror = paths.local_root / "host-1" / Path(pushed[0]).name
    assert stat.S_IMODE(mirror.stat().st_mode) == 0o600
    sidecar = mirror.with_name(mirror.name + ".sha256")
    assert stat.S_IMODE(sidecar.stat().st_mode) == 0o600
    host_file = state / "host_id"
    assert host_file.read_text(encoding="utf-8").strip() == host_id
    assert stat.S_IMODE(host_file.stat().st_mode) == 0o600


@posix_only
def test_host_id_symlink_is_not_followed(tmp_path: Path) -> None:
    """host_id 文件为符号链接时不读取/写穿目标，改为原子替换链接本身"""
    state = tmp_path / "state"
    state.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("../evil\n", encoding="utf-8")
    link = state / "host_id"
    link.symlink_to(outside)

    value = load_or_create_host_id(state / "ledger")

    assert link.read_text(encoding="utf-8").strip() == value
    assert not link.is_symlink()
    assert outside.read_text(encoding="utf-8") == "../evil\n"
    assert stat.S_IMODE(link.stat().st_mode) == 0o600


@posix_only
def test_outbox_target_symlink_replace_and_escape(tmp_path: Path) -> None:
    """outbox 目标为根内符号链接时替换链接；越界链接直接拒绝"""
    backend = LocalBackend(tmp_path / "nas")
    paths = LedgerPaths(
        remote_root="/ledger",
        local_root=tmp_path / "state" / "ledger",
        outbox_dir=tmp_path / "state" / "outbox",
        host_id="host-1",
    )
    store = LedgerStore(tmp_path / "state" / "cache.db")
    client = LedgerClient(backend, paths, store)
    try:
        host_dir = paths.outbox_dir / "host-1"
        host_dir.mkdir(parents=True)
        inside_target = host_dir / "target.jsonl"
        inside_target.write_text("keep\n", encoding="utf-8")
        link = host_dir / "seg.jsonl"
        link.symlink_to(inside_target)

        client._write_outbox_segment(link, '{"a":1}\n')

        assert inside_target.read_text(encoding="utf-8") == "keep\n"
        assert not link.is_symlink()
        assert link.read_text(encoding="utf-8") == '{"a":1}\n'

        outside = tmp_path / "outside.jsonl"
        outside.write_text("keep\n", encoding="utf-8")
        escape = host_dir / "escape.jsonl"
        escape.symlink_to(outside)
        with pytest.raises(ledger_module.LedgerPathError):
            client._write_outbox_segment(escape, "new\n")
        assert outside.read_text(encoding="utf-8") == "keep\n"
    finally:
        store.close()


@posix_only
def test_remove_temp_file_logs_when_non_regular(tmp_path: Path, caplog) -> None:
    """清理路径为非普通文件时只记录 debug，不删除目录"""
    directory = tmp_path / "dir.tmp"
    directory.mkdir()
    with caplog.at_level("DEBUG"):
        LedgerClient._remove_temp_file(directory)
    assert "Refusing or failing to remove ledger temp file" in caplog.text
    assert directory.is_dir()


@posix_only
def test_host_id_read_fdopen_failure_closes_fd_and_regenerates(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """读取 host_id 时 fdopen 失败会关闭 fd、告警并重新生成"""
    state = tmp_path / "state"
    state.mkdir()
    host_file = state / "host_id"
    host_file.write_text("old-host\n", encoding="utf-8")
    real_fdopen = os.fdopen
    calls = 0

    def fail_first_fdopen(fd: int, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("fdopen failed")
        return real_fdopen(fd, *args, **kwargs)

    monkeypatch.setattr(ledger_module.os, "fdopen", fail_first_fdopen)
    with caplog.at_level("WARNING"):
        value = load_or_create_host_id(state / "ledger")

    assert value != "old-host"
    assert host_file.read_text(encoding="utf-8").strip() == value
    assert "Failed to read host_id file" in caplog.text


@posix_only
def test_local_ledger_reads_reject_symlinks(tmp_path: Path) -> None:
    """本地镜像段/边车/文本读取统一使用 O_NOFOLLOW 拒绝符号链接"""
    outside = tmp_path / "outside.txt"
    outside.write_text("keep\n", encoding="utf-8")
    link = tmp_path / "link.txt"
    link.symlink_to(outside)

    with pytest.raises(OSError):
        ledger_module._read_text_exact(link)
    with pytest.raises(OSError):
        ledger_module._sha256_file_candidates(link)
    assert outside.read_text(encoding="utf-8") == "keep\n"


@posix_only
def test_local_ledger_fdopen_failure_closes_fd(tmp_path: Path, monkeypatch) -> None:
    """本地账本 fdopen 失败时关闭已打开 fd 并抛出错误"""
    path = tmp_path / "seg.jsonl"
    path.write_text("{}\n", encoding="utf-8")

    def fail_fdopen(*args, **kwargs):
        raise OSError("fdopen failed")

    monkeypatch.setattr(ledger_module.os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="fdopen failed"):
        ledger_module._sha256_file_candidates(path)
    with pytest.raises(OSError, match="fdopen failed"):
        ledger_module._read_text_exact(path)
    assert path.read_text(encoding="utf-8") == "{}\n"
