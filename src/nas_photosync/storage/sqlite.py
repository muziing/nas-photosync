"""
SQLite 连接与损坏恢复

统一本地缓存和卡片清单的连接参数，避免两个存储模块各自维护 PRAGMA。
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

SQLITE_PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA busy_timeout=5000",
    "PRAGMA foreign_keys=ON",
)


def connect(db_path: Path) -> sqlite3.Connection:
    """
    打开 SQLite 连接并应用统一 PRAGMA

    Args:
        db_path: 数据库文件路径

    Returns:
        已配置 ``row_factory`` 和 PRAGMA 的连接
    """
    conn = sqlite3.connect(db_path)
    try:
        conn.row_factory = sqlite3.Row
        for pragma in SQLITE_PRAGMAS:
            conn.execute(pragma)
    except BaseException:
        # PRAGMA 失败通常意味着文件损坏；此时连接尚未交给调用方，
        # 必须在这里关闭，否则只能等 GC，可能触发 ResourceWarning。
        conn.close()
        raise
    return conn


def connect_readonly(db_path: Path) -> sqlite3.Connection:
    """
    以只读模式打开已有 SQLite 数据库

    用于 ``preview`` 等只读命令：不创建文件、不修改 schema、不执行 WAL
    切换等可能写文件的 PRAGMA。数据库不存在或不可读时由 sqlite3 抛出错误，
    调用方负责降级。

    Args:
        db_path: 已存在的数据库文件路径

    Returns:
        已配置 ``row_factory`` 和只读参数的连接
    """
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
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
