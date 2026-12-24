"""
本地账本缓存

SQLite 只作为可重建的缓存，不作为真相来源。
真相来源是 NAS 上的只追加账本段文件。
"""

from __future__ import annotations

import logging
import os
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nas_photosync.core.events import (
    EVENT_ADOPTED,
    EVENT_UPLOADED,
    MAX_REV,
    STATE_PROCESSED,
    LedgerEvent,
    RevisionLimitError,
    utc_now_iso,
)
from nas_photosync.core.filenames import (
    InvalidHostIdError,
    contains_control_character,
    validate_host_id,
)
from nas_photosync.core.fsutil import (
    InsecurePrivatePathError,
    iter_regular_files,
    open_regular_file,
)
from nas_photosync.storage.ledger_format import (
    MAX_LEDGER_LINE_BYTES,
    MAX_LEDGER_SEGMENT_BYTES,
    MAX_LEDGER_SEGMENT_LINES,
    MAX_LEDGER_SIDECAR_BYTES,
    ledger_segment_problem,
    parse_checksum_digest,
    sha256_file_candidates,
)
from nas_photosync.storage.sqlite import (
    SQLiteStoreBase,
    backup_corrupt,
    clear_database_untrusted_marker,
    close_quietly,
    connect,
    connect_readonly,
    database_hard_problems,
    database_is_marked_untrusted,
    database_permission_problems,
    database_untrusted_marker,
    discard_database_files,
    mark_database_untrusted,
    secure_database_files,
)

logger = logging.getLogger(__name__)

_CACHE_TABLES = frozenset({"ledger_segments", "photos", "photo_locations"})
_CACHE_INDEXES = frozenset(
    {"idx_photos_state", "idx_photos_src_size", "idx_locations_name"}
)


def _sha256_file_candidates(path: Path) -> tuple[str, set[str]]:
    """
    计算本地镜像段文件原始摘要与换行规范化候选摘要

    保留模块级包装函数与常量引用，使既有资源上限测试和 monkeypatch 行为
    保持兼容；实际实现集中在 :mod:`nas_photosync.storage.ledger_format`。

    Args:
        path: 待计算文件

    Returns:
        ``(原始字节摘要, 可接受的摘要集合)``
    """
    return sha256_file_candidates(
        path,
        max_bytes=MAX_LEDGER_SEGMENT_BYTES,
        purpose="ledger mirror segment",
        label="ledger segment",
    )


def _validated_event(event: object) -> LedgerEvent:
    """
    在写入 SQLite 前重新校验事件对象

    即使调用方绕过 dataclass 构造（例如伪造对象或篡改属性），也要保证
    进入 SQLite 绑定的字段类型、范围与路径均合法，避免绑定异常或状态污染。

    Args:
        event: 待写入的事件对象

    Returns:
        通过校验的新 :class:`LedgerEvent`

    Raises:
        ValueError: 事件不是 ``LedgerEvent`` 或字段非法
    """
    if not isinstance(event, LedgerEvent):
        raise ValueError("event is not a LedgerEvent instance")
    try:
        data = event.to_dict()
        return LedgerEvent.from_dict(data)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid ledger event: {exc}") from exc


def _validate_mirror_relative(relative: str) -> str:
    """
    校验本地镜像段相对路径

    本地镜像位于可信本机磁盘，仍按纵深防御只接受
    ``<host_id>/<segment>.jsonl`` 的规范相对路径。

    Args:
        relative: 相对本地镜像根的路径

    Returns:
        原样返回合法路径

    Raises:
        ValueError: 路径不安全或结构不合法
    """
    if (
        not relative
        or contains_control_character(relative)
        or relative.startswith("/")
        or "\\" in relative
    ):
        raise ValueError(f"unsafe mirror path: {relative!r}")
    parts = relative.split("/")
    if len(parts) != 2:
        raise ValueError(f"mirror path must be <host_id>/<segment>.jsonl: {relative!r}")
    host, segment = parts
    try:
        validate_host_id(host)
    except InvalidHostIdError as exc:
        raise ValueError(f"invalid mirror host id: {relative!r}") from exc
    problem = ledger_segment_problem(segment, length_before_sanitize=False)
    if problem == "invalid_name":
        raise ValueError(f"invalid mirror segment name: {relative!r}")
    if problem in {"too_long", "not_portable"}:
        raise ValueError(f"mirror segment name is not portable: {relative!r}")
    if problem == "invalid_suffix":
        raise ValueError(f"mirror segment must end with .jsonl: {relative!r}")
    return relative


def _read_mirror_sidecar(segment: Path, mirror_root: Path) -> str | None:
    """
    读取并校验本地镜像段的 ``.sha256`` 边车

    Args:
        segment: 段文件路径
        mirror_root: 镜像根目录

    Returns:
        边车摘要；边车不存在时返回 ``None``

    Raises:
        ValueError: 边车越界、不可读、为空或格式非法
    """
    sidecar = segment.with_name(segment.name + ".sha256")
    if not sidecar.exists() and not sidecar.is_symlink():
        return None
    if not sidecar.resolve().is_relative_to(mirror_root.resolve()):
        raise ValueError(f"mirror sidecar escapes its root: {sidecar.name!r}")
    fd = -1
    try:
        fd = open_regular_file(
            sidecar,
            os.O_RDONLY,
            enforce_mode=None,
            purpose="mirror sidecar",
        )
        info = os.fstat(fd)
        if info.st_size > MAX_LEDGER_SIDECAR_BYTES:
            raise ValueError(
                f"mirror sidecar exceeds size limit of "
                f"{MAX_LEDGER_SIDECAR_BYTES} bytes: {sidecar.name!r}"
            )
        with os.fdopen(fd, encoding="utf-8", newline="") as handle:
            fd = -1
            text = handle.read()
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"cannot read mirror sidecar {sidecar.name!r}: {exc}") from exc
    finally:
        if fd >= 0:
            os.close(fd)
    digest = parse_checksum_digest(text)
    if digest is None:
        raise ValueError(f"invalid mirror sidecar checksum file: {sidecar.name!r}")
    return digest


@dataclass(frozen=True)
class ProcessedMetadata:
    """已处理照片的元数据

    用于快速跳过中的 L1 匹配：原文件名 + 大小唯一，再用 EXIF 时间确认。
    """

    content_hash: str
    src_name: str
    size: int
    captured_local: str | None
    captured_at_utc: str | None = None
    kind: str | None = None


class LedgerStore(SQLiteStoreBase):
    """账本 SQLite 缓存

    记录每个内容哈希的状态、EXIF 元数据和已知文件位置。
    所有数据都可以通过回放账本段重建。
    """

    _schema_log_label = "ledger cache"
    _schema_error_label = "Ledger cache"
    _allowed_tables = _CACHE_TABLES
    _allowed_indexes = _CACHE_INDEXES
    _readonly_error_prefix = "ledger cache schema contains unexpected objects: "
    _readonly_probe_sql = (
        "SELECT hash FROM photos LIMIT 1",
        "SELECT hash, src_name, size, captured_local, kind FROM photos LIMIT 1",
    )

    def __init__(self, db_path: str | Path, *, read_only: bool = False) -> None:
        """
        初始化缓存

        Args:
            db_path: SQLite 文件路径
            read_only: 为 ``True`` 时以只读模式打开已有数据库，不创建目录、
                不初始化或修复 schema，供 ``preview`` 等只读命令使用
        """
        self.db_path = Path(db_path).expanduser()
        self.read_only = read_only
        self.permission_anomalies: tuple[str, ...] = ()
        problems = database_permission_problems(self.db_path)
        marked_untrusted = database_is_marked_untrusted(self.db_path)
        if read_only:
            if problems or marked_untrusted:
                if problems and not marked_untrusted:
                    try:
                        mark_database_untrusted(self.db_path, "; ".join(problems))
                    except OSError as exc:
                        logger.warning(
                            "Failed to persist untrusted cache marker %s: %s",
                            self.db_path,
                            exc,
                        )
                detail = "; ".join(problems) or "cache is marked untrusted"
                raise InsecurePrivatePathError(
                    "ledger cache database is untrusted: " + detail
                )
            try:
                self._conn = connect_readonly(self.db_path)
                self._validate_readonly_schema()
            except Exception:
                close_quietly(getattr(self, "_conn", None))
                raise
            return
        reasons = list(problems)
        if marked_untrusted:
            marker = database_untrusted_marker(self.db_path)
            reasons.append(f"untrusted rebuild marker present: {marker}")
        untrusted = bool(reasons)
        self.permission_anomalies = tuple(reasons)
        if self.permission_anomalies:
            logger.warning(
                "Ledger cache database is untrusted; isolating cache: %s",
                "; ".join(self.permission_anomalies),
            )
        hard_problems = database_hard_problems(self.db_path) if untrusted else []
        if untrusted:
            try:
                mark_database_untrusted(
                    self.db_path,
                    "; ".join(self.permission_anomalies),
                )
            except OSError as exc:
                logger.warning(
                    "Failed to persist untrusted cache marker %s: %s",
                    self.db_path,
                    exc,
                )
            if not hard_problems:
                # 删除可能带恶意 trigger/view 的旧数据库与边车，交由 connect
                # 创建全新受控 schema；硬问题（符号链接/属主/非普通文件）
                # 仍交给 connect 抛出原有安全错误。
                discard_database_files(self.db_path)
            else:
                logger.warning(
                    "Ledger cache path has hard security problems; refusing "
                    "to rebuild in place: %s",
                    "; ".join(hard_problems),
                )
        try:
            self._conn = connect(self.db_path)
            self._init_schema()
        except sqlite3.DatabaseError as exc:
            # 缓存不是真相来源；损坏时备份旧文件并立即重建空库，
            # 后续可由 rebuild 从本地镜像或 NAS 账本回放恢复。
            logger.error(
                "Ledger cache is corrupt; attempting backup and rebuild: %s", exc
            )
            close_quietly(getattr(self, "_conn", None))
            backup_corrupt(self.db_path)
            try:
                self._conn = connect(self.db_path)
                self._init_schema()
            except Exception:
                close_quietly(getattr(self, "_conn", None))
                raise
        except Exception:
            # schema 版本过新等非损坏错误也必须关闭连接后再抛出
            close_quietly(getattr(self, "_conn", None))
            raise
        if untrusted:
            if not self._schema_is_controlled():
                close_quietly(self._conn)
                raise OSError("rebuilt ledger cache schema is not controlled")
            try:
                self.clear_cache()
                mark_database_untrusted(
                    self.db_path,
                    "; ".join(self.permission_anomalies),
                )
            except Exception:
                close_quietly(self._conn)
                raise
        elif not self._schema_is_controlled():
            logger.error(
                "Ledger cache schema contains unexpected objects; discarding "
                "and recreating: %s",
                self.db_path,
            )
            close_quietly(self._conn)
            discard_database_files(self.db_path)
            self.permission_anomalies = (
                "unexpected SQLite schema objects were detected and removed",
            )
            try:
                mark_database_untrusted(
                    self.db_path,
                    self.permission_anomalies[0],
                )
            except OSError as exc:
                logger.warning(
                    "Failed to persist untrusted cache marker %s: %s",
                    self.db_path,
                    exc,
                )
            try:
                self._conn = connect(self.db_path)
                self._init_schema()
            except Exception:
                close_quietly(getattr(self, "_conn", None))
                raise
            if not self._schema_is_controlled():
                close_quietly(self._conn)
                raise OSError("rebuilt ledger cache schema is not controlled")
            self.clear_cache()

    def mark_strict_rebuild_complete(self) -> None:
        """
        标记严格重建完成：复核 schema 后清除持久化不可信标记并恢复信任

        只能在清空缓存后通过严格拉取成功重建数据时调用；schema 异常或清除
        标记失败时保持不可信状态，下一次打开仍会触发隔离与重建。
        """
        if not self._schema_is_controlled():
            logger.error(
                "Refusing to clear untrusted cache marker for %s: schema is "
                "not controlled",
                self.db_path,
            )
            return
        if not clear_database_untrusted_marker(self.db_path):
            logger.warning(
                "Failed to clear untrusted cache marker for %s; "
                "cache remains untrusted",
                self.db_path,
            )
            return
        self.permission_anomalies = ()

    def _init_schema(self) -> None:
        """初始化表结构；检测到 V1 时间列时丢弃可重建的旧缓存"""
        columns = {
            str(row["name"])
            for row in self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='photos'"
            ).fetchall()
        }
        if columns:
            photo_columns = {
                str(row["name"])
                for row in self._conn.execute("PRAGMA table_info(photos)").fetchall()
            }
            if "tz" in photo_columns or "taken_at" in photo_columns:
                logger.info(
                    "Discarding V1 ledger cache schema at %s; it will be rebuilt "
                    "from V2 ledger segments",
                    self.db_path,
                )
                self._conn.executescript(
                    """
                    DROP TABLE IF EXISTS photos;
                    DROP TABLE IF EXISTS photo_locations;
                    DROP TABLE IF EXISTS ledger_segments;
                    """
                )
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS ledger_segments (
                path        TEXT PRIMARY KEY,
                size        INTEGER NOT NULL,
                sha256      TEXT,
                fetched_at  TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS photos (
                hash         TEXT PRIMARY KEY,
                algo         TEXT NOT NULL DEFAULT 'sha256',
                state        TEXT NOT NULL,
                rev          INTEGER NOT NULL,
                last_event   TEXT NOT NULL,
                size         INTEGER,
                src_name     TEXT,
                captured_local     TEXT,
                captured_at_utc    TEXT,
                utc_offset_minutes INTEGER,
                time_source        TEXT,
                offset_source      TEXT,
                kind         TEXT,
                host         TEXT,
                event_ts     TEXT NOT NULL,
                present      INTEGER,
                checked_ts   TEXT
            );

            CREATE TABLE IF NOT EXISTS photo_locations (
                hash    TEXT NOT NULL,
                name    TEXT NOT NULL,
                source  TEXT NOT NULL,
                PRIMARY KEY (hash, name)
            );

            CREATE INDEX IF NOT EXISTS idx_photos_state ON photos(state);
            CREATE INDEX IF NOT EXISTS idx_photos_src_size
                ON photos(src_name, size);
            CREATE INDEX IF NOT EXISTS idx_locations_name
                ON photo_locations(name);
            """
        )
        self._ensure_columns()
        self._conn.commit()
        secure_database_files(self.db_path)

    def _ensure_columns(self) -> None:
        """为同版本旧缓存补充新增列；跨版本时间列由初始化阶段整体丢弃"""
        columns = {
            str(row["name"])
            for row in self._conn.execute("PRAGMA table_info(photos)").fetchall()
        }
        additions = {
            "kind": "TEXT",
            "captured_at_utc": "TEXT",
            "utc_offset_minutes": "INTEGER",
            "offset_source": "TEXT",
        }
        for name, column_type in additions.items():
            if name not in columns:
                self._conn.execute(
                    f"ALTER TABLE photos ADD COLUMN {name} {column_type}"
                )

    # ------------------------------------------------------------------
    # 事件写入
    # ------------------------------------------------------------------

    def apply_events(
        self,
        events: Iterable[LedgerEvent],
        *,
        strict: bool = False,
    ) -> int:
        """
        合并账本事件

        状态按 ``rev`` 取最新；同 ``rev`` 时按 ``(ts, host)`` 兜底。
        所有事件的文件位置都会合并到 ``photo_locations``。写入前会重新校验
        每个事件；非严格模式跳过非法事件并汇总告警，避免 SQLite 绑定崩溃。

        Args:
            events: 账本事件
            strict: 为 ``True`` 时遇到非法事件直接抛出 ``ValueError``

        Returns:
            实际更新状态的事件数量

        Raises:
            ValueError: ``strict=True`` 且事件字段非法
        """
        validated: list[LedgerEvent] = []
        invalid = 0
        for raw_event in events:
            try:
                validated.append(_validated_event(raw_event))
            except ValueError as exc:
                if strict:
                    raise
                invalid += 1
                logger.warning("Skipping invalid ledger event: %s", exc)
        if invalid:
            logger.error(
                "Skipped %s invalid ledger event(s) while applying events",
                invalid,
            )

        updated = 0
        with self._conn:
            for event in validated:
                current = self._conn.execute(
                    "SELECT rev, state, event_ts, host FROM photos WHERE hash = ?",
                    (event.hash,),
                ).fetchone()

                should_update = True
                if current is not None:
                    current_rev = int(current["rev"])
                    if event.rev < current_rev:
                        should_update = False
                    elif event.rev == current_rev:
                        current_key = (
                            str(current["event_ts"]),
                            str(current["host"]),
                        )
                        event_key = (event.ts, event.host)
                        if event.state == current["state"]:
                            should_update = False
                        elif event_key <= current_key:
                            should_update = False

                if should_update:
                    self._conn.execute(
                        """
                        INSERT INTO photos
                        (hash, algo, state, rev, last_event, size, src_name,
                         captured_local, captured_at_utc, utc_offset_minutes,
                         time_source, offset_source, kind, host,
                         event_ts, present, checked_ts)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(hash) DO UPDATE SET
                            algo = excluded.algo,
                            state = excluded.state,
                            rev = excluded.rev,
                            last_event = excluded.last_event,
                            size = COALESCE(excluded.size, photos.size),
                            src_name = COALESCE(
                                excluded.src_name, photos.src_name
                            ),
                            captured_local = COALESCE(
                                excluded.captured_local, photos.captured_local
                            ),
                            captured_at_utc = COALESCE(
                                excluded.captured_at_utc, photos.captured_at_utc
                            ),
                            utc_offset_minutes = COALESCE(
                                excluded.utc_offset_minutes,
                                photos.utc_offset_minutes
                            ),
                            time_source = COALESCE(
                                excluded.time_source, photos.time_source
                            ),
                            offset_source = COALESCE(
                                excluded.offset_source, photos.offset_source
                            ),
                            kind = COALESCE(excluded.kind, photos.kind),
                            host = excluded.host,
                            event_ts = excluded.event_ts,
                            present = COALESCE(
                                excluded.present, photos.present
                            )
                        """,
                        (
                            event.hash,
                            event.algo,
                            event.state,
                            event.rev,
                            event.event,
                            event.size,
                            event.src,
                            event.captured_local,
                            event.captured_at_utc,
                            event.utc_offset_minutes,
                            event.time_source,
                            event.offset_source,
                            event.kind,
                            event.host,
                            event.ts,
                            1 if event.event == EVENT_UPLOADED else None,
                            None,
                        ),
                    )
                    updated += 1

                if event.name and event.event in {
                    EVENT_UPLOADED,
                    EVENT_ADOPTED,
                }:
                    self._conn.execute(
                        """
                        INSERT OR IGNORE INTO photo_locations
                        (hash, name, source)
                        VALUES (?, ?, ?)
                        """,
                        (event.hash, event.name, event.event),
                    )

        return updated

    def apply_segment_file(self, path: Path, *, strict: bool = False) -> int:
        """
        回放一个 JSONL 段文件

        默认跳过无法解析的行并记录逐行与汇总告警；``strict=True`` 时改为抛出
        ``ValueError``，供严格拉取与 ``verify-card`` 要求完整账本时使用。

        Args:
            path: 段文件路径
            strict: 为 True 时任何无效行都视为错误

        Returns:
            实际合并的事件数量

        Raises:
            ValueError: ``strict=True`` 且存在无法解析的行或非法编码
        """
        events: list[LedgerEvent] = []
        invalid = 0
        fd = -1
        try:
            fd = open_regular_file(
                path,
                os.O_RDONLY,
                enforce_mode=None,
                purpose="ledger segment",
            )
            info = os.fstat(fd)
            if info.st_size > MAX_LEDGER_SEGMENT_BYTES:
                message = (
                    f"ledger segment exceeds size limit "
                    f"({info.st_size} > {MAX_LEDGER_SEGMENT_BYTES} bytes): {path}"
                )
                if strict:
                    raise ValueError(message)
                logger.error("Skipping oversized ledger segment: %s", message)
                return 0
            with os.fdopen(fd, encoding="utf-8", newline="") as handle:
                fd = -1
                for line_no, line in enumerate(handle, 1):
                    if line_no > MAX_LEDGER_SEGMENT_LINES:
                        message = (
                            f"ledger segment exceeds line limit "
                            f"({MAX_LEDGER_SEGMENT_LINES} lines): {path}"
                        )
                        if strict:
                            raise ValueError(message)
                        logger.error("Skipping oversized ledger segment: %s", message)
                        return 0
                    if len(line.encode("utf-8")) > MAX_LEDGER_LINE_BYTES:
                        message = (
                            f"ledger line {path}:{line_no} exceeds "
                            f"{MAX_LEDGER_LINE_BYTES} bytes"
                        )
                        if strict:
                            raise ValueError(message)
                        invalid += 1
                        logger.warning("Skipping oversized ledger line: %s", message)
                        continue
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        events.append(LedgerEvent.from_json(stripped))
                    except Exception as exc:
                        if strict:
                            raise ValueError(
                                f"invalid ledger line {path}:{line_no}: {exc}"
                            ) from exc
                        invalid += 1
                        logger.warning(
                            "Skipping invalid ledger line %s:%s: %s",
                            path,
                            line_no,
                            exc,
                        )
        except UnicodeError as exc:
            if strict:
                raise ValueError(
                    f"invalid ledger segment encoding {path}: {exc}"
                ) from exc
            logger.error(
                "Skipping ledger segment %s because it is not valid UTF-8: %s",
                path,
                exc,
            )
            return 0
        finally:
            if fd >= 0:
                os.close(fd)
        if invalid:
            logger.error(
                "Skipped %s invalid ledger line(s) while replaying %s",
                invalid,
                path,
            )
        return self.apply_events(events, strict=strict)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    def processed_hashes(self) -> set[str]:
        """获取所有已处理的内容哈希"""
        rows = self._conn.execute(
            "SELECT hash FROM photos WHERE state = ?", (STATE_PROCESSED,)
        ).fetchall()
        return {str(row["hash"]) for row in rows}

    def processed_metadata(self) -> list[ProcessedMetadata]:
        """获取已处理照片的元数据

        只返回原文件名和大小都存在的记录，供快速跳过 L1 使用。
        """
        rows = self._conn.execute(
            """
            SELECT hash, src_name, size, captured_local, captured_at_utc, kind
            FROM photos
            WHERE state = ?
              AND src_name IS NOT NULL
              AND size IS NOT NULL
            """,
            (STATE_PROCESSED,),
        ).fetchall()
        return [
            ProcessedMetadata(
                content_hash=str(row["hash"]),
                src_name=str(row["src_name"]),
                size=int(row["size"]),
                captured_local=str(row["captured_local"])
                if row["captured_local"] is not None
                else None,
                captured_at_utc=str(row["captured_at_utc"])
                if row["captured_at_utc"] is not None
                else None,
                kind=str(row["kind"]) if row["kind"] is not None else None,
            )
            for row in rows
        ]

    def get_photo(self, content_hash: str) -> dict[str, Any] | None:
        """获取单个哈希的记录"""
        row = self._conn.execute(
            "SELECT * FROM photos WHERE hash = ?", (content_hash,)
        ).fetchone()
        return dict(row) if row else None

    def next_rev(self, content_hash: str) -> int:
        """
        获取某个哈希的下一个状态版本号

        Args:
            content_hash: 内容哈希

        Returns:
            下一个可用的 ``rev``；未知哈希返回 1

        Raises:
            RevisionLimitError: 当前 ``rev`` 已达到 ``MAX_REV``，无法继续递增
        """
        row = self._conn.execute(
            "SELECT rev FROM photos WHERE hash = ?", (content_hash,)
        ).fetchone()
        if row is None:
            return 1
        current = int(row["rev"])
        if current >= MAX_REV:
            raise RevisionLimitError(
                f"ledger revision limit reached for hash {content_hash} "
                f"(max rev {MAX_REV})"
            )
        return current + 1

    def clear_cache(self) -> None:
        """
        清空本地账本缓存中的数据表

        用于本地 SQLite 缓存权限/属主异常时丢弃可能被篡改的状态，随后由
        NAS 严格账本重新回放；保留数据库文件、权限与 schema。
        """
        with self._conn:
            self._conn.execute("DELETE FROM photos")
            self._conn.execute("DELETE FROM photo_locations")
            self._conn.execute("DELETE FROM ledger_segments")

    def count(self) -> int:
        """照片哈希总数"""
        row = self._conn.execute("SELECT COUNT(*) AS n FROM photos").fetchone()
        return int(row["n"]) if row else 0

    def status_counts(self) -> dict[str, int]:
        """状态统计"""
        result: dict[str, int] = {
            "total": self.count(),
            "processed": 0,
            "forgotten": 0,
            "present": 0,
            "missing": 0,
            "unknown_presence": 0,
        }
        for row in self._conn.execute(
            "SELECT state, COUNT(*) AS n FROM photos GROUP BY state"
        ):
            result[str(row["state"])] = int(row["n"])
        for row in self._conn.execute(
            "SELECT present, COUNT(*) AS n FROM photos GROUP BY present"
        ):
            if row["present"] == 1:
                result["present"] = int(row["n"])
            elif row["present"] == 0:
                result["missing"] = int(row["n"])
            else:
                result["unknown_presence"] = int(row["n"])
        return result

    def get_recent_photos(self, limit: int = 10) -> list[dict[str, Any]]:
        """最近处理的事件"""
        rows = self._conn.execute(
            """
            SELECT p.hash, p.state, p.last_event, p.size, p.src_name,
                   p.captured_local, p.captured_at_utc, p.utc_offset_minutes,
                   p.time_source, p.offset_source, p.host,
                   p.event_ts, p.present,
                   (SELECT l.name FROM photo_locations l
                    WHERE l.hash = p.hash ORDER BY l.name LIMIT 1) AS name
            FROM photos p
            ORDER BY p.event_ts DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def all_locations(self) -> list[dict[str, Any]]:
        """获取所有已知文件位置"""
        rows = self._conn.execute(
            "SELECT hash, name, source FROM photo_locations ORDER BY name"
        ).fetchall()
        return [dict(row) for row in rows]

    def audit_locations(self) -> list[dict[str, Any]]:
        """
        获取审计过滤需要的已知位置元数据

        在 ``all_locations`` 基础上连接 ``photos``，补充大小、拍摄时间与
        媒体类型，供 ``audit --media/--since/--max-size`` 在哈希前过滤。

        Returns:
            包含 ``hash``、``name``、``source``、``size``、
            ``captured_at_utc``、``event_ts``、``kind`` 的字典列表
        """
        rows = self._conn.execute(
            """
            SELECT l.hash, l.name, l.source,
                   p.size, p.captured_at_utc, p.event_ts, p.kind
            FROM photo_locations l
            LEFT JOIN photos p ON p.hash = l.hash
            ORDER BY l.name
            """
        ).fetchall()
        return [dict(row) for row in rows]

    def get_missing(self) -> list[dict[str, Any]]:
        """获取所有 present=0 的照片"""
        rows = self._conn.execute(
            """
            SELECT p.hash, p.src_name, p.event_ts,
                   (SELECT l.name FROM photo_locations l
                    WHERE l.hash = p.hash ORDER BY l.name LIMIT 1) AS name
            FROM photos p
            WHERE p.present = 0
            ORDER BY p.event_ts
            """
        ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # 段管理
    # ------------------------------------------------------------------

    def segment_seen(self, path: str) -> bool:
        """是否已经处理过某个段"""
        row = self._conn.execute(
            "SELECT 1 FROM ledger_segments WHERE path = ? LIMIT 1", (path,)
        ).fetchone()
        return row is not None

    def get_segment(self, path: str) -> dict[str, Any] | None:
        """获取单个已记录段的元数据"""
        row = self._conn.execute(
            "SELECT path, size, sha256, fetched_at FROM ledger_segments WHERE path = ?",
            (path,),
        ).fetchone()
        return dict(row) if row else None

    def record_segment(self, path: str, size: int, sha256: str | None = None) -> None:
        """记录已处理的段"""
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO ledger_segments(path, size, sha256, fetched_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    size = excluded.size,
                    sha256 = COALESCE(excluded.sha256, ledger_segments.sha256),
                    fetched_at = excluded.fetched_at
                """,
                (path, size, sha256, utc_now_iso()),
            )

    def list_segments(self) -> list[dict[str, Any]]:
        """列出已处理的段"""
        rows = self._conn.execute(
            "SELECT * FROM ledger_segments ORDER BY path"
        ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # 对账
    # ------------------------------------------------------------------

    def mark_present(self, present_names: set[str]) -> None:
        """
        根据目录扫描结果更新 present 状态

        - 有位置记录、但扫描结果中都不存在：``present = 0``
        - 任意一个位置存在：``present = 1``
        - 没有位置记录（例如被 ignore 的照片）：保持 NULL

        Args:
            present_names: 当前目录中存在的文件名集合
        """
        checked_ts = utc_now_iso()
        with self._conn:
            self._conn.execute(
                """
                UPDATE photos
                SET present = 0, checked_ts = ?
                WHERE hash IN (
                    SELECT DISTINCT hash FROM photo_locations
                )
                """,
                (checked_ts,),
            )

            if present_names:
                self._conn.execute(
                    "CREATE TEMP TABLE IF NOT EXISTS _present_names ("
                    "name TEXT PRIMARY KEY)"
                )
                self._conn.execute("DELETE FROM _present_names")
                self._conn.executemany(
                    "INSERT OR IGNORE INTO _present_names(name) VALUES (?)",
                    ((name,) for name in present_names),
                )
                self._conn.execute(
                    """
                    UPDATE photos
                    SET present = 1
                    WHERE hash IN (
                        SELECT l.hash
                        FROM photo_locations l
                        JOIN _present_names p ON l.name = p.name
                    )
                    """
                )

            self._conn.execute(
                "UPDATE photos SET checked_ts = ? WHERE present IS NOT NULL",
                (checked_ts,),
            )

    # ------------------------------------------------------------------
    # 重建
    # ------------------------------------------------------------------

    def rebuild_from_mirror(self, mirror_root: Path) -> int:
        """
        从本地账本镜像重建缓存

        回放前先读取已记录的段摘要并校验段内容与可选 ``.sha256`` 边车：
        摘要不一致或边车损坏的段会被跳过并报错，不会进入缓存；既无记录
        摘要也无边车的旧镜像段会记录告警后回放，并在回放后补记摘要。

        Args:
            mirror_root: 本地账本根目录（包含 ``<host>/*.jsonl``）

        Returns:
            实际回放的段数量
        """
        mirror_root = Path(mirror_root).expanduser()
        recorded_rows = {str(row["path"]): row for row in self.list_segments()}
        with self._conn:
            self._conn.execute("DELETE FROM photos")
            self._conn.execute("DELETE FROM photo_locations")
            self._conn.execute("DELETE FROM ledger_segments")

        segments = iter_regular_files(mirror_root, ".jsonl")
        replayed = 0
        failed = 0
        unverified = 0
        for segment in segments:
            relative = segment.relative_to(mirror_root).as_posix()
            try:
                _validate_mirror_relative(relative)
                if not segment.resolve().is_relative_to(mirror_root.resolve()):
                    raise ValueError(f"mirror segment escapes its root: {relative!r}")
                actual, actual_candidates = _sha256_file_candidates(segment)
                size = segment.stat().st_size
                sidecar_digest = _read_mirror_sidecar(segment, mirror_root)
            except (OSError, ValueError) as exc:
                failed += 1
                logger.error(
                    "Skipping unsafe or unreadable local mirror segment %r: %s",
                    relative,
                    exc,
                )
                continue

            recorded = recorded_rows.get(relative)
            recorded_digest = (
                str(recorded["sha256"])
                if recorded is not None and recorded["sha256"]
                else None
            )
            verified = False
            if recorded_digest is not None:
                verified = True
                if recorded_digest not in actual_candidates:
                    failed += 1
                    logger.error(
                        "Local mirror segment %s failed recorded checksum "
                        "verification (expected %s, got %s)",
                        relative,
                        recorded_digest,
                        actual,
                    )
                    continue
            if sidecar_digest is not None:
                verified = True
                if sidecar_digest not in actual_candidates:
                    failed += 1
                    logger.error(
                        "Local mirror segment %s failed sidecar checksum "
                        "verification (expected %s, got %s)",
                        relative,
                        sidecar_digest,
                        actual,
                    )
                    continue
            if not verified:
                unverified += 1
                logger.warning(
                    "Replaying local mirror segment %s without a recorded "
                    "digest or sidecar",
                    relative,
                )
            self.apply_segment_file(segment)
            self.record_segment(relative, size, actual)
            replayed += 1

        if failed:
            logger.error(
                "Skipped %s local mirror segment(s) during rebuild because "
                "verification failed",
                failed,
            )
        if unverified:
            logger.warning(
                "Replayed %s local mirror segment(s) without prior verification data",
                unverified,
            )
        logger.info("Replayed %s segments from the local mirror", replayed)
        return replayed
