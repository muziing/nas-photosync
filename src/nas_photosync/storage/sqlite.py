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
from typing import ClassVar, Self

from nas_photosync.core.fsutil import (
    IS_WINDOWS,
    ensure_private_dir,
    open_regular_file,
    remove_regular_file,
)

logger = logging.getLogger(__name__)

# SQLite 数据库及其 WAL/SHM 边车的敏感权限
_SQLITE_FILE_MODE = 0o600

# 持久化不可信标记后缀：权限异常后保留到严格重建成功
_UNTRUSTED_MARKER_SUFFIX = ".untrusted"

# SQLite 自身维护的内部对象白名单（名称由 SQLite 固定生成小写）
_INTERNAL_TABLE_NAMES = frozenset(
    {
        "sqlite_sequence",
        "sqlite_stat1",
        "sqlite_stat2",
        "sqlite_stat3",
        "sqlite_stat4",
    }
)
_INTERNAL_AUTOINDEX_PREFIX = "sqlite_autoindex_"

SQLITE_PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA busy_timeout=5000",
    "PRAGMA foreign_keys=ON",
)


def _secure_existing_sqlite_file(
    path: Path,
    *,
    warn: bool = False,
    purpose: str = "SQLite file",
) -> None:
    """
    校验已有 SQLite 文件/边车是普通文件并收紧到 ``0o600``

    Args:
        path: 数据库或边车路径
        warn: 已有权限过宽时是否记录告警（仅对连接前存在的文件启用，避免
            新创建的 WAL/SHM 边车产生噪声）
        purpose: 日志与错误信息中的用途说明

    Raises:
        OSError: 路径是符号链接/非普通文件或无法打开/收紧权限
    """
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise OSError(f"{purpose} path is not a regular file: {path}")
    mode = stat.S_IMODE(info.st_mode)
    fd = open_regular_file(
        path,
        os.O_RDONLY,
        enforce_mode=_SQLITE_FILE_MODE,
        purpose=purpose,
    )
    os.close(fd)
    if warn and not IS_WINDOWS and mode & 0o077:
        logger.warning(
            "Tightening permissions of %s %s from %04o to %04o",
            purpose,
            path,
            mode,
            _SQLITE_FILE_MODE,
        )


def _private_path_problems(
    path: Path,
    *,
    directory: bool,
    label: str,
    check_mode: bool = True,
) -> list[str]:
    """
    返回单个本地私有路径的权限/属主/类型问题列表

    Windows 不适用 POSIX 权限位语义，直接返回空列表。

    Args:
        path: 待检查路径
        directory: 是否期望目录
        label: 日志/错误信息中的路径用途
        check_mode: 是否检查过宽的 group/other 权限位；为 ``False`` 时只检查
            符号链接、类型与属主等硬问题

    Returns:
        英文问题描述列表；路径不存在或安全时为空
    """
    if IS_WINDOWS:
        return []
    try:
        info = path.lstat()
    except FileNotFoundError:
        return []
    except OSError as exc:
        return [f"{label} {path} cannot be inspected: {exc}"]

    problems: list[str] = []
    if stat.S_ISLNK(info.st_mode):
        problems.append(f"{label} {path} is a symlink")
        return problems
    if directory and not stat.S_ISDIR(info.st_mode):
        problems.append(f"{label} {path} is not a directory")
        return problems
    if not directory and not stat.S_ISREG(info.st_mode):
        problems.append(f"{label} {path} is not a regular file")
        return problems
    expected_uid = os.geteuid()
    if info.st_uid != expected_uid:
        problems.append(
            f"{label} {path} is owned by uid {info.st_uid}, expected {expected_uid}"
        )
    if check_mode:
        mode = stat.S_IMODE(info.st_mode)
        if mode & 0o077:
            limit = 0o700 if directory else 0o600
            problems.append(
                f"{label} {path} permissions {mode:04o} are broader than {limit:04o}"
            )
    return problems


def _database_path_problems(db_path: Path, *, check_mode: bool) -> list[str]:
    """
    检查 SQLite 数据库、边车与父目录的权限/类型/属主问题

    Args:
        db_path: 数据库路径
        check_mode: 是否同时检查过宽权限位

    Returns:
        英文问题描述列表；Windows 或路径安全检查通过时为空
    """
    if IS_WINDOWS:
        return []
    problems: list[str] = []
    if db_path.parent != Path("."):
        problems.extend(
            _private_path_problems(
                db_path.parent,
                directory=True,
                label="database directory",
                check_mode=check_mode,
            )
        )
    for candidate, label in (
        (db_path, "SQLite database"),
        (db_path.with_name(db_path.name + "-wal"), "SQLite WAL sidecar"),
        (db_path.with_name(db_path.name + "-shm"), "SQLite SHM sidecar"),
        (db_path.with_name(db_path.name + "-journal"), "SQLite journal sidecar"),
    ):
        problems.extend(
            _private_path_problems(
                candidate,
                directory=False,
                label=label,
                check_mode=check_mode,
            )
        )
    return problems


def database_permission_problems(db_path: Path) -> list[str]:
    """
    检查 SQLite 数据库、边车与父目录的私有权限是否异常

    用于只读打开前 fail-closed 校验，以及可写打开时在收紧权限之前检测
    历史遗留的过宽权限/属主异常，供快速跳过与 ``verify-card --quick`` 降级。

    Args:
        db_path: 数据库路径

    Returns:
        英文问题描述列表；Windows 或路径安全检查通过时为空
    """
    return _database_path_problems(db_path, check_mode=True)


def database_hard_problems(db_path: Path) -> list[str]:
    """
    检查不可通过重建恢复的 SQLite 路径硬问题

    覆盖父目录或数据库/边车的符号链接、非预期文件类型与属主不匹配；
    这些情况下 connect 必须拒绝继续，不能先删除或重建目标文件。

    Args:
        db_path: 数据库路径

    Returns:
        英文问题描述列表；Windows 或没有硬问题时为空
    """
    return _database_path_problems(db_path, check_mode=False)


def discard_database_files(db_path: Path) -> None:
    """
    删除不可信 SQLite 数据库及其 WAL/SHM 边车（仅真实普通文件）

    用于隔离恶意 schema 或旧缓存，让后续连接创建全新受控 schema；符号链接、
    目录或其他非普通文件会被拒绝，避免误删或跟随链接。

    Args:
        db_path: 数据库路径

    Raises:
        OSError: 路径是符号链接/非普通文件或删除失败
    """
    candidates = (
        db_path,
        db_path.with_name(db_path.name + "-wal"),
        db_path.with_name(db_path.name + "-shm"),
        db_path.with_name(db_path.name + "-journal"),
    )
    for path in candidates:
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise OSError(f"Refusing to remove non-regular SQLite file: {path}")
        try:
            path.unlink()
        except FileNotFoundError:
            continue


def sqlite_schema_problems(
    conn: sqlite3.Connection,
    *,
    allowed_tables: frozenset[str],
    allowed_indexes: frozenset[str],
) -> list[str]:
    """
    校验 SQLite schema 只包含受控表和索引对象

    拒绝 attacker 预置的 trigger、view、未知表/索引，避免严格重建写入期间
    触发器重新注入伪造行或篡改数据。

    Args:
        conn: 已打开的 SQLite 连接
        allowed_tables: 允许的表名集合
        allowed_indexes: 允许的索引名集合（不含 sqlite_ 内部对象）

    Returns:
        英文问题描述列表；schema 受控时为空
    """
    rows = conn.execute("SELECT type, name FROM sqlite_master").fetchall()
    problems: list[str] = []
    for row in rows:
        object_type = str(row[0])
        name = str(row[1])
        # 只放行白名单中的真实 SQLite 内部对象（固定小写）；不能仅按
        # sqlite_ 前缀或 LIKE 'sqlite_%' 跳过，否则 writable_schema 预置的
        # sqlite_evil/SQLITE_evil 以及 sqliteXtr 等都会绕过校验。
        if object_type == "table":
            if name in _INTERNAL_TABLE_NAMES:
                continue
            if name not in allowed_tables:
                problems.append(f"unexpected table in SQLite schema: {name}")
        elif object_type == "index":
            if name.startswith(_INTERNAL_AUTOINDEX_PREFIX):
                continue
            if name not in allowed_indexes:
                problems.append(f"unexpected index in SQLite schema: {name}")
        else:
            problems.append(f"unexpected {object_type} in SQLite schema: {name}")
    return problems


def database_untrusted_marker(db_path: Path) -> Path:
    """
    返回 SQLite 缓存的持久化不可信标记路径

    Args:
        db_path: 数据库路径

    Returns:
        与数据库同目录、带 ``.untrusted`` 后缀的标记路径
    """
    return db_path.with_name(db_path.name + _UNTRUSTED_MARKER_SUFFIX)


def database_is_marked_untrusted(db_path: Path) -> bool:
    """
    判断 SQLite 缓存是否带有待严格重建的持久化不可信标记

    标记存在（含符号链接或异常类型）或无法检查时均按不可信处理，只有严格
    重建成功后才会清除。

    Args:
        db_path: 数据库路径

    Returns:
        是否处于不可信状态
    """
    marker = database_untrusted_marker(db_path)
    try:
        marker.lstat()
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.warning("Cannot inspect untrusted cache marker %s: %s", marker, exc)
        return True
    return True


def mark_database_untrusted(db_path: Path, reason: str) -> None:
    """
    持久化 SQLite 缓存不可信标记

    以 ``O_NOFOLLOW`` 与父级符号链接检查安全创建 0600 标记文件，不跟随
    符号链接或其他特殊文件目标。

    Args:
        db_path: 数据库路径
        reason: 英文原因说明

    Raises:
        OSError: 无法安全写入标记文件（如父目录含符号链接）
    """
    marker = database_untrusted_marker(db_path)
    data = (reason.strip() + "\n").encode("utf-8")
    fd = open_regular_file(
        marker,
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
        create_mode=_SQLITE_FILE_MODE,
        enforce_mode=_SQLITE_FILE_MODE,
        purpose="untrusted cache marker",
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        if fd >= 0:
            os.close(fd)


def clear_database_untrusted_marker(db_path: Path) -> bool:
    """
    清除 SQLite 缓存不可信标记（仅删除真实普通文件）

    Args:
        db_path: 数据库路径

    Returns:
        ``True`` 表示标记不存在或已清除；``False`` 表示非普通文件或删除失败
    """
    return remove_regular_file(database_untrusted_marker(db_path))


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
        _secure_existing_sqlite_file(db_path, warn=True, purpose="SQLite database")
    for suffix in ("-wal", "-shm", "-journal"):
        _secure_existing_sqlite_file(
            db_path.with_name(db_path.name + suffix),
            warn=True,
            purpose="SQLite sidecar",
        )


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
    for suffix in ("-wal", "-shm", "-journal"):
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
    for suffix in ("-wal", "-shm", "-journal"):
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

    # 旧 WAL/SHM/journal 文件不能留给新数据库，否则可能再次触发损坏
    for sidecar_suffix in ("-wal", "-shm", "-journal"):
        sidecar = db_path.with_name(f"{db_path.name}{sidecar_suffix}")
        try:
            sidecar.unlink(missing_ok=True)
        except OSError:
            pass


class SQLiteStoreBase:
    """
    本地 SQLite 缓存/清单存储的信任、schema 与上下文公共实现

    子类通过覆盖以下类属性声明自身受控 schema 与只读探针，同时保留各自
    的构造、损坏恢复和业务查询逻辑：

    - ``_schema_log_label`` / ``_schema_error_label``：日志标签；
    - ``_allowed_tables`` / ``_allowed_indexes``：受控 SQLite 对象白名单；
    - ``_readonly_error_prefix`` / ``_readonly_probe_sql``：只读模式 schema
      异常前缀与最小查询探针。
    """

    _conn: sqlite3.Connection
    permission_anomalies: tuple[str, ...]

    _schema_log_label: ClassVar[str] = "sqlite"
    _schema_error_label: ClassVar[str] = "SQLite"
    _allowed_tables: ClassVar[frozenset[str]] = frozenset()
    _allowed_indexes: ClassVar[frozenset[str]] = frozenset()
    _readonly_error_prefix: ClassVar[str] = (
        "SQLite schema contains unexpected objects: "
    )
    _readonly_probe_sql: ClassVar[tuple[str, ...]] = ()

    @property
    def trusted_permissions(self) -> bool:
        """数据库权限、属主与 schema 是否可信"""
        return not self.permission_anomalies

    def _schema_is_controlled(self) -> bool:
        """
        校验当前数据库 schema 仅包含受控表与索引

        Returns:
            ``True`` 表示未发现 trigger/view/未知对象；查询失败也按不可信处理
        """
        try:
            problems = sqlite_schema_problems(
                self._conn,
                allowed_tables=self._allowed_tables,
                allowed_indexes=self._allowed_indexes,
            )
        except sqlite3.Error as exc:
            logger.warning("Cannot inspect %s schema: %s", self._schema_log_label, exc)
            return False
        if problems:
            logger.error(
                "%s schema contains unexpected objects: %s",
                self._schema_error_label,
                "; ".join(problems),
            )
            return False
        return True

    def _validate_readonly_schema(self) -> None:
        """
        校验只读数据库具备所需表与列

        只执行 ``SELECT ... LIMIT 1`` 探针，不写入任何数据；schema 异常、
        表缺失或损坏时抛出异常，由调用方降级为无本地状态。

        Raises:
            sqlite3.DatabaseError: 数据库损坏或 schema 不兼容
        """
        problems = sqlite_schema_problems(
            self._conn,
            allowed_tables=self._allowed_tables,
            allowed_indexes=self._allowed_indexes,
        )
        if problems:
            raise sqlite3.DatabaseError(
                self._readonly_error_prefix + "; ".join(problems)
            )
        for query in self._readonly_probe_sql:
            self._conn.execute(query).fetchall()

    def close(self) -> None:
        """关闭数据库连接"""
        self._conn.close()

    def __enter__(self) -> Self:
        """进入上下文并返回自身"""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """退出上下文，关闭数据库连接"""
        self.close()
