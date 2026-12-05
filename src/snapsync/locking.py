"""
本地操作锁

SnapSync 的同步、对账、审计和维护命令可能同时操作同一份本地缓存和
账本镜像。本模块使用 POSIX ``flock`` 把这些操作串行化：

- 插卡同步使用非阻塞模式，遇到其他任务时立即失败，避免 udev 服务堆积；
- 对账、审计、重建等维护任务使用阻塞模式，等待同步结束后再执行，
  避免扫描 NAS 目录或计算哈希时与上传争抢 I/O。

锁文件放在账本本地目录的父目录下，默认是
``~/.local/share/snapsync/snapsync.lock``。进程退出或崩溃时，内核会
自动释放 ``flock``，不会留下需要手工清理的“死锁”。
"""

from __future__ import annotations

import fcntl
import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from snapsync.config import Config

logger = logging.getLogger(__name__)

# 锁文件权限：仅当前用户可读写
LOCK_FILE_MODE = 0o600


class LockBusyError(RuntimeError):
    """另一个 SnapSync 操作正在持有本地锁"""


def lock_path(config: Config) -> Path:
    """
    计算本地锁文件路径

    锁文件与账本本地镜像放在同一个数据目录下，因此测试或 e2e 使用
    临时 ``ledger.local_dir`` 时会自动获得隔离的锁文件。

    Args:
        config: 配置对象

    Returns:
        锁文件路径
    """
    local_dir = Path(config.ledger["local_dir"]).expanduser()
    return local_dir.parent / "snapsync.lock"


@contextmanager
def operation_lock(
    config: Config,
    *,
    blocking: bool = True,
) -> Iterator[None]:
    """
    获取本地操作锁

    Args:
        config: 配置对象，用于计算锁文件路径
        blocking: 为 ``True`` 时等待其他操作结束；为 ``False`` 时
            如果锁已被占用，立即抛出 :class:`LockBusyError`

    Yields:
        ``None``

    Raises:
        LockBusyError: 非阻塞模式下锁已被其他进程占用
    """
    path = lock_path(config)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)

    # 使用 os.open 创建文件，确保新文件权限为 600
    fd = os.open(path, os.O_RDWR | os.O_CREAT, LOCK_FILE_MODE)
    try:
        os.chmod(path, LOCK_FILE_MODE)
    except OSError:
        # 权限调整失败不应影响加锁本身
        logger.debug("无法调整锁文件权限: %s", path, exc_info=True)

    flags = fcntl.LOCK_EX
    if not blocking:
        flags |= fcntl.LOCK_NB

    handle = os.fdopen(fd, "r+", encoding="utf-8")
    try:
        try:
            fcntl.flock(handle.fileno(), flags)
        except BlockingIOError as exc:
            raise LockBusyError(
                f"另一个 SnapSync 操作正在运行（锁文件: {path}）"
            ) from exc

        # 记录持锁进程，便于排查问题；锁释放后内容可能保留，仅作参考
        try:
            handle.seek(0)
            handle.truncate()
            handle.write(f"{os.getpid()}\n")
            handle.flush()
        except OSError:
            logger.debug("无法写入锁文件: %s", path, exc_info=True)

        logger.debug("已获取操作锁: %s", path)
        yield
    finally:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()
