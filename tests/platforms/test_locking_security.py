"""
本地操作锁安全测试

验证锁父目录 0700、锁文件 0600、符号链接拒绝、属主检查、
fchmod 失败容忍以及 fdopen 失败时关闭文件描述符。
"""

from __future__ import annotations

import os
import stat
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

import nas_photosync.platforms.locking as locking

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
def test_lock_parent_and_file_permissions(tmp_path: Path, mask: int) -> None:
    """严格与宽松 umask 下锁目录 0700、锁文件 0600"""
    state = tmp_path / f"state-{mask:o}"
    lock_path = state / "nas-photosync.lock"
    with _umask(mask):
        with locking.operation_lock(lock_path, blocking=False):
            assert lock_path.exists()
    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600


@posix_only
def test_loose_lock_parent_is_tightened(tmp_path: Path, caplog) -> None:
    """已有宽松锁父目录被收紧并告警"""
    state = tmp_path / "state"
    state.mkdir(mode=0o755)
    os.chmod(state, 0o755)
    lock_path = state / "nas-photosync.lock"

    with caplog.at_level("WARNING"):
        with locking.operation_lock(lock_path, blocking=False):
            pass

    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    assert "Tightening permissions of lock directory" in caplog.text


@posix_only
def test_symlink_lock_file_is_rejected(tmp_path: Path) -> None:
    """预置锁文件符号链接被 O_NOFOLLOW 拒绝且不写穿目标"""
    outside = tmp_path / "outside.lock"
    outside.write_text("keep\n", encoding="utf-8")
    lock_path = tmp_path / "nas-photosync.lock"
    lock_path.symlink_to(outside)

    with pytest.raises(locking.LockPathError) as exc_info:
        with locking.operation_lock(lock_path, blocking=False):
            pass
    assert "Cannot use lock file" in str(exc_info.value)
    assert isinstance(exc_info.value, OSError)
    assert outside.read_text(encoding="utf-8") == "keep\n"


@posix_only
def test_lock_file_owner_mismatch_rejected(tmp_path: Path) -> None:
    """锁文件属主与当前用户不一致时拒绝加锁"""
    lock_path = tmp_path / "nas-photosync.lock"
    real_fstat = locking.os.fstat

    def fake_fstat(fd: int):
        result = real_fstat(fd)
        return SimpleNamespace(
            st_mode=result.st_mode,
            st_uid=os.geteuid() + 1,
        )

    locking.os.fstat = fake_fstat  # type: ignore[assignment]
    try:
        with pytest.raises(OSError, match="owned by uid"):
            with locking.operation_lock(lock_path, blocking=False):
                pass
    finally:
        locking.os.fstat = real_fstat  # type: ignore[assignment]


@posix_only
def test_lock_fchmod_failure_is_tolerated(tmp_path: Path, monkeypatch, caplog) -> None:
    """fchmod 失败只记录 debug，不影响加锁"""
    lock_path = tmp_path / "nas-photosync.lock"

    def fail_fchmod(fd: int, mode: int) -> None:
        raise OSError("chmod unsupported")

    monkeypatch.setattr(locking.os, "fchmod", fail_fchmod)
    with caplog.at_level("DEBUG"):
        with locking.operation_lock(lock_path, blocking=False):
            assert lock_path.exists()
    assert "Cannot adjust lock file permissions" in caplog.text


def test_lock_fdopen_failure_closes_fd(tmp_path: Path, monkeypatch) -> None:
    """fdopen 失败时关闭已打开的锁文件 fd"""
    lock_path = tmp_path / "nas-photosync.lock"
    closed: list[int] = []
    real_close = os.close

    def fake_close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    def fail_fdopen(*args, **kwargs):
        raise OSError("fdopen failed")

    monkeypatch.setattr(locking.os, "close", fake_close)
    monkeypatch.setattr(locking.os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="fdopen failed"):
        with locking.operation_lock(lock_path, blocking=False):
            pass
    assert closed


def test_locking_windows_branch_skips_owner_and_fchmod(
    tmp_path: Path, monkeypatch
) -> None:
    """IS_WINDOWS 为真时跳过属主与 fchmod 检查"""
    lock_path = tmp_path / "nas-photosync.lock"
    monkeypatch.setattr(locking, "IS_WINDOWS", True)
    with locking.operation_lock(lock_path, blocking=False):
        assert lock_path.exists()
