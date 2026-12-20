"""
本地私有文件系统安全原语

集中提供状态、缓存、日志、账本与配置等本地敏感文件使用的底层原语：

- 目录强制为仅当前用户可访问（``0o700``），已有目录权限过宽时收紧并告警；
- 新敏感文件使用 ``0o600``、``O_NOFOLLOW`` 与随机临时文件（``mkstemp``），
  避免跟随预置符号链接或在共享可写目录中发生 TOCTOU；
- 原子写入采用“同目录临时文件 → fsync → os.replace”；
- 清理临时文件前确认目标是普通文件，避免误删目录或解引用符号链接；
- 目录遍历使用不跟随符号链接的方式，只返回真实普通文件。

本模块只使用标准库，不导入任何其他内部包，供 storage / target / ledger /
sync / app / cli 等层共同复用；Windows 下按平台跳过仅 POSIX 有意义的权限
位与目录 fsync 操作。
"""

from __future__ import annotations

import logging
import os
import stat
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

logger = logging.getLogger(__name__)

# 运行平台标识；测试可替换为 True/False 覆盖平台分支
IS_WINDOWS = sys.platform == "win32"

_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)

# 固定使用导入时平台的 Path 实现，避免运行期测试替换 os.name 时 pathlib
# 工厂构造出与当前平台不匹配的路径对象。
_PATH_TYPE = type(Path("__nas_photosync__"))


class InsecurePrivatePathError(OSError):
    """私有路径的权限、属主或文件类型不符合安全要求"""


def ensure_private_dir(
    path: Path,
    *,
    mode: int = 0o700,
    purpose: str = "private",
) -> Path:
    """
    确保目录存在且为仅当前用户可访问的私有目录

    新建目录后显式检查并修正权限，避免受进程 umask 影响；已有目录若为符号
    链接、非目录、属主不是当前用户，或组/其他用户可访问，则拒绝或收紧到目标
    权限并记录告警。

    Args:
        path: 目标目录路径
        mode: 目标权限位，默认 ``0o700``
        purpose: 目录用途（用于日志）

    Returns:
        原样返回目标路径

    Raises:
        OSError: 路径不是真实目录、属主不可信或无法创建/收紧权限
    """
    path = _PATH_TYPE(path)
    if path == _PATH_TYPE("."):
        # 相对当前工作目录不主动收紧权限，避免把用户工作目录改成 0700
        return path
    try:
        path.mkdir(parents=True, exist_ok=True, mode=mode)
    except FileExistsError:
        # 路径已存在但不是目录时，由下面的 lstat 给出统一错误
        pass
    except OSError as exc:
        raise OSError(f"cannot create {purpose} directory {path}: {exc}") from exc
    try:
        info = path.lstat()
    except OSError as exc:
        raise OSError(f"cannot inspect {purpose} directory {path}: {exc}") from exc

    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise OSError(f"{purpose} path is not a real directory: {path}")

    if IS_WINDOWS:
        return path

    euid = os.geteuid()
    if info.st_uid != euid:
        raise OSError(
            f"{purpose} directory {path} is owned by uid {info.st_uid}, expected {euid}"
        )

    current = stat.S_IMODE(info.st_mode)
    if current == mode:
        return path

    flags = os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise OSError(f"cannot open {purpose} directory {path}: {exc}") from exc
    try:
        logger.warning(
            "Tightening permissions of %s directory %s from %04o to %04o",
            purpose,
            path,
            current,
            mode,
        )
        os.fchmod(fd, mode)
    except OSError as exc:
        raise OSError(
            f"cannot restrict permissions of {purpose} directory {path}: {exc}"
        ) from exc
    finally:
        os.close(fd)
    return path


def _reject_symlink_parents(
    path: Path,
    trusted_root: Path | None = None,
) -> None:
    """
    拒绝目标路径的任一已存在父级组件是符号链接

    ``O_NOFOLLOW`` 只约束路径最后一段；父目录中的符号链接仍会把打开操作
    重定向到其他位置。这里保留原始路径组件（不使用 ``abspath`` 词法折叠
    ``..``，避免 ``link/../x`` 绕过检查），从文件系统根/当前目录锚点逐段
    ``lstat`` 已存在的父目录，发现符号链接立即失败。

    当提供 ``trusted_root`` 时，只跳过该根目录自身及其祖先（允许根目录是
    挂载目录或符号链接锚点），仍逐段拒绝根以下任何符号链接组件，并校验
    词法与解析后的路径都位于该根内。

    Args:
        path: 目标文件路径
        trusted_root: 可信根前缀；``None`` 表示检查整条父级路径

    Raises:
        OSError: 某个已存在父级组件是符号链接，或路径越出可信根
    """
    path_obj = path if hasattr(path, "parents") else _PATH_TYPE(path)
    if not path_obj.is_absolute():
        path_obj = _PATH_TYPE(os.getcwd()) / path_obj
    if trusted_root is not None:
        root_obj = (
            trusted_root
            if hasattr(trusted_root, "parents")
            else _PATH_TYPE(trusted_root)
        )
        if not root_obj.is_absolute():
            root_obj = _PATH_TYPE(os.getcwd()) / root_obj
        root_parts = root_obj.parts
        path_parts = path_obj.parts
        if (
            len(path_parts) < len(root_parts)
            or path_parts[: len(root_parts)] != root_parts
        ):
            raise OSError(f"path is outside trusted root: {path}")
        if not path_obj.resolve().is_relative_to(root_obj.resolve()):
            raise OSError(f"path escapes trusted root: {path}")
        current = root_obj
        for part in path_parts[len(root_parts) : -1]:
            current = current / part
            try:
                info = os.lstat(current)
            except FileNotFoundError:
                break
            if stat.S_ISLNK(info.st_mode):
                raise OSError(f"parent path contains a symlink: {current} (for {path})")
        return
    for parent in reversed(path_obj.parents):
        try:
            info = os.lstat(parent)
        except FileNotFoundError:
            break
        if stat.S_ISLNK(info.st_mode):
            raise OSError(f"parent path contains a symlink: {parent} (for {path})")


def open_regular_file(
    path: Path,
    flags: int,
    *,
    create_mode: int = 0o600,
    enforce_mode: int | None = 0o600,
    purpose: str = "file",
    check_owner: bool | None = None,
    trusted_root: Path | None = None,
) -> int:
    """
    以 ``O_NOFOLLOW``/``O_NONBLOCK`` 打开文件并校验为普通文件

    打开后立即 ``fstat`` 校验常规文件，避免 FIFO 等特殊文件阻塞；同时拒绝
    任一已存在父级组件为符号链接（保留原始 ``..`` 组件，不做词法折叠）。
    POSIX 使用 ``O_NOFOLLOW`` 校验最后一段；平台不提供 ``O_NOFOLLOW`` 时
    先 ``lstat`` 拒绝符号链接，并在打开后用 ``fstat`` 复核 inode/device 身份，
    防止检查后被替换。默认在 ``enforce_mode`` 非 ``None`` 时校验文件属主为
    当前用户；只读卡/挂载目标可显式传入 ``check_owner=False`` 或
    ``enforce_mode=None``。

    Args:
        path: 文件路径
        flags: 调用方指定的打开标志（如 ``O_RDONLY`` / ``O_CREAT``）
        create_mode: ``O_CREAT`` 时使用的初始权限
        enforce_mode: 非 ``None`` 且为 POSIX 时对已打开 fd 执行 ``fchmod``，
            避免受 umask 或已有文件权限影响
        purpose: 文件用途（用于错误信息）
        check_owner: 是否校验属主；``None`` 时在 ``enforce_mode`` 非
            ``None`` 时校验
        trusted_root: 可信根前缀；提供给把挂载目录/符号链接根作为信任锚的
            调用方，仅跳过根自身及其祖先的符号链接检查

    Returns:
        已打开且通过校验的文件描述符；调用方负责关闭

    Raises:
        OSError: 打开失败、父路径含符号链接、目标是符号链接/非普通文件、
            属主不可信或权限收紧失败
    """
    _reject_symlink_parents(path, trusted_root)
    pre_info: os.stat_result | None = None
    if not _O_NOFOLLOW:
        try:
            pre_info = os.lstat(path)
        except FileNotFoundError:
            pre_info = None
        if pre_info is not None and stat.S_ISLNK(pre_info.st_mode):
            raise OSError(f"{purpose} is a symlink: {path}")
    full_flags = flags | _O_NOFOLLOW | _O_CLOEXEC | _O_BINARY | _O_NONBLOCK
    fd = os.open(path, full_flags, create_mode)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(f"{purpose} is not a regular file: {path}")
        if pre_info is not None and (
            pre_info.st_ino,
            pre_info.st_dev,
        ) != (info.st_ino, info.st_dev):
            raise OSError(f"{purpose} changed while opening: {path}")
        owner_required = (
            enforce_mode is not None if check_owner is None else check_owner
        )
        if owner_required and not IS_WINDOWS and info.st_uid != os.geteuid():
            raise OSError(
                f"{purpose} is owned by uid {info.st_uid}, expected "
                f"{os.geteuid()}: {path}"
            )
        if enforce_mode is not None and not IS_WINDOWS:
            os.fchmod(fd, enforce_mode)
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_regular_read(path: Path, *, purpose: str = "file") -> int:
    """
    以只读、不跟随符号链接方式打开普通文件

    Args:
        path: 文件路径
        purpose: 文件用途（用于错误信息）

    Returns:
        已打开的文件描述符

    Raises:
        OSError: 打开失败或目标不是普通文件
    """
    return open_regular_file(
        path,
        os.O_RDONLY,
        enforce_mode=None,
        purpose=purpose,
    )


def remove_regular_file(path: Path) -> bool:
    """
    尽力删除普通文件；拒绝符号链接、目录等非普通文件

    临时文件清理失败只记录日志，不抛出异常，避免掩盖主流程错误。

    Args:
        path: 待删除的临时文件路径

    Returns:
        ``True`` 表示文件不存在或已删除；``False`` 表示非普通文件或删除失败
    """
    try:
        info = path.lstat()
    except FileNotFoundError:
        return True
    except OSError as exc:
        logger.debug("Failed to lstat temp file %s: %s", path, exc)
        return False
    if not stat.S_ISREG(info.st_mode):
        logger.warning("Refusing to remove non-regular temporary file: %s", path)
        return False
    try:
        path.unlink()
    except FileNotFoundError:
        return True
    except OSError as exc:
        logger.debug("Failed to remove temp file %s: %s", path, exc)
        return False
    return True


def _fsync_directory_best_effort(path: Path) -> None:
    """
    尽力同步父目录项；平台不支持或失败只记录 debug 日志

    Args:
        path: 需要同步的目录
    """
    if IS_WINDOWS:
        return
    try:
        fd = os.open(path, os.O_RDONLY | _O_DIRECTORY | _O_CLOEXEC)
    except OSError as exc:
        logger.debug("Cannot open directory for fsync %s: %s", path, exc)
        return
    try:
        os.fsync(fd)
    except OSError as exc:
        logger.debug("Failed to fsync directory %s: %s", path, exc)
    finally:
        os.close(fd)


@contextmanager
def atomic_writer(
    path: Path,
    *,
    mode: int = 0o600,
) -> Iterator[BinaryIO]:
    """
    以随机临时文件、fsync 与原子替换方式写入文件

    在目标文件同目录使用 ``mkstemp`` 独占创建临时文件（默认权限 ``0o600``），
    写入完成后 fsync 临时文件并 ``os.replace`` 到目标路径；目标若为符号链接
    只会替换链接本身，不会写穿链接指向的文件。失败时清理临时文件并保留原
    目标文件。

    Args:
        path: 最终目标路径
        mode: 目标文件权限，默认 ``0o600``

    Yields:
        以二进制模式打开的临时文件句柄

    Raises:
        OSError: 创建临时文件、写入、fsync 或替换失败
    """
    path = _PATH_TYPE(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = -1
    temporary: Path | None = None
    try:
        fd, name = tempfile.mkstemp(
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
        )
        temporary = _PATH_TYPE(name)
        if not IS_WINDOWS:
            os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            yield handle
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
        _fsync_directory_best_effort(path.parent)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        if temporary is not None:
            remove_regular_file(temporary)
        raise


def atomic_write_bytes(path: Path, data: bytes, *, mode: int = 0o600) -> None:
    """
    原子写入字节内容

    Args:
        path: 最终目标路径
        data: 完整文件内容
        mode: 目标文件权限，默认 ``0o600``

    Raises:
        OSError: 写入或替换失败
    """
    with atomic_writer(path, mode=mode) as handle:
        handle.write(data)


def atomic_write_text(path: Path, content: str, *, mode: int = 0o600) -> None:
    """
    以 UTF-8 精确换行（不做平台换行转换）原子写入文本

    Args:
        path: 最终目标路径
        content: 文本内容
        mode: 目标文件权限，默认 ``0o600``

    Raises:
        OSError: 写入或替换失败
    """
    atomic_write_bytes(path, content.encode("utf-8"), mode=mode)


def iter_regular_files(root: Path, suffix: str = "") -> list[Path]:
    """
    不跟随符号链接递归列出真实普通文件

    使用 ``os.walk(followlinks=False)`` 并按 ``lstat`` 校验，跳过符号链接
    目录与文件以及 FIFO/设备等非普通文件；结果按 POSIX 路径排序，保证
    调用方处理顺序稳定。

    Args:
        root: 根目录；不存在或不是目录时返回空列表
        suffix: 只返回具有该后缀的文件；空字符串表示全部

    Returns:
        真实普通文件路径列表
    """
    root = _PATH_TYPE(root)
    if root.is_symlink() or not root.is_dir():
        return []
    found: list[Path] = []
    for current, dirs, files in os.walk(root, followlinks=False):
        current_path = _PATH_TYPE(current)
        kept_dirs: list[str] = []
        for name in sorted(dirs):
            child = current_path / name
            if child.is_symlink():
                logger.warning(
                    "Skipping symlink directory during local scan: %s", child
                )
                continue
            kept_dirs.append(name)
        dirs[:] = kept_dirs
        for name in sorted(files):
            if suffix and not name.endswith(suffix):
                continue
            path = current_path / name
            try:
                info = path.lstat()
            except OSError as exc:
                logger.debug("Cannot lstat %s: %s", path, exc)
                continue
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                logger.warning(
                    "Skipping symlink or non-regular file during local scan: %s",
                    path,
                )
                continue
            found.append(path)
    found.sort(key=lambda item: item.as_posix())
    return found
