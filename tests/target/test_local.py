"""LocalBackend 本地敏感文件与符号链接安全测试

覆盖原子写 0600、符号链接文件/目录跳过、根目录包含性、上传/下载/哈希/
临时清理的符号链接防护与错误分支。"""

from __future__ import annotations

import hashlib
import logging
import os
import stat
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.target.local as local_module
import nas_photosync.target.sftp as remote_module
from nas_photosync.target import TargetNotFoundError
from nas_photosync.target.local import LocalBackend
from nas_photosync.target.sftp import SSHConfig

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
def test_write_text_atomic_private_mode(tmp_path: Path, mask: int) -> None:
    """本地后端原子写文本为 0600 且保留精确换行"""
    backend = LocalBackend(tmp_path / f"nas-{mask:o}")
    with _umask(mask):
        backend.write_text_atomic("/ledger/host/a.jsonl", "a\r\nb\n")
    target = backend.root / "ledger" / "host" / "a.jsonl"
    assert target.read_bytes() == b"a\r\nb\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


@posix_only
def test_write_text_atomic_replaces_symlink(tmp_path: Path) -> None:
    """目标为符号链接时原子替换链接本身而不写穿目标"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/ledger")
    inside_target = backend.root / "ledger" / "target.jsonl"
    inside_target.write_text("keep\n", encoding="utf-8")
    link = backend.root / "ledger" / "seg.jsonl"
    link.symlink_to(inside_target)

    with pytest.raises(ValueError, match="traverses symlink"):
        backend.write_text_atomic("/ledger/seg.jsonl", "new\n")

    assert inside_target.read_text(encoding="utf-8") == "keep\n"
    assert link.is_symlink()

    escaping_target = tmp_path / "escaping.jsonl"
    escaping_target.write_text("keep\n", encoding="utf-8")
    escape_link = backend.root / "ledger" / "escape.jsonl"
    escape_link.symlink_to(escaping_target)
    with pytest.raises(ValueError, match="escapes configured root"):
        backend.write_text_atomic("/ledger/escape.jsonl", "new\n")
    assert escaping_target.read_text(encoding="utf-8") == "keep\n"


@posix_only
def test_list_and_hash_skip_symlinks(tmp_path: Path) -> None:
    """目录枚举跳过符号链接文件与目录，且越界符号链接目录被根约束拒绝"""
    backend = LocalBackend(tmp_path / "nas")
    photos = backend.root / "photos"
    photos.mkdir(parents=True)
    (photos / "a.JPG").write_bytes(b"a")
    outside_dir = tmp_path / "outside-photos"
    outside_dir.mkdir()
    (outside_dir / "b.JPG").write_bytes(b"b")
    (photos / "link-dir").symlink_to(outside_dir)
    outside_file = tmp_path / "outside.JPG"
    outside_file.write_bytes(b"outside")
    (photos / "link.JPG").symlink_to(outside_file)

    files = backend.list_files("/photos")
    assert [item.path for item in files] == ["a.JPG"]
    hashes = backend.hash_files("/photos")
    assert hashes == {"a.JPG": hashlib.sha256(b"a").hexdigest()}
    with pytest.raises(ValueError, match="escapes configured root"):
        backend.list_files("/photos/link-dir")


@posix_only
def test_read_text_rejects_symlink_and_closes_on_fdopen_failure(
    tmp_path: Path, monkeypatch
) -> None:
    """read_text 拒绝符号链接；fdopen 失败时关闭 fd"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/ledger")
    target = backend.root / "ledger" / "target.txt"
    target.write_text("keep", encoding="utf-8")
    link = backend.root / "ledger" / "link.txt"
    link.symlink_to(target)
    with pytest.raises(ValueError, match="traverses symlink"):
        backend.read_text("/ledger/link.txt")
    assert target.read_text(encoding="utf-8") == "keep"

    regular = backend.root / "ledger" / "ok.txt"
    regular.write_text("ok", encoding="utf-8")

    def fail_fdopen(*args, **kwargs):
        raise OSError("fdopen failed")

    monkeypatch.setattr(local_module.os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="fdopen failed"):
        backend.read_text("/ledger/ok.txt")


@posix_only
def test_download_file_symlink_and_fdopen_failures(tmp_path: Path, monkeypatch) -> None:
    """下载原语拒绝目标符号链接，并在 fdopen 失败时关闭已打开 fd"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/photos")
    source = backend.root / "photos" / "a.JPG"
    source.write_bytes(b"data")
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"keep")
    destination = tmp_path / "dest" / "a.JPG"
    destination.parent.mkdir()
    destination.symlink_to(outside)
    with pytest.raises(OSError):
        backend.download_file("/photos/a.JPG", destination)
    assert outside.read_bytes() == b"keep"

    real_destination = tmp_path / "dest" / "b.JPG"
    real_fdopen = os.fdopen

    def fail_destination_fdopen(fd: int, mode: str = "r", *args, **kwargs):
        if mode == "wb":
            raise OSError("destination fdopen failed")
        return real_fdopen(fd, mode, *args, **kwargs)

    monkeypatch.setattr(local_module.os, "fdopen", fail_destination_fdopen)
    with pytest.raises(OSError, match="destination fdopen failed"):
        backend.download_file("/photos/a.JPG", real_destination)


def test_list_files_and_hash_files_lstat_error_branches(
    tmp_path: Path, monkeypatch
) -> None:
    """枚举后 lstat 失败的文件被跳过"""
    backend = LocalBackend(tmp_path / "nas")
    photos = backend.root / "photos"
    photos.mkdir(parents=True)
    file_path = photos / "a.JPG"
    file_path.write_bytes(b"a")
    monkeypatch.setattr(
        local_module, "iter_regular_files", lambda base, suffix="": [file_path]
    )
    real_lstat = Path.lstat

    def fail_lstat(self: Path):
        if self == file_path:
            raise OSError("lstat denied")
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fail_lstat)
    assert backend.list_files("/photos") == []
    assert backend.hash_files("/photos") == {}


def test_hash_files_open_error_and_fdopen_failure(tmp_path: Path, monkeypatch) -> None:
    """hash_files 读取失败或 fdopen 失败时跳过并关闭 fd"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/photos")
    path = backend.root / "photos" / "a.JPG"
    path.write_bytes(b"a")

    def fail_open(*args, **kwargs):
        raise OSError("open failed")

    monkeypatch.setattr(local_module, "open_regular_file", fail_open)
    assert backend.hash_files("/photos") == {}
    monkeypatch.undo()

    def fail_fdopen(*args, **kwargs):
        raise OSError("fdopen failed")

    monkeypatch.setattr(local_module.os, "fdopen", fail_fdopen)
    assert backend.hash_files("/photos") == {}


@posix_only
def test_upload_rejects_symlink_target_and_cleans_fdopen_failure(
    tmp_path: Path, monkeypatch
) -> None:
    """上传拒绝符号链接目标；fdopen 失败时关闭源与目标 fd"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/photos/.temp")
    source = tmp_path / "src.JPG"
    source.write_bytes(b"data")
    inside_target = backend.root / "photos" / ".temp" / "target.JPG"
    inside_target.write_bytes(b"keep")
    target = backend.root / "photos" / ".temp" / "link.JPG"
    target.symlink_to(inside_target)

    ok, error = backend.upload(source, "/photos/.temp/link.JPG", 10)
    assert ok is False
    assert error is not None
    assert inside_target.read_bytes() == b"keep"
    assert target.is_symlink()

    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"keep")
    escape = backend.root / "photos" / ".temp" / "escape.JPG"
    escape.symlink_to(outside)
    ok, error = backend.upload(source, "/photos/.temp/escape.JPG", 10)
    assert ok is False
    assert error is not None
    assert outside.read_bytes() == b"keep"

    real_fdopen = os.fdopen

    def fail_destination_fdopen(fd: int, mode: str = "r", *args, **kwargs):
        if mode == "wb":
            raise OSError("target fdopen failed")
        return real_fdopen(fd, mode, *args, **kwargs)

    monkeypatch.setattr(local_module.os, "fdopen", fail_destination_fdopen)
    ok, error = backend.upload(source, "/photos/.temp/other.JPG", 10)
    assert ok is False
    assert "target fdopen failed" in (error or "")


@posix_only
def test_place_no_overwrite_rejects_missing_or_nonregular_temp(
    tmp_path: Path,
) -> None:
    """临时文件缺失或为符号链接时拒绝硬链接并保持目标不存在"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/photos/.temp")
    status, error = backend.place_no_overwrite(
        "/photos/.temp/missing.JPG", "/photos/a.JPG"
    )
    assert status == "error"
    assert error is not None
    assert not (backend.root / "photos" / "a.JPG").exists()

    inside_target = backend.root / "photos" / ".temp" / "target.JPG"
    inside_target.write_bytes(b"keep")
    link = backend.root / "photos" / ".temp" / "link.JPG"
    link.symlink_to(inside_target)
    status, error = backend.place_no_overwrite(
        "/photos/.temp/link.JPG", "/photos/b.JPG"
    )
    assert status == "error"
    assert "traverses symlink" in (error or "")
    assert not (backend.root / "photos" / "b.JPG").exists()


@posix_only
def test_remote_size_and_sha256_reject_symlinks(tmp_path: Path, monkeypatch) -> None:
    """remote_size/sha256 对符号链接返回 None"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/photos")
    target = backend.root / "photos" / "target.JPG"
    target.write_bytes(b"outside")
    link = backend.root / "photos" / "link.JPG"
    link.symlink_to(target)
    assert backend.remote_size("/photos/link.JPG") is None
    assert backend.sha256("/photos/link.JPG") is None
    assert target.read_bytes() == b"outside"

    def fail_fdopen(*args, **kwargs):
        raise OSError("fdopen failed")

    monkeypatch.setattr(local_module.os, "fdopen", fail_fdopen)
    assert backend.sha256("/photos/target.JPG") is None


@posix_only
def test_sync_paths_directory_fsync_failure(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """文件 fsync 成功但目录 fsync 失败只记录 debug 日志"""
    backend = LocalBackend(tmp_path / "nas")
    path = backend.root / "photos" / "a.JPG"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"a")
    real_open = local_module.os.open

    def fail_dir_open(target, flags, *args, **kwargs):
        if Path(target) == path.parent:
            raise OSError("dir open failed")
        return real_open(target, flags, *args, **kwargs)

    monkeypatch.setattr(local_module.os, "open", fail_dir_open)
    with caplog.at_level("DEBUG"):
        backend.sync_paths(["/photos/a.JPG"])
    assert "Failed to fsync directory" in caplog.text


@posix_only
def test_temp_cleanup_rejects_symlinks_and_errors(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """临时清理跳过符号链接/目录，处理 lstat/存在性检查异常"""
    backend = LocalBackend(tmp_path / "nas")
    temp_dir = backend.root / "photos" / ".temp"
    temp_dir.mkdir(parents=True)
    target = temp_dir / "target.JPG"
    target.write_bytes(b"keep")
    link = temp_dir / "link.JPG"
    link.symlink_to(target)
    directory = temp_dir / "dir.JPG"
    directory.mkdir()

    with caplog.at_level("WARNING"):
        assert (
            backend.remove_temp_files(["link.JPG", "dir.JPG"], temp_dir="/photos/.temp")
            == 0
        )
    assert "Refusing to remove non-regular temp file" in caplog.text
    assert target.read_bytes() == b"keep"
    assert link.is_symlink()

    real_lstat = Path.lstat

    def fail_lstat(self: Path):
        if self == link:
            raise OSError("lstat failed")
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fail_lstat)
    with caplog.at_level("DEBUG"):
        assert local_module.LocalBackend._unlink_temp_regular(link) is False
    assert "Cannot inspect temp file" in caplog.text
    monkeypatch.setattr(Path, "lstat", real_lstat)

    old = temp_dir / "old.JPG"
    old.write_bytes(b"old")
    old_time = 1_600_000_000
    os.utime(old, (old_time, old_time))

    real_stat = local_module.os.stat

    def fail_old_stat(path, *args, **kwargs):
        if path == old.name and kwargs.get("dir_fd") is not None:
            raise OSError("lstat stale failed")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(local_module.os, "stat", fail_old_stat)
    with caplog.at_level("DEBUG"):
        assert backend.cleanup_stale_temp("/photos/.temp", 1) == 0
    assert "Failed to inspect stale temp" in caplog.text
    monkeypatch.setattr(local_module.os, "stat", real_stat)

    # 符号链接与非普通文件在清理时被跳过
    assert backend.cleanup_stale_temp("/photos/.temp", 1) == 1
    assert not old.exists()
    assert link.is_symlink()
    assert directory.is_dir()

    def fail_dir_lstat(self: Path):
        if self == temp_dir:
            raise OSError("exists failed")
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fail_dir_lstat)
    with caplog.at_level("DEBUG"):
        assert backend.cleanup_stale_temp("/photos/.temp", 1) == 0
    assert "Refusing to clean redirected local temp directory" in caplog.text
    monkeypatch.setattr(Path, "lstat", real_lstat)


@posix_only
@pytest.mark.parametrize("target_name", ["photos", "ledger"])
def test_redirected_temp_symlink_cannot_clean_or_write(
    tmp_path: Path, target_name: str
) -> None:
    """根内 .temp 指向 photos 或 database/ledger 时拒绝清

    理、删除、上传与硬链接放置，避免误删重定向目录中的普通文件。
    """
    backend = LocalBackend(tmp_path / "nas")
    photos = backend.root / "photos"
    ledger = backend.root / "database" / "ledger"
    photos.mkdir(parents=True)
    ledger.mkdir(parents=True)
    redirected = photos if target_name == "photos" else ledger
    old = redirected / "old.JPG"
    old.write_bytes(b"old")
    old_time = 1_600_000_000
    os.utime(old, (old_time, old_time))
    (photos / ".temp").symlink_to(redirected, target_is_directory=True)

    assert backend.cleanup_stale_temp("/photos/.temp", 1) == 0
    assert old.exists()
    assert backend.remove_temp_files(["old.JPG"], temp_dir="/photos/.temp") == 0
    assert old.exists()

    source = tmp_path / "src.JPG"
    source.write_bytes(b"data")
    ok, error = backend.upload(source, "/photos/.temp/new.JPG", 10)
    assert ok is False
    assert error is not None
    assert not (redirected / "new.JPG").exists()

    status, error = backend.place_no_overwrite(
        "/photos/.temp/old.JPG", "/photos/final.JPG"
    )
    assert status == "error"
    assert error is not None
    assert not (photos / "final.JPG").exists()
    assert old.exists()


@posix_only
def test_intermediate_symlink_directory_is_rejected(tmp_path: Path) -> None:
    """根内中间符号链接目录不能作为写入/清理路径"""
    backend = LocalBackend(tmp_path / "nas")
    photos = backend.root / "photos"
    ledger = backend.root / "ledger"
    photos.mkdir(parents=True)
    ledger.mkdir(parents=True)
    (photos / "link").symlink_to(ledger, target_is_directory=True)

    with pytest.raises(ValueError, match="traverses symlink"):
        backend.write_text_atomic("/photos/link/a.jsonl", "data\n")
    assert not (ledger / "a.jsonl").exists()
    assert backend.cleanup_stale_temp("/photos/link", 1) == 0


@posix_only
def test_place_no_overwrite_verifies_final_inode(tmp_path: Path, monkeypatch) -> None:
    """硬链接后最终文件若不是同一 inode 则清理并返回错误"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/photos/.temp")
    temp = backend.root / "photos" / ".temp" / "a.JPG"
    temp.write_bytes(b"data")
    final_dir = backend.root / "photos"

    def fake_link(
        src: str,
        dst: str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
        follow_symlinks: bool = True,
    ) -> None:
        del src, src_dir_fd, follow_symlinks
        fd = os.open(
            dst,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
            dir_fd=dst_dir_fd,
        )
        os.write(fd, b"different")
        os.close(fd)

    monkeypatch.setattr(local_module.os, "link", fake_link)
    status, error = backend.place_no_overwrite(
        "/photos/.temp/a.JPG", "/photos/final.JPG"
    )
    assert status == "error"
    assert "changed during placement" in (error or "")
    assert not (final_dir / "final.JPG").exists()
    assert temp.exists()


@posix_only
def test_temp_cleanup_windows_fallback(tmp_path: Path, monkeypatch) -> None:
    """Windows 分支按路径清理临时文件并跳过符号链接"""
    backend = LocalBackend(tmp_path / "nas")
    temp_dir = backend.root / "photos" / ".temp"
    temp_dir.mkdir(parents=True)
    old = temp_dir / "old.JPG"
    old.write_bytes(b"old")
    old_time = 1_600_000_000
    os.utime(old, (old_time, old_time))
    target = temp_dir / "target.JPG"
    target.write_bytes(b"keep")
    link = temp_dir / "link.JPG"
    link.symlink_to(target)
    monkeypatch.setattr(local_module.os, "name", "nt")
    assert backend.cleanup_stale_temp("/photos/.temp", 1) == 1
    assert not old.exists()
    assert link.is_symlink()
    assert target.read_bytes() == b"keep"

    normal = temp_dir / "normal.JPG"
    normal.write_bytes(b"data")
    assert (
        backend.remove_temp_files(["normal.JPG", "link.JPG"], temp_dir="/photos/.temp")
        == 1
    )
    assert not normal.exists()
    assert link.is_symlink()


@posix_only
def test_non_directory_component_is_rejected(tmp_path: Path) -> None:
    """中间组件是普通文件时拒绝路径"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/photos")
    (backend.root / "photos" / "file").write_bytes(b"x")
    with pytest.raises(ValueError, match="non-directory component"):
        backend._local_path("/photos/file/child")


@posix_only
def test_upload_target_open_failure_closes_source_fd(tmp_path: Path) -> None:
    """目标打开失败时关闭已打开源 fd 并返回失败"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/photos/.temp")
    directory_target = backend.root / "photos" / ".temp" / "dir"
    directory_target.mkdir()
    source = tmp_path / "src.JPG"
    source.write_bytes(b"data")
    ok, error = backend.upload(source, "/photos/.temp/dir", 10)
    assert ok is False
    assert error is not None
    assert directory_target.is_dir()


@posix_only
def test_place_no_overwrite_error_branches(tmp_path: Path, monkeypatch, caplog) -> None:
    """覆盖目录 fd 打开、最终 stat/清理与临时文件删除失败分支"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/photos/.temp")
    temp = backend.root / "photos" / ".temp" / "a.JPG"
    temp.write_bytes(b"data")

    # 最终目录不存在导致 open dir 失败
    status, error = backend.place_no_overwrite(
        "/photos/.temp/a.JPG", "/missing/final.JPG"
    )
    assert status == "error"
    assert error is not None

    # 硬链接成功但最终 stat 失败
    real_link = local_module.os.link

    def link_then_remove(src, dst, **kwargs):
        real_link(src, dst, **kwargs)
        os.unlink(dst, dir_fd=kwargs.get("dst_dir_fd"))

    monkeypatch.setattr(local_module.os, "link", link_then_remove)
    status, error = backend.place_no_overwrite(
        "/photos/.temp/a.JPG", "/photos/statfail.JPG"
    )
    assert status == "error"
    assert error is not None
    monkeypatch.setattr(local_module.os, "link", real_link)

    # 最终 inode 不一致且清理最终文件失败
    def fake_link(src, dst, **kwargs):
        del src
        fd = os.open(
            dst,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
            dir_fd=kwargs.get("dst_dir_fd"),
        )
        os.write(fd, b"other")
        os.close(fd)

    real_unlink = local_module.os.unlink

    def fail_final_unlink(path, *args, **kwargs):
        if path == "mismatch.JPG":
            raise OSError("unlink final failed")
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(local_module.os, "link", fake_link)
    monkeypatch.setattr(local_module.os, "unlink", fail_final_unlink)
    status, error = backend.place_no_overwrite(
        "/photos/.temp/a.JPG", "/photos/mismatch.JPG"
    )
    assert status == "error"
    assert "changed during placement" in (error or "")
    monkeypatch.setattr(local_module.os, "link", real_link)
    monkeypatch.setattr(local_module.os, "unlink", real_unlink)

    # 硬链接成功后删除临时文件失败只记录日志
    def fail_temp_unlink(path, *args, **kwargs):
        if path == temp.name and kwargs.get("dir_fd") is not None:
            raise OSError("remove temp failed")
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(local_module.os, "unlink", fail_temp_unlink)
    with caplog.at_level("DEBUG"):
        status, error = backend.place_no_overwrite(
            "/photos/.temp/a.JPG", "/photos/ok.JPG"
        )
    assert (status, error) == ("new", None)
    assert temp.exists()
    assert "Failed to remove local temp file after link" in caplog.text
    monkeypatch.setattr(local_module.os, "unlink", real_unlink)


@posix_only
def test_place_no_overwrite_windows_branch(tmp_path: Path, monkeypatch) -> None:
    """Windows 分支按路径完成硬链接、inode 校验与清理"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/photos/.temp")
    temp = backend.root / "photos" / ".temp" / "a.JPG"
    temp.write_bytes(b"data")
    monkeypatch.setattr(local_module.os, "name", "nt")
    status, error = backend.place_no_overwrite("/photos/.temp/a.JPG", "/photos/win.JPG")
    assert (status, error) == ("new", None)
    assert (backend.root / "photos" / "win.JPG").read_bytes() == b"data"

    temp.write_bytes(b"data2")
    real_link = local_module.os.link

    def fake_link(src, dst, **kwargs):
        del src, kwargs
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, b"different")
        os.close(fd)

    monkeypatch.setattr(local_module.os, "link", fake_link)
    status, error = backend.place_no_overwrite(
        "/photos/.temp/a.JPG", "/photos/win2.JPG"
    )
    assert status == "error"
    assert "changed during placement" in (error or "")
    assert not (backend.root / "photos" / "win2.JPG").exists()
    monkeypatch.setattr(local_module.os, "link", real_link)


@posix_only
def test_remote_size_directory_and_sync_paths_redirected(
    tmp_path: Path, caplog
) -> None:
    """目录返回 None；sync_paths 跳过被符号链接重定向的路径"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/photos/sub")
    assert backend.remote_size("/photos/sub") is None
    real = tmp_path / "real"
    real.mkdir()
    (real / "old.JPG").write_bytes(b"old")
    old_time = 1_600_000_000
    os.utime(real / "old.JPG", (old_time, old_time))
    (backend.root / "photos" / "link").symlink_to(real, target_is_directory=True)
    with caplog.at_level("DEBUG"):
        backend.sync_paths(["/photos/link/old.JPG"])
    assert "Refusing to fsync redirected path" in caplog.text
    assert (real / "old.JPG").exists()


@posix_only
def test_temp_cleanup_edge_branches(tmp_path: Path, monkeypatch, caplog) -> None:
    """覆盖临时目录缺失/非目录/lstat 失败/解析不一致/dirfd 打开失败"""
    backend = LocalBackend(tmp_path / "nas")
    # 临时目录不存在
    assert backend.remove_temp_files(["a.JPG"], temp_dir="/photos/.temp") == 0
    # 临时目录是普通文件
    backend.ensure_dir("/photos")
    temp_file = backend.root / "photos" / ".temp"
    temp_file.write_bytes(b"not a dir")
    assert backend.remove_temp_files(["a.JPG"], temp_dir="/photos/.temp") == 0
    with caplog.at_level("WARNING"):
        assert backend.cleanup_stale_temp("/photos/.temp", 1) == 0
    assert "Refusing to clean local temp directory" in caplog.text

    # 临时目录 lstat 第二次失败
    temp_file.unlink()
    temp_dir = temp_file
    temp_dir.mkdir()
    real_lstat = Path.lstat
    calls = 0

    def fail_second_lstat(self: Path):
        nonlocal calls
        if self == temp_dir:
            calls += 1
            if calls == 2:
                raise OSError("lstat edge")
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fail_second_lstat)
    with caplog.at_level("DEBUG"):
        assert backend.cleanup_stale_temp("/photos/.temp", 1) == 0
    assert "Failed to inspect temp directory" in caplog.text
    monkeypatch.setattr(Path, "lstat", real_lstat)

    # 解析后与预期临时目录不一致
    real_resolve = Path.resolve
    resolve_calls = 0

    def redirected_resolve(self: Path, *args, **kwargs):
        nonlocal resolve_calls
        if self == temp_dir:
            resolve_calls += 1
            if resolve_calls == 1:
                return tmp_path / "elsewhere"
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(backend, "_local_path", lambda remote: temp_dir)
    monkeypatch.setattr(Path, "resolve", redirected_resolve)
    with caplog.at_level("WARNING"):
        assert backend.cleanup_stale_temp("/photos/.temp", 1) == 0
    assert "Refusing to clean redirected local temp directory" in caplog.text
    monkeypatch.undo()

    # dirfd 打开失败
    original_open = local_module.LocalBackend._open_dir_no_follow

    def fail_open(path: Path) -> int:
        raise OSError("dirfd failed")

    monkeypatch.setattr(
        local_module.LocalBackend, "_open_dir_no_follow", staticmethod(fail_open)
    )
    with caplog.at_level("WARNING"):
        assert backend.cleanup_stale_temp("/photos/.temp", 1) == 0
    assert "Refusing to clean local temp directory" in caplog.text
    monkeypatch.setattr(
        local_module.LocalBackend,
        "_open_dir_no_follow",
        staticmethod(original_open),
    )


@posix_only
def test_temp_cleanup_windows_lstat_error_branch(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """Windows 清理分支跳过 lstat 失败的条目并忽略非法名称"""
    backend = LocalBackend(tmp_path / "nas")
    temp_dir = backend.root / "photos" / ".temp"
    temp_dir.mkdir(parents=True)
    bad = temp_dir / "bad.JPG"
    bad.write_bytes(b"x")
    monkeypatch.setattr(local_module.os, "name", "nt")
    assert (
        backend.remove_temp_files(["", "..", "missing.JPG"], temp_dir="/photos/.temp")
        == 0
    )
    real_lstat = Path.lstat

    def fail_bad_lstat(self: Path):
        if self == bad:
            raise OSError("lstat bad")
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fail_bad_lstat)
    with caplog.at_level("DEBUG"):
        assert backend.cleanup_stale_temp("/photos/.temp", 1) == 0
    assert "Failed to inspect stale temp" in caplog.text


@posix_only
def test_rootless_backend_rejects_symlinks_and_non_directory(tmp_path: Path) -> None:
    """root=None 时同样逐段拒绝符号链接与非目录中间组件"""
    backend = LocalBackend(None)
    real = tmp_path / "real"
    real.mkdir()
    (real / "a.JPG").write_bytes(b"data")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="traverses symlink"):
        backend._local_path(str(link / "a.JPG"))
    with pytest.raises(ValueError, match="non-directory component"):
        backend._local_path(str(real / "a.JPG" / "child"))
    # 不存在的路径段允许后续创建
    assert backend._local_path(str(tmp_path / "missing" / "x.JPG")) == (
        tmp_path / "missing" / "x.JPG"
    )
    assert backend.cleanup_stale_temp(str(link), 1) == 0


@posix_only
def test_root_none_relative_symlink_components_rejected(
    tmp_path: Path, monkeypatch
) -> None:
    """root=None 相对路径的首组件符号链接同样被拒绝，含相对 .temp 重定向"""
    real = tmp_path / "real"
    real.mkdir()
    old = real / "old.JPG"
    old.write_bytes(b"old")
    old_time = 1_600_000_000
    os.utime(old, (old_time, old_time))
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    backend = LocalBackend(None)
    with pytest.raises(ValueError, match="traverses symlink"):
        backend._local_path("link/a.JPG")
    with pytest.raises(ValueError, match="traverses symlink"):
        backend._local_path("link/.temp")
    assert backend.cleanup_stale_temp("link/.temp", 1) == 0
    assert backend.remove_temp_files(["old.JPG"], temp_dir="link/.temp") == 0
    source = tmp_path / "src.JPG"
    source.write_bytes(b"data")
    ok, error = backend.upload(source, "link/.temp/new.JPG", 10)
    assert ok is False
    assert error is not None
    assert old.exists()
    assert not (real / "new.JPG").exists()


@posix_only
def test_upload_missing_source_preserves_existing_target(tmp_path: Path) -> None:
    """源文件打开失败时不删除已存在的目标文件"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/photos/.temp")
    existing = backend.root / "photos" / ".temp" / "existing.JPG"
    existing.write_bytes(b"keep")
    missing = tmp_path / "missing.JPG"
    ok, error = backend.upload(missing, "/photos/.temp/existing.JPG", 10)
    assert ok is False
    assert error is not None
    assert existing.read_bytes() == b"keep"


@posix_only
def test_root_itself_may_be_symlink_anchor(tmp_path: Path) -> None:
    """LocalBackend root 自身可作为符号链接信任锚，其下组件仍受保护"""
    real_root = tmp_path / "real-root"
    real_root.mkdir()
    root_link = tmp_path / "root-link"
    root_link.symlink_to(real_root, target_is_directory=True)
    backend = LocalBackend(root_link)
    backend.ensure_dir("/photos/.temp")
    backend.write_text_atomic("/photos/a.txt", "data\n")
    assert (real_root / "photos" / "a.txt").read_text(encoding="utf-8") == "data\n"
    assert backend.read_text("/photos/a.txt") == "data\n"

    source = tmp_path / "src.JPG"
    source.write_bytes(b"payload")
    ok, error = backend.upload(source, "/photos/.temp/upload.txt", 10)
    assert (ok, error) == (True, None)
    assert (real_root / "photos" / ".temp" / "upload.txt").read_bytes() == b"payload"
    assert backend.read_text("/photos/.temp/upload.txt") == "payload"

    status, place_error = backend.place_no_overwrite(
        "/photos/.temp/upload.txt", "/photos/final.txt"
    )
    assert (status, place_error) == ("new", None)
    assert (real_root / "photos" / "final.txt").read_bytes() == b"payload"
    assert backend.sha256("/photos/final.txt") is not None
    assert root_link.is_symlink()

    # 根以下仍拒绝符号链接
    (real_root / "photos" / "escape").symlink_to(
        real_root / "photos", target_is_directory=True
    )
    with pytest.raises(ValueError, match="traverses symlink"):
        backend.read_text("/photos/escape/a.txt")


def test_read_text_enforces_size_limit_before_and_during_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """本地 read_text 按 16 MiB 上限（测试注入小阈值）拒绝超大文件"""
    import types

    from nas_photosync.target import TargetUnavailableError

    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/ledger")
    target = backend.root / "ledger" / "large.txt"
    target.write_bytes(b"0123456789")
    monkeypatch.setattr(local_module, "MAX_TEXT_RESPONSE_BYTES", 4)
    with pytest.raises(TargetUnavailableError, match="exceeds size limit"):
        backend.read_text("/ledger/large.txt")

    real_fstat = local_module.os.fstat

    def fake_fstat(fd: int):
        """让 fstat 报告小文件，覆盖读取上限加一字节的兜底分支"""
        info = real_fstat(fd)
        return types.SimpleNamespace(
            st_mode=info.st_mode,
            st_ino=info.st_ino,
            st_dev=info.st_dev,
            st_uid=getattr(info, "st_uid", 0),
            st_size=1,
        )

    monkeypatch.setattr(local_module.os, "fstat", fake_fstat)
    with pytest.raises(TargetUnavailableError, match="exceeds size limit"):
        backend.read_text("/ledger/large.txt")


def test_read_text_uses_smaller_sidecar_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`.sha256` 边车读取使用更小的 4 KiB 上限"""
    from nas_photosync.target import TargetUnavailableError

    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/ledger")
    sidecar = backend.root / "ledger" / "seg.jsonl.sha256"
    sidecar.write_bytes(b"a" * 64 + b"\n")
    monkeypatch.setattr(local_module, "MAX_TEXT_RESPONSE_BYTES", 1024)
    monkeypatch.setattr(local_module, "MAX_SIDECAR_RESPONSE_BYTES", 8)
    with pytest.raises(TargetUnavailableError, match="exceeds size limit"):
        backend.read_text("/ledger/seg.jsonl.sha256")


class TestSSHConfig:
    """SSH 配置测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """默认显式测试 POSIX 连接复用分支"""
        monkeypatch.setattr(remote_module, "IS_WINDOWS", False)

    def test_secure_defaults(self):
        """默认启用主机密钥校验和 BatchMode"""
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        cmd = config.ssh_base_cmd()

        assert "StrictHostKeyChecking=yes" in cmd
        assert "BatchMode=yes" in cmd
        assert all("/dev/null" not in part for part in cmd)
        assert any("UserKnownHostsFile=" in part for part in cmd)
        assert any("ControlMaster=auto" in part for part in cmd)
        assert "ServerAliveInterval=15" in cmd
        assert "ServerAliveCountMax=4" in cmd

    def test_scp_and_sftp_ports(self):
        """scp/sftp 使用 -P 指定端口"""
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        assert config.scp_base_cmd()[:3] == ["scp", "-P", "2222"]
        assert config.sftp_base_cmd()[:3] == ["sftp", "-P", "2222"]

    def test_check_known_host_found(self):
        """known_hosts 中存在主机密钥"""
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        with patch("subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = "host key"
            assert config.check_known_host() is True
            # 非默认端口必须使用 [host]:port 形式
            assert "[nas.local]:2222" in run.call_args.args[0]

    def test_check_known_host_default_port_uses_plain_host(self):
        """22 端口使用 OpenSSH 的纯主机名 known_hosts 记录"""
        config = SSHConfig(
            host="nas.local",
            port=22,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        with patch("subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = "host key"
            assert config.check_known_host() is True
            assert "nas.local" in run.call_args.args[0]
            assert "[nas.local]:22" not in run.call_args.args[0]

    def test_check_known_host_missing(self):
        """known_hosts 中缺少主机密钥"""
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        with patch("subprocess.run") as run:
            run.return_value.returncode = 1
            run.return_value.stdout = ""
            assert config.check_known_host() is False

    def test_rejects_disabled_host_key_checking(self):
        """直接构造也拒绝关闭主机密钥校验"""
        with pytest.raises(ValueError, match="strict_host_key_checking must remain"):
            SSHConfig(
                host="nas.local",
                port=2222,
                username="user",
                key_path="~/.ssh/id_ed25519",
                strict_host_key_checking=False,
            )

    def test_rejects_non_bool_security_flags(self):
        """直接构造拒绝非 True 的布尔安全开关"""
        with pytest.raises(ValueError, match="strict_host_key_checking must remain"):
            SSHConfig(
                host="nas.local",
                port=2222,
                username="user",
                key_path="~/.ssh/id_ed25519",
                strict_host_key_checking=1,  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="batch_mode must remain"):
            SSHConfig(
                host="nas.local",
                port=2222,
                username="user",
                key_path="~/.ssh/id_ed25519",
                batch_mode=None,  # type: ignore[arg-type]
            )

    def test_windows_disables_connection_multiplexing(self, monkeypatch):
        """Windows 平台不生成 ControlMaster/ControlPath/ControlPersist"""
        monkeypatch.setattr(remote_module, "IS_WINDOWS", True)
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )

        for cmd in (
            config.ssh_base_cmd(),
            config.scp_base_cmd(),
            config.sftp_base_cmd(),
        ):
            assert not any("Control" in part for part in cmd)
            # 安全相关选项必须保留
            assert "StrictHostKeyChecking=yes" in cmd
            assert "BatchMode=yes" in cmd

    def test_control_path_uses_private_xdg_runtime_directory(
        self, monkeypatch, tmp_path
    ):
        """POSIX ControlPath 默认使用 XDG_RUNTIME_DIR 下的 0700 目录并含 %C"""
        runtime = tmp_path / "runtime"
        runtime.mkdir(mode=0o700)
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        expected_dir = runtime / "nas-photosync"
        assert config.control_path == str(expected_dir / "ssh-%C")
        assert "%C" in config.control_path
        assert expected_dir.is_dir()
        if os.name != "nt":
            assert expected_dir.stat().st_mode & 0o777 == 0o700

    def test_control_path_falls_back_to_uid_temp_directory(self, monkeypatch, tmp_path):
        """XDG_RUNTIME_DIR 缺失时回退到按 UID 隔离的 0700 临时目录"""
        monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
        temp_root = tmp_path / "tmp"
        temp_root.mkdir()
        monkeypatch.setattr(
            remote_module.tempfile, "gettempdir", lambda: str(temp_root)
        )
        uid = getattr(os, "getuid", lambda: "user")()
        expected_dir = temp_root / f"nas-photosync-{uid}"
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        assert config.control_path == str(expected_dir / "ssh-%C")
        assert expected_dir.is_dir()
        if os.name != "nt":
            assert expected_dir.stat().st_mode & 0o777 == 0o700

    def test_control_path_falls_back_when_xdg_directory_unusable(
        self, monkeypatch, tmp_path, caplog
    ):
        """XDG_RUNTIME_DIR 下目标不是目录时告警并回退"""
        runtime = tmp_path / "runtime"
        runtime.mkdir()
        (runtime / "nas-photosync").write_text("not a directory", encoding="utf-8")
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
        temp_root = tmp_path / "tmp"
        temp_root.mkdir()
        monkeypatch.setattr(
            remote_module.tempfile, "gettempdir", lambda: str(temp_root)
        )
        uid = getattr(os, "getuid", lambda: "user")()
        with caplog.at_level(logging.WARNING):
            config = SSHConfig(
                host="nas.local",
                port=2222,
                username="user",
                key_path="~/.ssh/id_ed25519",
            )
        assert config.control_path == str(temp_root / f"nas-photosync-{uid}" / "ssh-%C")
        assert "Cannot use SSH control path directory" in caplog.text

    def test_control_path_ignores_relative_xdg_runtime_dir(
        self, monkeypatch, tmp_path, caplog
    ):
        """非绝对的 XDG_RUNTIME_DIR 被忽略并回退到私有临时目录"""
        monkeypatch.setenv("XDG_RUNTIME_DIR", "relative/runtime")
        temp_root = tmp_path / "tmp"
        temp_root.mkdir()
        monkeypatch.setattr(
            remote_module.tempfile, "gettempdir", lambda: str(temp_root)
        )
        uid = getattr(os, "getuid", lambda: "user")()
        with caplog.at_level(logging.WARNING):
            config = SSHConfig(
                host="nas.local",
                port=2222,
                username="user",
                key_path="~/.ssh/id_ed25519",
            )
        assert config.control_path == str(temp_root / f"nas-photosync-{uid}" / "ssh-%C")
        assert "non-absolute XDG_RUNTIME_DIR" in caplog.text

    def test_control_path_raises_when_no_private_directory_available(
        self, monkeypatch, tmp_path
    ):
        """所有候选目录都无法安全创建时抛出 OSError"""
        monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
        temp_root = tmp_path / "tmp"
        temp_root.mkdir()
        monkeypatch.setattr(
            remote_module.tempfile, "gettempdir", lambda: str(temp_root)
        )
        uid = getattr(os, "getuid", lambda: "user")()
        (temp_root / f"nas-photosync-{uid}").write_text("file", encoding="utf-8")
        with pytest.raises(OSError, match="cannot create private SSH control"):
            SSHConfig(
                host="nas.local",
                port=2222,
                username="user",
                key_path="~/.ssh/id_ed25519",
            )

    @pytest.mark.parametrize(
        ("field", "value", "match"),
        [
            ("host", "-oProxyCommand=evil", "must not start with"),
            ("username", "-oProxyCommand=evil", "must not start with"),
            ("host", "", "must not be empty"),
            ("username", "", "must not be empty"),
            ("host", "nas local", "whitespace or control"),
            ("host", "nas\nlocal", "whitespace or control"),
            ("host", "nas\x1b[31m", "whitespace or control"),
            ("username", "user name", "whitespace or control"),
            ("username", "user\tname", "whitespace or control"),
            ("username", "user\x00name", "whitespace or control"),
            ("host", "user@nas", "forbidden character"),
            ("username", "user@host", "forbidden character"),
            ("host", "nas/path", "forbidden character"),
            ("username", r"domain\user", "forbidden character"),
            ("username", "user:pass", "forbidden character"),
        ],
    )
    def test_rejects_unsafe_host_and_username(self, field, value, match):
        """主机/用户名以 - 开头、含空白/控制字符或分隔符时拒绝"""
        kwargs = {
            "host": "nas.local",
            "port": 22,
            "username": "user",
            "key_path": "~/.ssh/id_ed25519",
        }
        kwargs[field] = value
        with pytest.raises(ValueError, match=match):
            SSHConfig(**kwargs)

    def test_rejects_non_string_host_and_username(self):
        """非字符串主机/用户名直接报错"""
        with pytest.raises(ValueError, match="must be a string"):
            SSHConfig(
                host=123,  # type: ignore[arg-type]
                port=22,
                username="user",
                key_path="~/.ssh/id_ed25519",
            )
        with pytest.raises(ValueError, match="must be a string"):
            SSHConfig(
                host="nas.local",
                port=22,
                username=123,  # type: ignore[arg-type]
                key_path="~/.ssh/id_ed25519",
            )

    def test_check_known_host_ssh_keygen_missing(self, caplog):
        """ssh-keygen 缺失时返回 False 并给出明确安装提示"""
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        with patch("subprocess.run", side_effect=FileNotFoundError("ssh-keygen")):
            with caplog.at_level(logging.ERROR):
                assert config.check_known_host() is False

        assert "ssh-keygen" in caplog.text
        assert "OpenSSH" in caplog.text

    def test_rejects_disabled_batch_mode(self):
        """直接构造也拒绝关闭 BatchMode"""
        with pytest.raises(ValueError, match="batch_mode must remain"):
            SSHConfig(
                host="nas.local",
                port=22,
                username="user",
                key_path="~/.ssh/id_ed25519",
                batch_mode=False,
            )


class TestLocalBackend:
    """本地后端测试"""

    def test_capabilities(self, tmp_path):
        """本地后端声明完整的文件与哈希能力"""
        backend = LocalBackend(tmp_path / "nas")

        assert backend.capabilities.atomic_no_overwrite is True
        assert backend.capabilities.atomic_replace is True
        assert backend.capabilities.remote_hash is True
        assert backend.capabilities.remote_fsync is True
        assert backend.capabilities.mtime is True

    def test_file_operations(self, tmp_path):
        """读写、列表、删除"""
        backend = LocalBackend(tmp_path / "nas")
        backend.ensure_dir("/ledger/host")
        backend.write_text_atomic("/ledger/host/a.jsonl", '{"a":1}\n')
        backend.write_text_atomic("/ledger/host/b.jsonl", '{"b":2}\n')

        assert backend.exists("/ledger/host/a.jsonl")
        assert backend.read_text("/ledger/host/a.jsonl") == '{"a":1}\n'
        files = backend.list_files("/ledger", suffix=".jsonl")
        assert {item.path for item in files} == {
            "host/a.jsonl",
            "host/b.jsonl",
        }

        backend.delete_file("/ledger/host/a.jsonl")
        assert not backend.exists("/ledger/host/a.jsonl")

    def test_hash_files(self, tmp_path):
        """本地哈希计算"""
        backend = LocalBackend(tmp_path / "nas")
        backend.ensure_dir("/photos")
        path = tmp_path / "nas" / "photos" / "a.JPG"
        path.write_bytes(b"hello")

        hashes = backend.hash_files("/photos")
        assert hashes == {"a.JPG": hashlib.sha256(b"hello").hexdigest()}

    def test_download_file(self, tmp_path):
        """下载原语复制文件并返回字节数，缺失文件抛出不存在错误"""
        backend = LocalBackend(tmp_path / "nas")
        backend.ensure_dir("/photos")
        (tmp_path / "nas" / "photos" / "a.JPG").write_bytes(b"hello")
        destination = tmp_path / "dest" / "a.JPG"

        assert backend.download_file("/photos/a.JPG", destination) == 5
        assert destination.read_bytes() == b"hello"
        with pytest.raises(TargetNotFoundError, match="not found"):
            backend.download_file("/photos/missing", tmp_path / "missing")


class TestLocalBackendEdges:
    """本地后端边界行为测试"""

    def test_list_missing_directory_returns_empty(self, tmp_path):
        backend = LocalBackend(tmp_path / "nas")
        assert backend.list_files("/missing") == []

    def test_run_exiftool_uses_argv_without_shell(self, tmp_path):
        """本地 exiftool 通过 argv 列表调用并使用 -- 结束选项"""
        backend = LocalBackend(tmp_path / "nas")
        completed = MagicMock(returncode=0, stdout="[]", stderr="")

        with patch.object(
            local_module.subprocess, "run", return_value=completed
        ) as run:
            assert backend.run_exiftool("/photos", 12) == "[]"

        argv = run.call_args.args[0]
        assert isinstance(argv, list)
        assert argv[0] == "exiftool"
        assert "-j" in argv
        assert argv[-2:] == ["--", "/photos"]
        assert run.call_args.kwargs["timeout"] == 12
        assert run.call_args.kwargs.get("shell") is False

    @pytest.mark.parametrize("returncode", [0, 1])
    def test_run_exiftool_tolerates_minor_exit_codes(self, tmp_path, returncode):
        """exiftool 返回 0 或 1 时返回 stdout"""
        backend = LocalBackend(tmp_path / "nas")
        completed = MagicMock(returncode=returncode, stdout='[{"a":1}]', stderr="")
        with patch.object(local_module.subprocess, "run", return_value=completed):
            assert backend.run_exiftool("/photos") == '[{"a":1}]'

    def test_run_exiftool_fatal_exit_raises(self, tmp_path):
        """exiftool 返回码大于 1 时抛出运行错误"""
        backend = LocalBackend(tmp_path / "nas")
        completed = MagicMock(returncode=2, stdout="", stderr="bad args")
        with patch.object(local_module.subprocess, "run", return_value=completed):
            with pytest.raises(RuntimeError, match="Local exiftool failed"):
                backend.run_exiftool("/photos")

    @pytest.mark.parametrize(
        "photo_root",
        [
            "",
            "-photos",
            "relative/photos",
            "/photos\nrm -rf /",
            "/photos\x00evil",
            "/photos\x1b",
            "/photos\udcff",
        ],
    )
    def test_run_exiftool_rejects_unsafe_root(self, tmp_path, photo_root):
        """相对路径、- 开头、控制字符/代理项在启动 exiftool 前拒绝"""
        backend = LocalBackend(tmp_path / "nas")
        with patch.object(local_module.subprocess, "run") as run:
            with pytest.raises(ValueError):
                backend.run_exiftool(photo_root)
        run.assert_not_called()

    def test_local_backend_has_no_shell_execution_method(self):
        """本地后端不再暴露 shell=True 的 run_shell 边界"""
        assert not hasattr(LocalBackend, "run_shell")

    def test_hash_files_ignores_directories(self, tmp_path):
        backend = LocalBackend(tmp_path / "nas")
        backend.ensure_dir("/photos/subdir")
        (backend.root / "photos" / "a.JPG").write_bytes(b"a")

        hashes = backend.hash_files("/photos")

        assert set(hashes) == {"a.JPG"}

    def test_recursive_paths_exclude_temp_dir(self, tmp_path):
        """递归返回相对路径，同时跳过内部 .temp 目录"""
        backend = LocalBackend(tmp_path / "nas")
        photo_root = backend.root / "photos"
        (photo_root / "2026-12").mkdir(parents=True)
        (photo_root / "2026-12" / "a.JPG").write_bytes(b"a")
        (photo_root / ".temp").mkdir()
        (photo_root / ".temp" / "a.JPG").write_bytes(b"temp")

        files = backend.list_files("/photos")
        hashes = backend.hash_files("/photos")

        assert [item.path for item in files] == ["2026-12/a.JPG"]
        assert set(hashes) == {"2026-12/a.JPG"}


class TestLocalBackendTransport:
    """本地后端上传传输原语"""

    def test_upload_and_place_new(self, tmp_path):
        """复制到临时文件后用硬链接放到最终路径"""
        backend = LocalBackend(tmp_path / "nas")
        source = tmp_path / "src.JPG"
        source.write_bytes(b"payload")

        ok, error = backend.upload(source, "/photos/.temp/a.JPG", 10)
        assert (ok, error) == (True, None)
        status, place_error = backend.place_no_overwrite(
            "/photos/.temp/a.JPG", "/photos/a.JPG"
        )
        assert (status, place_error) == ("new", None)
        assert (backend.root / "photos" / "a.JPG").read_bytes() == b"payload"

    def test_upload_missing_source_and_many(self, tmp_path):
        """源文件缺失返回错误；批量遇到失败即停止"""
        backend = LocalBackend(tmp_path / "nas")
        missing = tmp_path / "missing.JPG"
        source = tmp_path / "ok.JPG"
        source.write_bytes(b"ok")

        ok, error = backend.upload(missing, "/photos/.temp/a.JPG", 10)
        assert ok is False
        assert error

        ok, error = backend.upload_many(
            [(source, "/photos/.temp/ok.JPG"), (missing, "/photos/.temp/x.JPG")],
            10,
        )
        assert ok is False
        assert error

    def test_place_existing_and_error(self, tmp_path, monkeypatch):
        """目标存在返回 exists；硬链接失败返回 error"""
        backend = LocalBackend(tmp_path / "nas")
        temp = backend.root / "photos" / ".temp" / "a.JPG"
        temp.parent.mkdir(parents=True)
        temp.write_bytes(b"new")
        final = backend.root / "photos" / "a.JPG"
        final.write_bytes(b"old")

        assert backend.place_no_overwrite("/photos/.temp/a.JPG", "/photos/a.JPG") == (
            "exists",
            None,
        )

        monkeypatch.setattr(
            "os.link",
            lambda *args, **kwargs: (_ for _ in ()).throw(OSError("no link")),
        )
        status, error = backend.place_no_overwrite(
            "/photos/.temp/a.JPG", "/photos/b.JPG"
        )
        assert status == "error"
        assert error is not None

    def test_size_sha256_and_exists(self, tmp_path):
        """本地大小、哈希与存在性查询"""
        backend = LocalBackend(tmp_path / "nas")
        path = backend.root / "photos" / "a.JPG"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"hello")

        assert backend.exists("/photos/a.JPG") is True
        assert backend.remote_size("/photos/a.JPG") == 5
        assert backend.sha256("/photos/a.JPG") == hashlib.sha256(b"hello").hexdigest()
        assert backend.remote_size("/photos/missing") is None
        assert backend.sha256("/photos/missing") is None

    def test_sync_paths(self, tmp_path):
        """fsync 成功与缺失路径都只记录日志"""
        backend = LocalBackend(tmp_path / "nas")
        path = backend.root / "photos" / "a.JPG"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"a")

        backend.sync_paths(["/photos/a.JPG", "/photos/missing.JPG"])

    def test_remove_temp_files(self, tmp_path):
        """删除合法临时文件，忽略越界名称"""
        backend = LocalBackend(tmp_path / "nas")
        temp_dir = backend.root / "photos" / ".temp"
        temp_dir.mkdir(parents=True)
        (temp_dir / "a.JPG").write_bytes(b"a")
        (temp_dir / "b.JPG").write_bytes(b"b")

        assert (
            backend.remove_temp_files(
                ["a.JPG", "../x", "", "."], temp_dir="/photos/.temp"
            )
            == 1
        )
        assert (temp_dir / "b.JPG").exists()
        assert backend.remove_temp_files(["missing.JPG"], temp_dir="/photos/.temp") == 0

    def test_cleanup_stale_temp(self, tmp_path):
        """按 mtime 清理旧临时文件；关闭阈值与缺失目录返回 0"""
        backend = LocalBackend(tmp_path / "nas")
        temp_dir = backend.root / "photos" / ".temp"
        temp_dir.mkdir(parents=True)
        old = temp_dir / "old.JPG"
        new = temp_dir / "new.JPG"
        old.write_bytes(b"old")
        new.write_bytes(b"new")
        old_time = 1_600_000_000
        os.utime(old, (old_time, old_time))

        assert backend.cleanup_stale_temp("/photos/.temp", 0) == 0
        assert backend.cleanup_stale_temp("/photos/missing", 1) == 0
        assert backend.cleanup_stale_temp("/photos/.temp", 1) == 1
        assert not old.exists()
        assert new.exists()

    def test_probe_writable_and_connection(self, tmp_path, monkeypatch):
        """可写性检查覆盖祖先目录、不可写与未知状态"""
        backend = LocalBackend(tmp_path / "nas")
        assert backend.test_connection() is True
        assert backend.probe_writable("/photos/2026-12") == "writable"

        monkeypatch.setattr("os.access", lambda *args: False)
        assert backend.probe_writable("/photos") == "unwritable"

        monkeypatch.setattr(
            "os.access", lambda *args: (_ for _ in ()).throw(OSError("x"))
        )
        assert backend.probe_writable("/photos") == "unknown"

    def test_rootless_identity_paths(self, tmp_path):
        """root=None 时按绝对路径访问"""
        backend = LocalBackend(None)
        source = tmp_path / "src.JPG"
        source.write_bytes(b"data")
        target = tmp_path / "out" / "a.JPG"

        assert backend.test_connection() is True
        ok, error = backend.upload_many([(source, str(target))], 10)
        assert (ok, error) == (True, None)
        assert target.read_bytes() == b"data"

    def test_missing_root_connection(self, tmp_path):
        """root 不存在时连接检查失败"""
        backend = LocalBackend(tmp_path / "missing")
        backend.root = tmp_path / "gone"
        assert backend.test_connection() is False


class TestLocalBackendErrorBranches:
    """本地后端的错误与平台分支"""

    def test_probe_unknown_when_no_ancestor_exists(self, tmp_path, monkeypatch):
        """所有祖先都不存在时返回 unknown"""
        backend = LocalBackend(None)
        monkeypatch.setattr(Path, "exists", lambda self: False)
        assert backend.probe_writable("/missing/a") == "unknown"

    def test_upload_cleanup_failure_is_ignored(self, tmp_path, monkeypatch):
        """上传失败后清理临时文件也失败时不抛出"""
        backend = LocalBackend(tmp_path / "nas")
        missing = tmp_path / "missing.JPG"
        real_unlink = Path.unlink

        def fail_unlink(self, *args, **kwargs):
            raise OSError("unlink failed")

        monkeypatch.setattr(Path, "unlink", fail_unlink)
        ok, error = backend.upload(missing, "/photos/.temp/a.JPG", 10)
        assert ok is False
        assert error
        monkeypatch.setattr(Path, "unlink", real_unlink)

    def test_place_unlink_failure_is_logged(self, tmp_path, monkeypatch):
        """硬链接成功后删除临时文件失败只记录日志"""
        backend = LocalBackend(tmp_path / "nas")
        temp = backend.root / "photos" / ".temp" / "a.JPG"
        temp.parent.mkdir(parents=True)
        temp.write_bytes(b"payload")
        final = backend.root / "photos" / "a.JPG"

        def fail_unlink(self, *args, **kwargs):
            raise OSError("unlink failed")

        monkeypatch.setattr(Path, "unlink", fail_unlink)
        status, error = backend.place_no_overwrite(
            "/photos/.temp/a.JPG", "/photos/a.JPG"
        )
        assert (status, error) == ("new", None)
        assert final.exists()

    def test_sync_paths_windows_and_directory_fsync_failure(
        self, tmp_path, monkeypatch
    ):
        """Windows 跳过目录 fsync；目录 fsync 失败只记录日志"""
        backend = LocalBackend(tmp_path / "nas")
        path = backend.root / "photos" / "a.JPG"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"a")

        monkeypatch.setattr("os.name", "nt")
        backend.sync_paths(["/photos/a.JPG"])

        monkeypatch.setattr("os.name", "posix")
        monkeypatch.setattr(
            "os.open", lambda *args: (_ for _ in ()).throw(OSError("x"))
        )
        backend.sync_paths(["/photos/a.JPG"])

    def test_remove_temp_failures(self, tmp_path, monkeypatch):
        """删除临时文件失败被安全忽略"""
        backend = LocalBackend(tmp_path / "nas")
        temp_dir = backend.root / "photos" / ".temp"
        temp_dir.mkdir(parents=True)
        (temp_dir / "a.JPG").write_bytes(b"a")

        real_unlink = local_module.os.unlink

        def fail_unlink(*args, **kwargs):
            raise OSError("x")

        monkeypatch.setattr(local_module.os, "unlink", fail_unlink)
        assert backend.remove_temp_files(["a.JPG"], temp_dir="/photos/.temp") == 0
        monkeypatch.setattr(local_module.os, "unlink", real_unlink)

    def test_cleanup_stale_temp_stat_failure(self, tmp_path, monkeypatch):
        """扫描临时文件时 lstat 或 os.stat(dir_fd) 失败不中断清理"""
        backend = LocalBackend(tmp_path / "nas")
        temp_dir = backend.root / "photos" / ".temp"
        temp_dir.mkdir(parents=True)
        stale = temp_dir / "a.JPG"
        stale.write_bytes(b"a")
        real_lstat = Path.lstat
        real_stat = local_module.os.stat

        def fail_lstat(self: Path):
            if self == stale:
                raise OSError("lstat failed")
            return real_lstat(self)

        def fail_stat(path, *args, **kwargs):
            if path == stale.name and kwargs.get("dir_fd") is not None:
                raise OSError("dirfd stat failed")
            return real_stat(path, *args, **kwargs)

        monkeypatch.setattr(Path, "lstat", fail_lstat)
        monkeypatch.setattr(local_module.os, "stat", fail_stat)
        assert backend.cleanup_stale_temp("/photos/.temp", 1) == 0
        assert stale.exists()


def test_hash_files_applies_audit_filters(tmp_path):
    """本地后端在哈希前应用扩展名/时间/大小过滤"""
    import os

    backend = LocalBackend(tmp_path / "nas")
    photos = backend.root / "photos"
    photos.mkdir(parents=True)
    (photos / "a.JPG").write_bytes(b"a")
    (photos / "b.MP4").write_bytes(b"b")
    old = photos / "old.JPG"
    old.write_bytes(b"old")
    os.utime(old, (1, 1))

    hashes = backend.hash_files(
        "/photos",
        extensions={".jpg"},
        since=100,
        max_size=10,
    )
    assert set(hashes) == {"a.JPG"}


def test_hash_files_skips_large_files(tmp_path):
    """max_size 过滤掉超过阈值的文件"""
    backend = LocalBackend(tmp_path / "nas")
    photos = backend.root / "photos"
    photos.mkdir(parents=True)
    (photos / "small.JPG").write_bytes(b"a")
    (photos / "large.JPG").write_bytes(b"a" * 100)

    hashes = backend.hash_files("/photos", max_size=10)
    assert set(hashes) == {"small.JPG"}


def test_local_backend_preserves_crlf_text(tmp_path):
    """LocalBackend 读写文本保留原始换行，不做 CRLF 转换"""
    backend = LocalBackend(tmp_path)
    content = '{"a":1}\r\n{"b":2}\r\n'
    backend.write_text_atomic("/ledger/host/seg.jsonl", content)
    assert (tmp_path / "ledger" / "host" / "seg.jsonl").read_bytes() == (
        content.encode("utf-8")
    )
    assert backend.read_text("/ledger/host/seg.jsonl") == content
