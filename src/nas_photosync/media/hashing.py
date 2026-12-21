"""
源文件安全哈希原语

集中提供不跟随符号链接的普通文件 SHA-256、源照片快照校验与读取前后
fstat 一致性比较，供扫描、卡片核验与本地缓存等场景复用，避免多处维护
不同的打开、快照和异常语义。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from nas_photosync.core.fsutil import open_regular_file
from nas_photosync.core.photo import PhotoFile, photo_stat_mismatch

# 默认分块读取大小
HASH_CHUNK_SIZE = 1024 * 1024


class SourceFileChangedError(OSError):
    """源文件在哈希前或读取期间发生变化"""


def stat_snapshot_unchanged(
    before: os.stat_result,
    after: os.stat_result,
) -> bool:
    """
    判断两次 fstat 快照的大小、mtime、inode 与设备号是否一致

    Args:
        before: 读取前的 fstat 结果
        after: 读取后的 fstat 结果

    Returns:
        ``True`` 表示快照未发生变化
    """
    return (
        after.st_size == before.st_size
        and after.st_mtime_ns == before.st_mtime_ns
        and after.st_ino == before.st_ino
        and after.st_dev == before.st_dev
    )


def sha256_regular_file(
    path: Path,
    *,
    chunk_size: int = HASH_CHUNK_SIZE,
    purpose: str = "file",
) -> str:
    """
    计算普通文件的 SHA-256

    以 ``O_NOFOLLOW`` 打开并校验为普通文件，拒绝符号链接；读取期间发生
    异常时确保关闭已打开的文件描述符。

    Args:
        path: 待计算文件路径
        chunk_size: 分块读取大小（字节）
        purpose: 打开文件时的用途说明，用于错误信息

    Returns:
        64 位小写十六进制 SHA-256 摘要
    """
    digest = hashlib.sha256()
    fd = open_regular_file(
        path,
        os.O_RDONLY,
        enforce_mode=None,
        purpose=purpose,
    )
    try:
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            while chunk := handle.read(chunk_size):
                digest.update(chunk)
    finally:
        if fd >= 0:
            os.close(fd)
    return digest.hexdigest()


def hash_photo_file(
    photo: PhotoFile,
    *,
    chunk_size: int = HASH_CHUNK_SIZE,
    purpose: str = "source photo",
) -> str:
    """
    以不跟随符号链接方式读取源照片并校验扫描快照后计算 SHA-256

    Args:
        photo: 扫描阶段生成的照片对象（含大小/mtime/inode 快照）
        chunk_size: 分块读取大小（字节）
        purpose: 打开文件时的用途说明，用于错误信息

    Returns:
        64 位小写十六进制 SHA-256 摘要

    Raises:
        SourceFileChangedError: 打开前快照不一致或读取期间文件发生变化
        OSError: 打开失败、非普通文件或读取失败
    """
    fd = open_regular_file(
        photo.path,
        os.O_RDONLY,
        enforce_mode=None,
        purpose=purpose,
    )
    try:
        before = os.fstat(fd)
        reason = photo_stat_mismatch(photo, before)
        if reason is not None:
            raise SourceFileChangedError(
                f"Source file changed before hashing {photo.path}: {reason}"
            )
        digest = hashlib.sha256()
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            while chunk := handle.read(chunk_size):
                digest.update(chunk)
            after = os.fstat(handle.fileno())
    finally:
        if fd >= 0:
            os.close(fd)
    if not stat_snapshot_unchanged(before, after):
        raise SourceFileChangedError(
            f"Source file changed during hashing: {photo.path}"
        )
    return digest.hexdigest()
