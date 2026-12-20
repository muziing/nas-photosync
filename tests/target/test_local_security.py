"""
LocalBackend 本地敏感文件与符号链接安全测试

覆盖原子写 0600、符号链接文件/目录跳过、根目录包含性、上传/下载/哈希/
临时清理的符号链接防护与错误分支。
"""

from __future__ import annotations

import hashlib
import os
import stat
from contextlib import contextmanager
from pathlib import Path

import pytest

import nas_photosync.target.local as local_module
from nas_photosync.target import LocalBackend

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

    backend.temp_dir = "/photos/.temp"
    with caplog.at_level("WARNING"):
        assert backend.remove_temp_files(["link.JPG", "dir.JPG"]) == 0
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
    backend.temp_dir = "/photos/.temp"

    assert backend.cleanup_stale_temp("/photos/.temp", 1) == 0
    assert old.exists()
    assert backend.remove_temp_files(["old.JPG"]) == 0
    assert old.exists()
    assert backend.remove_temp_chunk(["/photos/.temp/old.JPG"]) == 0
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
    backend.temp_dir = "/photos/.temp"
    monkeypatch.setattr(local_module.os, "name", "nt")
    assert backend.cleanup_stale_temp("/photos/.temp", 1) == 1
    assert not old.exists()
    assert link.is_symlink()
    assert target.read_bytes() == b"keep"

    normal = temp_dir / "normal.JPG"
    normal.write_bytes(b"data")
    assert backend.remove_temp_files(["normal.JPG", "link.JPG"]) == 1
    assert not normal.exists()
    assert link.is_symlink()

    chunk = temp_dir / "chunk.JPG"
    chunk.write_bytes(b"data")
    assert backend.remove_temp_chunk([f"/photos/.temp/{chunk.name}"]) == 1
    assert not chunk.exists()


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
    backend.temp_dir = "/photos/.temp"
    # 临时目录不存在
    assert backend.remove_temp_files(["a.JPG"]) == 0
    # 临时目录是普通文件
    backend.ensure_dir("/photos")
    temp_file = backend.root / "photos" / ".temp"
    temp_file.write_bytes(b"not a dir")
    assert backend.remove_temp_files(["a.JPG"]) == 0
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
def test_remove_temp_chunk_invalid_and_missing_parent(tmp_path: Path, caplog) -> None:
    """临时块清理跳过重定向路径和缺失父目录"""
    backend = LocalBackend(tmp_path / "nas")
    backend.ensure_dir("/photos/.temp")
    real = tmp_path / "real"
    real.mkdir()
    (real / "old.JPG").write_bytes(b"old")
    (backend.root / "photos" / "link").symlink_to(real, target_is_directory=True)
    with caplog.at_level("DEBUG"):
        assert (
            backend.remove_temp_chunk(
                ["/photos/link/old.JPG", "/photos/missing/old.JPG"]
            )
            == 0
        )
    assert "Refusing to remove redirected temp path" in caplog.text
    assert "Cannot open temp parent" in caplog.text
    assert (real / "old.JPG").exists()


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
    backend.temp_dir = "/photos/.temp"
    monkeypatch.setattr(local_module.os, "name", "nt")
    assert backend.remove_temp_files(["", "..", "missing.JPG"]) == 0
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
    backend.temp_dir = "link/.temp"
    assert backend.remove_temp_files(["old.JPG"]) == 0
    assert backend.remove_temp_chunk(["link/.temp/old.JPG"]) == 0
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
