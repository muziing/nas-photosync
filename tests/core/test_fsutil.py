"""
本地私有文件系统安全原语测试

覆盖 0o700/0o600 权限收紧、umask 独立性、O_NOFOLLOW、随机临时文件原子
写入、符号链接拒绝、普通文件清理以及不跟随符号链接的目录遍历。
"""

from __future__ import annotations

import os
import stat
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

import nas_photosync.core.fsutil as fsutil
from nas_photosync.core.photo import PhotoFile, photo_stat_mismatch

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
def test_ensure_private_dir_creates_0700_under_strict_umask(tmp_path: Path) -> None:
    """严格与宽松 umask 下新建私有目录始终为 0o700"""
    for mask in (0o022, 0o002):
        target = tmp_path / f"dir-{mask:o}"
        with _umask(mask):
            assert fsutil.ensure_private_dir(target, purpose="test") == target
        assert stat.S_IMODE(target.lstat().st_mode) == 0o700


def test_ensure_private_dir_dot_is_noop(tmp_path: Path, monkeypatch) -> None:
    """当前目录 '.' 不主动收紧，避免误改工作目录权限"""
    monkeypatch.chdir(tmp_path)
    assert fsutil.ensure_private_dir(Path(".")) == Path(".")


@posix_only
def test_ensure_private_dir_tightens_existing_directory(tmp_path: Path, caplog) -> None:
    """已有宽松目录会被收紧并记录告警"""
    target = tmp_path / "loose"
    target.mkdir(mode=0o755)
    os.chmod(target, 0o755)

    with caplog.at_level("WARNING"):
        fsutil.ensure_private_dir(target, purpose="cache")

    assert stat.S_IMODE(target.lstat().st_mode) == 0o700
    assert "Tightening permissions of cache directory" in caplog.text


@posix_only
def test_ensure_private_dir_rejects_file_and_symlink(tmp_path: Path) -> None:
    """已存在的文件或符号链接不能作为真实私有目录"""
    file_path = tmp_path / "not-dir"
    file_path.write_text("x", encoding="utf-8")
    with pytest.raises(OSError, match="not a real directory"):
        fsutil.ensure_private_dir(file_path)

    link = tmp_path / "link-dir"
    link.symlink_to(tmp_path)
    with pytest.raises(OSError, match="not a real directory"):
        fsutil.ensure_private_dir(link)


def test_ensure_private_dir_wraps_create_error(tmp_path: Path) -> None:
    """父路径是文件时创建错误被转换为 OSError 并带目录用途"""
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(OSError, match=r"cannot (create|inspect) test directory"):
        fsutil.ensure_private_dir(blocker / "child", purpose="test")


def test_ensure_private_dir_wraps_lstat_error(tmp_path: Path, monkeypatch) -> None:
    """mkd 后 lstat 失败时给出明确错误"""
    target = tmp_path / "target"
    original = Path.lstat

    def fake_lstat(self: Path, *args, **kwargs):
        if self == target:
            raise OSError("stat denied")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    with pytest.raises(OSError, match="cannot inspect test directory"):
        fsutil.ensure_private_dir(target, purpose="test")


@posix_only
def test_ensure_private_dir_rejects_untrusted_owner(
    tmp_path: Path, monkeypatch
) -> None:
    """已有目录属主不是当前用户时拒绝使用"""
    target = tmp_path / "owned"
    target.mkdir()
    monkeypatch.setattr(fsutil.os, "geteuid", lambda: os.getuid() + 1)

    with pytest.raises(OSError, match="owned by uid"):
        fsutil.ensure_private_dir(target, purpose="state")


@posix_only
def test_ensure_private_dir_open_and_chmod_errors(tmp_path: Path, monkeypatch) -> None:
    """打不开目录或收紧权限失败时安全失败"""
    target = tmp_path / "loose"
    target.mkdir(mode=0o755)
    os.chmod(target, 0o755)

    real_open = fsutil.os.open

    def fail_dir_open(path, flags, *args, **kwargs):
        if Path(path) == target:
            raise OSError("open denied")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(fsutil.os, "open", fail_dir_open)
    with pytest.raises(OSError, match="cannot open test directory"):
        fsutil.ensure_private_dir(target, purpose="test")
    monkeypatch.setattr(fsutil.os, "open", real_open)

    def fail_fchmod(fd: int, mode: int) -> None:
        raise OSError("chmod denied")

    monkeypatch.setattr(fsutil.os, "fchmod", fail_fchmod)
    with pytest.raises(OSError, match="cannot restrict permissions"):
        fsutil.ensure_private_dir(target, purpose="test")


def test_ensure_private_dir_windows_skips_mode(tmp_path: Path, monkeypatch) -> None:
    """Windows 跳过 POSIX 权限位检查"""
    monkeypatch.setattr(fsutil, "IS_WINDOWS", True)
    target = tmp_path / "win-dir"
    assert fsutil.ensure_private_dir(target) == target


@posix_only
def test_open_regular_file_rejects_symlink_and_directory(
    tmp_path: Path,
) -> None:
    """O_NOFOLLOW 拒绝符号链接，非普通文件在 fstat 后关闭并报错"""
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    link = tmp_path / "link.txt"
    link.symlink_to(outside)

    with pytest.raises(OSError):
        fsutil.open_regular_file(link, os.O_RDONLY, purpose="test file")
    assert outside.read_text(encoding="utf-8") == "keep"

    with pytest.raises(OSError, match="not a regular file"):
        fsutil.open_regular_file(tmp_path, os.O_RDONLY, purpose="test file")


@posix_only
def test_open_regular_read_and_mode_enforcement(tmp_path: Path) -> None:
    """open_regular_read 读取普通文件；enforce_mode 在 umask 下仍为 0600"""
    target = tmp_path / "file.txt"
    with _umask(0o022):
        fd = fsutil.open_regular_file(
            target,
            os.O_RDWR | os.O_CREAT | os.O_EXCL,
            enforce_mode=0o600,
            purpose="test file",
        )
        try:
            os.write(fd, b"abc")
            assert stat.S_IMODE(os.fstat(fd).st_mode) == 0o600
        finally:
            os.close(fd)

    read_fd = fsutil.open_regular_read(target, purpose="test file")
    try:
        assert os.read(read_fd, 16) == b"abc"
    finally:
        os.close(read_fd)


@posix_only
def test_ensure_private_dir_umask_002(tmp_path: Path) -> None:
    """umask 002 下目录与文件权限依然严格"""
    with _umask(0o002):
        target = tmp_path / "shared-umask"
        fsutil.ensure_private_dir(target)
        assert stat.S_IMODE(target.stat().st_mode) == 0o700
        out = target / "secret.txt"
        fsutil.atomic_write_text(out, "secret\n")
        assert stat.S_IMODE(out.stat().st_mode) == 0o600


@posix_only
def test_remove_regular_file_branches(tmp_path: Path, monkeypatch) -> None:
    """删除普通文件、缺失、非普通文件与 OSError 分支"""
    assert fsutil.remove_regular_file(tmp_path / "missing") is True

    directory = tmp_path / "dir"
    directory.mkdir()
    assert fsutil.remove_regular_file(directory) is False

    link = tmp_path / "link"
    target = tmp_path / "target"
    target.write_text("keep", encoding="utf-8")
    link.symlink_to(target)
    assert fsutil.remove_regular_file(link) is False
    assert target.exists()

    file_path = tmp_path / "file"
    file_path.write_text("x", encoding="utf-8")
    real_lstat = Path.lstat

    def fail_lstat(self: Path):
        if self == file_path:
            raise OSError("lstat denied")
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fail_lstat)
    assert fsutil.remove_regular_file(file_path) is False
    monkeypatch.setattr(Path, "lstat", real_lstat)

    real_unlink = Path.unlink

    def missing_unlink(self: Path, *args, **kwargs):
        if self == file_path:
            raise FileNotFoundError(str(self))
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", missing_unlink)
    assert fsutil.remove_regular_file(file_path) is True
    monkeypatch.setattr(Path, "unlink", real_unlink)

    assert fsutil.remove_regular_file(file_path) is True
    assert not file_path.exists()


@posix_only
def test_atomic_write_text_and_symlink_target(tmp_path: Path) -> None:
    """原子写入 0600、保留精确 LF，并替换而不是写穿符号链接"""
    outside = tmp_path / "outside.txt"
    outside.write_text("keep\n", encoding="utf-8")
    link = tmp_path / "config.yaml"
    link.symlink_to(outside)

    fsutil.atomic_write_bytes(link, b"line1\nline2\n")
    assert outside.read_text(encoding="utf-8") == "keep\n"
    assert not link.is_symlink()
    assert link.read_bytes() == b"line1\nline2\n"
    assert stat.S_IMODE(link.stat().st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".config")] == []


@posix_only
def test_atomic_writer_cleans_temp_on_failure(tmp_path: Path, monkeypatch) -> None:
    """fchmod 或 replace 失败时关闭 fd、清理临时文件并保留原目标"""
    target = tmp_path / "target.txt"
    target.write_text("old", encoding="utf-8")

    def fail_fchmod(fd: int, mode: int) -> None:
        raise OSError("chmod failed")

    monkeypatch.setattr(fsutil.os, "fchmod", fail_fchmod)
    with pytest.raises(OSError, match="chmod failed"):
        fsutil.atomic_write_text(target, "new")
    assert target.read_text(encoding="utf-8") == "old"
    assert [p.name for p in tmp_path.iterdir() if p.name != "target.txt"] == []

    monkeypatch.undo()
    real_replace = fsutil.os.replace

    def fail_replace(src, dst):
        raise OSError("replace failed")

    monkeypatch.setattr(fsutil.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        fsutil.atomic_write_text(target, "new")
    assert target.read_text(encoding="utf-8") == "old"
    assert [p.name for p in tmp_path.iterdir() if p.name != "target.txt"] == []
    monkeypatch.setattr(fsutil.os, "replace", real_replace)


@posix_only
def test_atomic_writer_handles_directory_sync_failures(
    tmp_path: Path, monkeypatch
) -> None:
    """目录同步失败只记录日志；同步后的异常分支不误删已替换目标"""
    target = tmp_path / "target.txt"
    real_open = fsutil.os.open

    def fail_dir_open(path, flags, *args, **kwargs):
        if Path(path) == tmp_path:
            raise OSError("no dir fd")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(fsutil.os, "open", fail_dir_open)
    fsutil.atomic_write_text(target, "first")
    assert target.read_text(encoding="utf-8") == "first"

    monkeypatch.undo()
    real_fsync = fsutil.os.fsync

    def fail_fsync(fd: int) -> None:
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("dir fsync failed")
        real_fsync(fd)

    monkeypatch.setattr(fsutil.os, "fsync", fail_fsync)
    fsutil.atomic_write_text(target, "second")
    assert target.read_text(encoding="utf-8") == "second"

    def raise_after_replace(path: Path) -> None:
        raise RuntimeError("sync hook failed")

    monkeypatch.setattr(fsutil, "_fsync_directory_best_effort", raise_after_replace)
    with pytest.raises(RuntimeError, match="sync hook failed"):
        fsutil.atomic_write_text(target, "third")
    assert target.read_text(encoding="utf-8") == "third"
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []


def test_atomic_write_windows_branch(tmp_path: Path, monkeypatch) -> None:
    """Windows 跳过 fchmod 与目录 fsync"""
    monkeypatch.setattr(fsutil, "IS_WINDOWS", True)
    target = tmp_path / "win.txt"
    fsutil.atomic_write_text(target, "content")
    assert target.read_text(encoding="utf-8") == "content"


@posix_only
def test_iter_regular_files_skips_symlinks_and_non_regular(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """遍历跳过符号链接目录/文件与非普通文件并支持后缀过滤"""
    root = tmp_path / "root"
    root.mkdir()
    (root / "ok.jsonl").write_text("{}\n", encoding="utf-8")
    (root / "skip.txt").write_text("x", encoding="utf-8")
    outside_dir = tmp_path / "outside-dir"
    outside_dir.mkdir()
    (outside_dir / "secret.jsonl").write_text("{}\n", encoding="utf-8")
    (root / "link-dir").symlink_to(outside_dir)
    outside_file = tmp_path / "outside.jsonl"
    outside_file.write_text("{}\n", encoding="utf-8")
    (root / "link-file.jsonl").symlink_to(outside_file)
    dir_named_jsonl = root / "dir.jsonl"
    dir_named_jsonl.mkdir()
    if hasattr(os, "mkfifo"):
        os.mkfifo(root / "fifo.jsonl")

    with caplog.at_level("WARNING"):
        found = fsutil.iter_regular_files(root, ".jsonl")

    assert [path.name for path in found] == ["ok.jsonl"]
    assert "Skipping symlink directory" in caplog.text
    assert "Skipping symlink or non-regular file" in caplog.text

    assert fsutil.iter_regular_files(tmp_path / "missing") == []
    assert fsutil.iter_regular_files(root / "link-dir") == []

    real_lstat = Path.lstat

    def fail_lstat(self: Path):
        if self == root / "ok.jsonl":
            raise OSError("lstat failed")
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fail_lstat)
    with caplog.at_level("DEBUG"):
        assert fsutil.iter_regular_files(root, ".jsonl") == []
    assert "Cannot lstat" in caplog.text


def test_photo_stat_mismatch_reports_all_fields(tmp_path: Path) -> None:
    """PhotoFile 快照与 fstat 不一致原因覆盖 inode/device 等字段"""
    path = tmp_path / "a.JPG"
    path.write_bytes(b"data")
    info = path.lstat()
    photo = PhotoFile(
        path=path,
        filename="a.JPG",
        size=info.st_size,
        modification_time=info.st_mtime,
        modification_time_ns=info.st_mtime_ns,
        inode=info.st_ino,
        device=info.st_dev,
    )
    assert photo_stat_mismatch(photo, info) is None

    photo.inode = info.st_ino + 1
    assert "inode changed" in (photo_stat_mismatch(photo, info) or "")
    photo.inode = info.st_ino
    photo.device = info.st_dev + 1
    assert "device changed" in (photo_stat_mismatch(photo, info) or "")
    photo.device = info.st_dev
    photo.size = info.st_size + 1
    assert "size changed" in (photo_stat_mismatch(photo, info) or "")


@posix_only
def test_private_entries_under_world_writable_parent(tmp_path: Path) -> None:
    """在多用户共享（0777）父目录下新建的私有目录与文件仍为 0700/0600"""
    shared = tmp_path / "shared"
    shared.mkdir()
    os.chmod(shared, 0o777)
    with _umask(0o002):
        target = shared / "state"
        fsutil.ensure_private_dir(target, purpose="state")
        secret = target / "secret.jsonl"
        fsutil.atomic_write_text(secret, "{}\n")
    assert stat.S_IMODE(target.stat().st_mode) == 0o700
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    assert stat.S_IMODE(shared.stat().st_mode) == 0o777


@posix_only
def test_open_regular_file_rejects_fifo_without_blocking(tmp_path: Path) -> None:
    """FIFO 在 O_NONBLOCK 下立即失败而不是阻塞等待写入端"""
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    with pytest.raises(OSError, match="not a regular file"):
        fsutil.open_regular_file(fifo, os.O_RDONLY, purpose="fifo test")


@posix_only
def test_open_regular_file_rejects_symlink_parent(tmp_path: Path) -> None:
    """父路径含符号链接时拒绝打开，避免重定向到根目录外文件"""
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    target = real_dir / "secret.txt"
    target.write_text("keep", encoding="utf-8")
    link_dir = tmp_path / "linkdir"
    link_dir.symlink_to(real_dir)

    with pytest.raises(OSError, match="parent path contains a symlink"):
        fsutil.open_regular_file(
            link_dir / "secret.txt",
            os.O_RDONLY,
            purpose="test file",
        )
    assert target.read_text(encoding="utf-8") == "keep"


@posix_only
def test_open_regular_file_checks_owner_when_enforcing_mode(
    tmp_path: Path, monkeypatch
) -> None:
    """enforce_mode 非空时校验属主为当前用户"""
    target = tmp_path / "owned.txt"
    target.write_text("x", encoding="utf-8")
    monkeypatch.setattr(fsutil.os, "geteuid", lambda: target.lstat().st_uid + 1)
    with pytest.raises(OSError, match="owned by uid"):
        fsutil.open_regular_file(
            target,
            os.O_RDONLY,
            enforce_mode=0o600,
            purpose="test file",
        )
    fd = fsutil.open_regular_read(target, purpose="test file")
    os.close(fd)


@posix_only
def test_open_regular_file_windows_still_rejects_parent_symlink(
    tmp_path: Path, monkeypatch
) -> None:
    """Windows 标记下仍保留父级符号链接检查，普通文件可正常打开"""
    target = tmp_path / "file.txt"
    target.write_text("data", encoding="utf-8")
    link_dir = tmp_path / "linkdir"
    link_dir.symlink_to(tmp_path, target_is_directory=True)
    monkeypatch.setattr(fsutil, "IS_WINDOWS", True)
    with pytest.raises(OSError, match="parent path contains a symlink"):
        fsutil.open_regular_file(
            link_dir / "file.txt",
            os.O_RDONLY,
            enforce_mode=None,
            purpose="test file",
        )
    fd = fsutil.open_regular_file(
        target,
        os.O_RDONLY,
        enforce_mode=None,
        purpose="test file",
    )
    os.close(fd)


@posix_only
def test_open_regular_file_fallback_rejects_final_symlink(
    tmp_path: Path, monkeypatch
) -> None:
    """O_NOFOLLOW 不可用时先 lstat 拒绝最终符号链接"""
    real = tmp_path / "real.txt"
    real.write_text("keep", encoding="utf-8")
    link = tmp_path / "link.txt"
    link.symlink_to(real)
    monkeypatch.setattr(fsutil, "IS_WINDOWS", True)
    monkeypatch.setattr(fsutil, "_O_NOFOLLOW", 0)
    with pytest.raises(OSError, match="is a symlink"):
        fsutil.open_regular_file(
            link,
            os.O_RDONLY,
            enforce_mode=None,
            purpose="test file",
        )
    assert real.read_text(encoding="utf-8") == "keep"


@posix_only
def test_open_regular_file_fallback_detects_identity_change(
    tmp_path: Path, monkeypatch
) -> None:
    """无 O_NOFOLLOW 时打开后用 fstat 身份复核发现替换"""
    target = tmp_path / "file.txt"
    target.write_text("data", encoding="utf-8")
    real_info = target.lstat()
    real_lstat = fsutil.os.lstat

    def fake_lstat(path):
        if Path(path) == target:
            return SimpleNamespace(
                st_mode=os.stat_result(
                    (
                        real_info.st_mode,
                        real_info.st_ino,
                        real_info.st_dev,
                        real_info.st_nlink,
                        real_info.st_uid,
                        real_info.st_gid,
                        real_info.st_size,
                        real_info.st_atime,
                        real_info.st_mtime,
                        real_info.st_ctime,
                    )
                ).st_mode,
                st_ino=real_info.st_ino + 1,
                st_dev=real_info.st_dev,
            )
        return real_lstat(path)

    monkeypatch.setattr(fsutil, "_O_NOFOLLOW", 0)
    monkeypatch.setattr(fsutil.os, "lstat", fake_lstat)
    with pytest.raises(OSError, match="changed while opening"):
        fsutil.open_regular_file(
            target,
            os.O_RDONLY,
            enforce_mode=None,
            purpose="test file",
        )


@posix_only
def test_open_regular_file_rejects_dotdot_behind_symlink(
    tmp_path: Path,
) -> None:
    """原始组件中的 link/../x 不能通过父级符号链接检查"""
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "secret.txt").write_text("keep", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(OSError, match="parent path contains a symlink"):
        fsutil.open_regular_file(
            tmp_path / "link" / ".." / "secret.txt",
            os.O_RDONLY,
            enforce_mode=None,
            purpose="test file",
        )


@posix_only
def test_open_regular_file_trusted_root_policy(tmp_path: Path) -> None:
    """trusted_root 跳过根自身符号链接，但仍拒绝根以下符号链接与越界路径"""
    real_root = tmp_path / "real-root"
    photos = real_root / "photos"
    photos.mkdir(parents=True)
    target = photos / "a.txt"
    target.write_text("data", encoding="utf-8")
    root_link = tmp_path / "root-link"
    root_link.symlink_to(real_root, target_is_directory=True)

    fd = fsutil.open_regular_file(
        root_link / "photos" / "a.txt",
        os.O_RDONLY,
        enforce_mode=None,
        purpose="test file",
        trusted_root=root_link,
    )
    try:
        assert os.read(fd, 16) == b"data"
    finally:
        os.close(fd)

    link_inside = photos / "link"
    link_inside.symlink_to(photos, target_is_directory=True)
    with pytest.raises(OSError, match="parent path contains a symlink"):
        fsutil.open_regular_file(
            root_link / "photos" / "link" / "a.txt",
            os.O_RDONLY,
            enforce_mode=None,
            purpose="test file",
            trusted_root=root_link,
        )

    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    with pytest.raises(OSError, match="outside trusted root"):
        fsutil.open_regular_file(
            outside,
            os.O_RDONLY,
            enforce_mode=None,
            purpose="test file",
            trusted_root=root_link,
        )

    escaped = root_link / "photos" / ".." / ".." / "outside.txt"
    with pytest.raises(OSError, match="escapes trusted root"):
        fsutil.open_regular_file(
            escaped,
            os.O_RDONLY,
            enforce_mode=None,
            purpose="test file",
            trusted_root=root_link,
        )
