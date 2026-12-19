"""
SQLite 连接与损坏恢复

统一本地缓存和卡片清单的连接参数，避免两个存储模块各自维护 PRAGMA。
"""

from __future__ import annotations

import logging
import os
import sqlite3
import stat
from datetime import UTC, datetime
from pathlib import Path

from nas_photosync.core.fsutil import ensure_private_dir, open_regular_file

logger = logging.getLogger(__name__)

# SQLite 数据库及其 WAL/SHM 边车的敏感权限
_SQLITE_FILE_MODE = 0o600

SQLITE_PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA busy_timeout=5000",
    "PRAGMA foreign_keys=ON",
)


def _secure_existing_sqlite_file(path: Path) -> None:
    """
    校验已有 SQLite 文件/边车是普通文件并收紧到 ``0o600``

    Args:
        path: 数据库或边车路径

    Raises:
        OSError: 路径是符号链接/非普通文件或无法打开/收紧权限
    """
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise OSError(f"SQLite path is not a regular file: {path}")
    fd = open_regular_file(
        path,
        os.O_RDONLY,
        enforce_mode=_SQLITE_FILE_MODE,
        purpose="SQLite file",
    )
    os.close(fd)


def prepare_database_file(db_path: Path) -> None:
    """
    连接前准备敏感 SQLite 数据库文件

    父目录强制为 ``0o700``；缺失的数据库以 ``0o600`` 独占创建；已有数据库
    与 WAL/SHM 边车必须是普通文件（拒绝符号链接）并收紧到 ``0o600``。

    Args:
        db_path: 数据库路径

    Raises:
        OSError: 目录/文件权限或类型不符合安全要求
    """
    ensure_private_dir(db_path.parent, mode=0o700, purpose="state")
    try:
        info = db_path.lstat()
    except FileNotFoundError:
        fd = open_regular_file(
            db_path,
            os.O_RDWR | os.O_CREAT | os.O_EXCL,
            create_mode=_SQLITE_FILE_MODE,
            enforce_mode=_SQLITE_FILE_MODE,
            purpose="SQLite database",
        )
        os.close(fd)
    else:
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise OSError(f"SQLite database path is not a regular file: {db_path}")
        _secure_existing_sqlite_file(db_path)
    for suffix in ("-wal", "-shm"):
        _secure_existing_sqlite_file(db_path.with_name(db_path.name + suffix))


def secure_database_files(db_path: Path) -> None:
    """
    收紧数据库及其 WAL/SHM 边车权限（文件存在时）

    SQLite 在写入过程中可能才创建 ``-wal`` / ``-shm``，因此在连接与初始化
    schema 之后再次调用，确保新建边车同样是 ``0o600``。

    Args:
        db_path: 数据库路径

    Raises:
        OSError: 边车是符号链接/非普通文件或无法收紧权限
    """
    _secure_existing_sqlite_file(db_path)
    for suffix in ("-wal", "-shm"):
        _secure_existing_sqlite_file(db_path.with_name(db_path.name + suffix))


def connect(db_path: Path) -> sqlite3.Connection:
    """
    打开 SQLite 连接并应用统一 PRAGMA

    Args:
        db_path: 数据库文件路径

    Returns:
        已配置 ``row_factory`` 和 PRAGMA 的连接
    """
    prepare_database_file(db_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.row_factory = sqlite3.Row
        for pragma in SQLITE_PRAGMAS:
            conn.execute(pragma)
        secure_database_files(db_path)
    except BaseException:
        # PRAGMA 失败通常意味着文件损坏；此时连接尚未交给调用方，
        # 必须在这里关闭，否则只能等 GC，可能触发 ResourceWarning。
        conn.close()
        raise
    return conn


def _validate_readonly_sqlite_path(path: Path) -> None:
    """
    校验只读打开的 SQLite 文件/边车不是符号链接或非普通文件

    复用 ``open_regular_file``（``O_NOFOLLOW``/``O_NONBLOCK``/父级符号链接
    拒绝）打开并关闭文件，避免仅用 ``lstat`` 后再 ``resolve`` 的二次解析
    TOCTOU。文件不存在时由 sqlite3 保持原有错误语义；存在但类型异常时安全
    失败，避免只读预览通过符号链接读取其他文件。

    Args:
        path: 数据库或边车路径

    Raises:
        OSError: 路径是符号链接、父路径含符号链接、目录或其他非普通文件
    """
    try:
        fd = open_regular_file(
            path,
            os.O_RDONLY,
            enforce_mode=None,
            purpose="SQLite file",
        )
    except FileNotFoundError:
        return
    os.close(fd)


def connect_readonly(db_path: Path) -> sqlite3.Connection:
    """
    以只读模式打开已有 SQLite 数据库

    用于 ``preview`` 等只读命令：不创建文件、不修改 schema、不执行 WAL
    切换等可能写文件的 PRAGMA。数据库不存在或不可读时由 sqlite3 抛出错误，
    调用方负责降级。已存在的数据库与 WAL/SHM 边车必须是普通文件，拒绝
    符号链接。

    Args:
        db_path: 已存在的数据库文件路径

    Returns:
        已配置 ``row_factory`` 和只读参数的连接
    """
    _validate_readonly_sqlite_path(db_path)
    for suffix in ("-wal", "-shm"):
        _validate_readonly_sqlite_path(db_path.with_name(db_path.name + suffix))
    absolute_db = Path(os.path.abspath(db_path))
    uri = f"{absolute_db.as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
    except BaseException:
        conn.close()
        raise
    return conn


def close_quietly(conn: sqlite3.Connection | None) -> None:
    """
    尽力关闭连接，忽略关闭阶段的错误

    Args:
        conn: 待关闭的连接；``None`` 时直接返回
    """
    if conn is None:
        return
    try:
        conn.close()
    except sqlite3.Error:
        pass


def backup_corrupt(db_path: Path) -> None:
    """
    备份损坏的数据库文件并清理 WAL/SHM 边车文件

    调用方应先关闭旧连接。备份失败时尽力删除原文件，保证后续可以重建。

    Args:
        db_path: 损坏的数据库路径
    """
    suffix = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    backup = db_path.with_name(f"{db_path.name}.corrupt.{suffix}")
    try:
        db_path.replace(backup)
        logger.error("Backed up corrupt database to %s", backup)
    except OSError as exc:
        logger.error("Failed to back up corrupt database: %s", exc)
        try:
            db_path.unlink(missing_ok=True)
        except OSError:
            pass

    # 旧 WAL/SHM 文件不能留给新数据库，否则可能再次触发损坏
    for sidecar_suffix in ("-wal", "-shm"):
        sidecar = db_path.with_name(f"{db_path.name}{sidecar_suffix}")
        try:
            sidecar.unlink(missing_ok=True)
        except OSError:
            pass
