"""
本地操作锁

NAS PhotoSync 的同步、对账、审计和维护命令可能同时操作同一份本地缓存和
账本镜像。本模块把这些操作串行化：

- 插卡同步使用非阻塞模式，遇到其他任务时立即失败，避免 udev 服务堆积；
- 对账、审计、重建等维护任务使用阻塞模式，等待同步结束后再执行，
  避免扫描 NAS 目录或计算哈希时与上传争抢 I/O。

平台实现：

- POSIX：使用 :mod:`fcntl` 的 ``flock``；
- Windows：使用 :mod:`msvcrt` 的字节范围锁 ``locking``。

锁文件放在账本本地目录的父目录下，默认是
``~/.local/share/nas-photosync/nas-photosync.lock``。进程退出或崩溃时，内核会
自动释放锁，不会留下需要手工清理的“死锁”。
"""

from __future__ import annotations

import logging
import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

from nas_photosync.core.fsutil import IS_WINDOWS, ensure_private_dir, open_regular_file

logger = logging.getLogger(__name__)

# 锁文件权限：仅当前用户可读写（Windows 下 chmod 语义有限）
LOCK_FILE_MODE = 0o600

# Windows 阻塞模式的轮询重试间隔（秒），便于及时响应 Ctrl+C
WINDOWS_LOCK_RETRY_INTERVAL = 0.1


class LockBusyError(RuntimeError):
    """另一个 NAS PhotoSync 操作正在持有本地锁"""


class LockPathError(OSError):
    """锁文件路径不可用：符号链接、非普通文件、属主不符或无法打开"""


if sys.platform == "win32":
    import msvcrt

    def _acquire_platform_lock(
        handle: IO[str],
        *,
        blocking: bool,
        path: Path,
    ) -> None:
        """
        Windows 下获取字节范围锁

        ``msvcrt.locking`` 默认的阻塞模式会自行重试固定次数并忽略
        ``Ctrl+C``，因此这里统一使用非阻塞标志 ``LK_NBLCK``，阻塞语义
        由 Python 层的重试循环实现。

        Args:
            handle: 已打开的锁文件句柄
            blocking: 为 ``True`` 时循环等待，为 ``False`` 时立即报错
            path: 锁文件路径，仅用于错误信息

        Raises:
            LockBusyError: 非阻塞模式下锁已被其他进程占用
        """
        # 确保锁文件中至少存在一个字节可供加锁。
        # 不能通过 read() 判断文件是否为空：Windows 下如果另一个句柄已锁定
        # 该字节范围，读取会直接抛出 PermissionError，掩盖真正的锁冲突。
        handle.seek(0)
        if os.fstat(handle.fileno()).st_size == 0:
            try:
                handle.write("\0")
                handle.flush()
            except OSError:
                # 初始化失败时仍继续尝试加锁，由后面的 msvcrt.locking
                # 决定是锁冲突还是其他错误。
                logger.debug("Cannot initialise lock file: %s", path, exc_info=True)

        handle.seek(0)
        if blocking:
            # 循环重试；time.sleep 可在主线程中被 Ctrl+C 打断
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    return
                except OSError:
                    time.sleep(WINDOWS_LOCK_RETRY_INTERVAL)

        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise LockBusyError(
                f"Another NAS PhotoSync operation is running (lock file: {path})"
            ) from exc

    def _release_platform_lock(handle: IO[str]) -> None:
        """
        Windows 下释放字节范围锁

        释放失败只记录 debug 日志：进程退出时操作系统也会回收锁，
        不应因此影响主流程。

        Args:
            handle: 已打开的锁文件句柄
        """
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            logger.debug("Failed to release the lock", exc_info=True)

else:
    import fcntl

    def _acquire_platform_lock(
        handle: IO[str],
        *,
        blocking: bool,
        path: Path,
    ) -> None:
        """
        POSIX 下获取 ``flock`` 排他锁

        Args:
            handle: 已打开的锁文件句柄
            blocking: 为 ``True`` 时等待其他操作结束；为 ``False`` 时
                遇到占用立即报错
            path: 锁文件路径，仅用于错误信息

        Raises:
            LockBusyError: 非阻塞模式下锁已被其他进程占用
        """
        flags = fcntl.LOCK_EX
        if not blocking:
            flags |= fcntl.LOCK_NB
        try:
            fcntl.flock(handle.fileno(), flags)
        except BlockingIOError as exc:
            raise LockBusyError(
                f"Another NAS PhotoSync operation is running (lock file: {path})"
            ) from exc

    def _release_platform_lock(handle: IO[str]) -> None:
        """
        POSIX 下释放 ``flock`` 排他锁

        Args:
            handle: 已打开的锁文件句柄
        """
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _write_holder_pid(handle: IO[str], path: Path) -> None:
    """
    将当前进程 PID 写入锁文件，便于排查问题

    锁文件内容仅作辅助信息，写入失败不得影响加锁本身。

    Args:
        handle: 已加锁的文件句柄
        path: 锁文件路径，仅用于日志
    """
    try:
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n")
        handle.flush()
    except OSError:
        logger.debug("Cannot write lock file: %s", path, exc_info=True)


@contextmanager
def operation_lock(
    path: Path,
    *,
    blocking: bool = True,
) -> Iterator[None]:
    """
    获取本地操作锁

    Args:
        path: 锁文件路径
        blocking: 为 ``True`` 时等待其他操作结束；为 ``False`` 时
            如果锁已被占用，立即抛出 :class:`LockBusyError`

    Yields:
        ``None``

    Raises:
        LockBusyError: 非阻塞模式下锁已被其他进程占用
        LockPathError: 锁父目录或锁文件路径非法、为符号链接、属主不符或无法打开
    """
    # 使用 O_NOFOLLOW/O_CLOEXEC 打开，随后只对已打开的 fd 做 fstat/fchmod，
    # 避免路径二次解析导致符号链接或 TOCTOU 写穿。路径层/权限层错误统一
    # 转换为 LockPathError（OSError 子类），让调用方区分锁冲突与锁不可用。
    fd = -1
    try:
        try:
            # 锁父目录必须是当前用户私有的 0700 目录；已有宽松目录会被收紧并告警。
            ensure_private_dir(path.parent, mode=0o700, purpose="lock")
            fd = open_regular_file(
                path,
                os.O_RDWR | os.O_CREAT,
                create_mode=LOCK_FILE_MODE,
                enforce_mode=None,
                purpose="lock file",
            )
            info = os.fstat(fd)
            if not IS_WINDOWS and info.st_uid != os.geteuid():
                raise OSError(
                    f"Lock file is owned by uid {info.st_uid}, expected "
                    f"{os.geteuid()}: {path}"
                )
            if not IS_WINDOWS:
                try:
                    os.fchmod(fd, LOCK_FILE_MODE)
                except OSError:
                    # 权限调整失败不应影响加锁本身（如文件系统不支持 chmod）
                    logger.debug(
                        "Cannot adjust lock file permissions: %s", path, exc_info=True
                    )
            handle = os.fdopen(fd, "r+", encoding="utf-8")
            fd = -1
        finally:
            if fd >= 0:
                os.close(fd)
    except OSError as exc:
        raise LockPathError(f"Cannot use lock file {path}: {exc}") from exc
    try:
        _acquire_platform_lock(handle, blocking=blocking, path=path)
    except BaseException:
        # 加锁失败时关闭句柄，避免文件描述符泄漏
        handle.close()
        raise

    try:
        _write_holder_pid(handle, path)
        logger.debug("Operation lock acquired: %s", path)
        yield
    finally:
        try:
            _release_platform_lock(handle)
        finally:
            handle.close()
