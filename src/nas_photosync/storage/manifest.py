"""
本地 SD 卡清单

清单记录“某张卡上某个相对路径对应哪个内容哈希”，用于在重复插卡时
跳过已经处理过的照片。清单是本地缓存，不是真相来源：

- 删除或损坏清单只会导致下一次全量哈希；
- 清单中的哈希只有与账本 ``processed`` 集合交叉验证后才会被信任；
- 清单不写入 NAS，也不包含 GPS 等敏感信息。
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from nas_photosync.core.events import utc_now_iso
from nas_photosync.core.fsutil import InsecurePrivatePathError
from nas_photosync.storage.sqlite import (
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
    sqlite_schema_problems,
)

logger = logging.getLogger(__name__)

# 当前清单 schema 版本
SCHEMA_VERSION = 1

_MANIFEST_TABLES = frozenset({"cards", "card_files"})
_MANIFEST_INDEXES = frozenset(
    {
        "idx_card_files_hash",
        "idx_card_files_verified",
        "idx_card_files_relpath_nocase",
    }
)


@dataclass(frozen=True)
class CardRecord:
    """一张 SD 卡的清单元数据"""

    card_id: str
    identity_source: str
    reliable: bool
    label: str | None
    total_bytes: int | None
    initialized: bool
    first_seen_ts: str
    last_seen_ts: str
    last_full_hash_ts: str | None = None


@dataclass(frozen=True)
class ManifestEntry:
    """清单中的单个文件记录"""

    card_id: str
    relpath: str
    size: int
    mtime_ns: int
    content_hash: str | None
    source: str
    verified_ts: str | None
    first_seen_ts: str
    last_seen_ts: str


def _now_iso() -> str:
    """当前 UTC 时间"""
    return utc_now_iso()


class ManifestStore:
    """本地卡片清单 SQLite 存储"""

    def __init__(self, db_path: str | Path, *, read_only: bool = False) -> None:
        """
        初始化清单存储

        Args:
            db_path: SQLite 文件路径
            read_only: 为 ``True`` 时以只读模式打开已有清单，不创建目录、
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
                            "Failed to persist untrusted manifest marker %s: %s",
                            self.db_path,
                            exc,
                        )
                detail = "; ".join(problems) or "manifest is marked untrusted"
                raise InsecurePrivatePathError(
                    "manifest database is untrusted: " + detail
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
            reasons.append(f"untrusted manifest marker present: {marker}")
        untrusted = bool(reasons)
        self.permission_anomalies = tuple(reasons)
        if self.permission_anomalies:
            logger.warning(
                "Manifest database is untrusted; isolating manifest: %s",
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
                    "Failed to persist untrusted manifest marker %s: %s",
                    self.db_path,
                    exc,
                )
            if not hard_problems:
                # 丢弃可能注入了伪造 card/entry 或恶意 schema 的清单文件，
                # 由 connect 创建全新空清单；硬路径问题交给 connect 抛出错误。
                discard_database_files(self.db_path)
            else:
                logger.warning(
                    "Manifest path has hard security problems; refusing to "
                    "rebuild in place: %s",
                    "; ".join(hard_problems),
                )
        try:
            self._conn = connect(self.db_path)
            self._init_schema()
        except sqlite3.DatabaseError as exc:
            logger.error(
                "Manifest database is corrupt; attempting backup and rebuild: %s", exc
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
                raise OSError("rebuilt manifest database schema is not controlled")
            # 已隔离重建为全新空清单：条目已作废，清除标记；当前实例仍保留
            # permission_anomalies 让本次快速跳过与清单写入降级。
            if not clear_database_untrusted_marker(self.db_path):
                logger.warning(
                    "Failed to clear untrusted manifest marker for %s; "
                    "manifest remains untrusted",
                    self.db_path,
                )
        elif not self._schema_is_controlled():
            logger.error(
                "Manifest database schema contains unexpected objects; "
                "discarding and recreating: %s",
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
                    "Failed to persist untrusted manifest marker %s: %s",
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
                raise OSError("rebuilt manifest database schema is not controlled")
            if not clear_database_untrusted_marker(self.db_path):
                logger.warning(
                    "Failed to clear untrusted manifest marker for %s; "
                    "manifest remains untrusted",
                    self.db_path,
                )

    @property
    def trusted_permissions(self) -> bool:
        """清单文件、边车与父目录权限/属主是否可信且无异常 schema"""
        return not self.permission_anomalies

    def _schema_is_controlled(self) -> bool:
        """
        校验当前清单 schema 仅包含受控表与索引

        Returns:
            ``True`` 表示未发现 trigger/view/未知对象；查询失败也按不可信处理
        """
        try:
            problems = sqlite_schema_problems(
                self._conn,
                allowed_tables=_MANIFEST_TABLES,
                allowed_indexes=_MANIFEST_INDEXES,
            )
        except sqlite3.Error as exc:
            logger.warning("Cannot inspect manifest schema: %s", exc)
            return False
        if problems:
            logger.error(
                "Manifest schema contains unexpected objects: %s",
                "; ".join(problems),
            )
            return False
        return True

    def _validate_readonly_schema(self) -> None:
        """
        校验只读清单具备预览所需的表

        只执行 ``SELECT ... LIMIT 1`` 探针，不写入任何数据；表缺失、损坏或
        存在非受控 schema 对象时抛出异常，由调用方降级为无本地清单。

        Raises:
            sqlite3.DatabaseError: 清单损坏或 schema 不兼容
        """
        problems = sqlite_schema_problems(
            self._conn,
            allowed_tables=_MANIFEST_TABLES,
            allowed_indexes=_MANIFEST_INDEXES,
        )
        if problems:
            raise sqlite3.DatabaseError(
                "manifest database schema contains unexpected objects: "
                + "; ".join(problems)
            )
        self._conn.execute("SELECT card_id FROM cards LIMIT 1").fetchall()
        self._conn.execute("SELECT card_id, relpath FROM card_files LIMIT 1").fetchall()

    def _init_schema(self) -> None:
        """初始化表结构"""
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS cards (
                card_id           TEXT PRIMARY KEY,
                identity_source   TEXT NOT NULL,
                reliable          INTEGER NOT NULL,
                label             TEXT,
                total_bytes       INTEGER,
                initialized       INTEGER NOT NULL DEFAULT 0,
                first_seen_ts     TEXT NOT NULL,
                last_seen_ts      TEXT NOT NULL,
                last_full_hash_ts TEXT
            );

            CREATE TABLE IF NOT EXISTS card_files (
                card_id       TEXT NOT NULL,
                relpath       TEXT NOT NULL,
                size          INTEGER NOT NULL,
                mtime_ns      INTEGER NOT NULL,
                content_hash  TEXT,
                source        TEXT NOT NULL,
                verified_ts   TEXT,
                first_seen_ts TEXT NOT NULL,
                last_seen_ts  TEXT NOT NULL,
                PRIMARY KEY (card_id, relpath),
                FOREIGN KEY (card_id)
                    REFERENCES cards(card_id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_card_files_hash
                ON card_files(card_id, content_hash);

            CREATE INDEX IF NOT EXISTS idx_card_files_verified
                ON card_files(card_id, verified_ts);

            -- 跨平台清单共享时，Windows 写入小写键、Linux 保留原始大小写；
            -- 用 NOCASE 索引支持大小写不敏感查找。
            CREATE INDEX IF NOT EXISTS idx_card_files_relpath_nocase
                ON card_files(card_id, relpath COLLATE NOCASE);
            """
        )
        version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
        if version == 0:
            self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif version > SCHEMA_VERSION:
            raise RuntimeError(
                f"Manifest schema version is too new: {version} > {SCHEMA_VERSION}"
            )
        self._conn.commit()
        secure_database_files(self.db_path)

    def close(self) -> None:
        """关闭数据库连接"""
        self._conn.close()

    def __enter__(self) -> ManifestStore:
        """进入上下文并返回自身"""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """退出上下文，关闭数据库连接"""
        self.close()

    # ------------------------------------------------------------------
    # 卡片
    # ------------------------------------------------------------------

    def get_card(self, card_id: str) -> CardRecord | None:
        """获取卡片记录"""
        row = self._conn.execute(
            "SELECT * FROM cards WHERE card_id = ?", (card_id,)
        ).fetchone()
        return self._row_to_card(row) if row else None

    def upsert_card(self, card: CardRecord) -> None:
        """插入或更新卡片记录"""
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO cards
                (card_id, identity_source, reliable, label, total_bytes,
                 initialized, first_seen_ts, last_seen_ts, last_full_hash_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(card_id) DO UPDATE SET
                    identity_source = excluded.identity_source,
                    reliable = excluded.reliable,
                    label = excluded.label,
                    total_bytes = excluded.total_bytes,
                    initialized = MAX(cards.initialized, excluded.initialized),
                    last_seen_ts = excluded.last_seen_ts,
                    last_full_hash_ts = COALESCE(
                        excluded.last_full_hash_ts, cards.last_full_hash_ts
                    )
                """,
                (
                    card.card_id,
                    card.identity_source,
                    1 if card.reliable else 0,
                    card.label,
                    card.total_bytes,
                    1 if card.initialized else 0,
                    card.first_seen_ts,
                    card.last_seen_ts,
                    card.last_full_hash_ts,
                ),
            )

    def mark_initialized(self, card_id: str, ts: str | None = None) -> None:
        """标记卡片已经完成过一次全量扫描"""
        moment = ts or _now_iso()
        with self._conn:
            self._conn.execute(
                """
                UPDATE cards
                SET initialized = 1, last_seen_ts = ?
                WHERE card_id = ?
                """,
                (moment, card_id),
            )

    def mark_full_hash(self, card_id: str, ts: str | None = None) -> None:
        """记录最近一次全量哈希时间"""
        moment = ts or _now_iso()
        with self._conn:
            self._conn.execute(
                """
                UPDATE cards
                SET last_full_hash_ts = ?, last_seen_ts = ?
                WHERE card_id = ?
                """,
                (moment, moment, card_id),
            )

    def touch_card(self, card_id: str, ts: str | None = None) -> None:
        """更新卡片最近出现时间"""
        moment = ts or _now_iso()
        with self._conn:
            self._conn.execute(
                "UPDATE cards SET last_seen_ts = ? WHERE card_id = ?",
                (moment, card_id),
            )

    def count_cards(self) -> int:
        """卡片数量"""
        row = self._conn.execute("SELECT COUNT(*) AS n FROM cards").fetchone()
        return int(row["n"]) if row else 0

    # ------------------------------------------------------------------
    # 文件
    # ------------------------------------------------------------------

    def _find_entry_row(self, card_id: str, relpath: str) -> sqlite3.Row | None:
        """
        查找文件记录，优先精确匹配，其次大小写不敏感匹配

        Windows 与 Linux 写入的清单键大小写可能不同；相机卡使用 FAT/exFAT，
        同一目录下不可能存在仅大小写不同的两个文件，因此大小写不敏感匹配
        不会把两张不同的照片混为一谈。若清单中已存在仅大小写不同的多行
        （历史异常数据），按未命中处理，调用方会回退到重新哈希。

        Args:
            card_id: 卡片标识
            relpath: 相对路径

        Returns:
            数据库行；未找到或存在歧义时返回 ``None``
        """
        row: sqlite3.Row | None = self._conn.execute(
            "SELECT * FROM card_files WHERE card_id = ? AND relpath = ?",
            (card_id, relpath),
        ).fetchone()
        if row is not None:
            return row

        rows: list[sqlite3.Row] = self._conn.execute(
            """
            SELECT * FROM card_files
            WHERE card_id = ? AND relpath = ? COLLATE NOCASE
            ORDER BY relpath
            LIMIT 2
            """,
            (card_id, relpath),
        ).fetchall()
        if len(rows) == 1:
            return rows[0]
        if len(rows) > 1:
            logger.debug(
                "Manifest contains paths differing only by case; "
                "treating as a miss: %s",
                relpath,
            )
        return None

    def get_entry(self, card_id: str, relpath: str) -> ManifestEntry | None:
        """获取单个文件记录（大小写不敏感）"""
        row = self._find_entry_row(card_id, relpath)
        return self._row_to_entry(row) if row else None

    def entries_for_card(self, card_id: str) -> dict[str, ManifestEntry]:
        """获取一张卡的全部文件记录"""
        rows = self._conn.execute(
            "SELECT * FROM card_files WHERE card_id = ?", (card_id,)
        ).fetchall()
        return {str(row["relpath"]): self._row_to_entry(row) for row in rows}

    def upsert_entry(self, entry: ManifestEntry) -> None:
        """
        插入或更新文件记录

        大小写不敏感地复用已有行，避免 Linux（原始大小写）与 Windows
        （小写）写入同一张卡时产生重复清单项。
        """
        with self._conn:
            existing = self._find_entry_row(entry.card_id, entry.relpath)
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE card_files
                    SET size = ?, mtime_ns = ?, content_hash = ?, source = ?,
                        verified_ts = ?, last_seen_ts = ?
                    WHERE card_id = ? AND relpath = ?
                    """,
                    (
                        entry.size,
                        entry.mtime_ns,
                        entry.content_hash,
                        entry.source,
                        entry.verified_ts,
                        entry.last_seen_ts,
                        entry.card_id,
                        str(existing["relpath"]),
                    ),
                )
                return
            self._conn.execute(
                """
                INSERT INTO card_files
                (card_id, relpath, size, mtime_ns, content_hash, source,
                 verified_ts, first_seen_ts, last_seen_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(card_id, relpath) DO UPDATE SET
                    size = excluded.size,
                    mtime_ns = excluded.mtime_ns,
                    content_hash = excluded.content_hash,
                    source = excluded.source,
                    verified_ts = excluded.verified_ts,
                    last_seen_ts = excluded.last_seen_ts
                """,
                (
                    entry.card_id,
                    entry.relpath,
                    entry.size,
                    entry.mtime_ns,
                    entry.content_hash,
                    entry.source,
                    entry.verified_ts,
                    entry.first_seen_ts,
                    entry.last_seen_ts,
                ),
            )

    def touch_entry(
        self,
        card_id: str,
        relpath: str,
        ts: str | None = None,
    ) -> None:
        """更新文件最近出现时间"""
        moment = ts or _now_iso()
        with self._conn:
            self._conn.execute(
                """
                UPDATE card_files
                SET last_seen_ts = ?
                WHERE card_id = ? AND relpath = ? COLLATE NOCASE
                """,
                (moment, card_id, relpath),
            )

    def mark_verified(
        self,
        card_id: str,
        relpath: str,
        content_hash: str,
        ts: str | None = None,
    ) -> None:
        """标记文件已经通过完整 SHA-256 确认"""
        if not self.trusted_permissions:
            logger.warning(
                "Refusing to mark manifest entry as verified: manifest is untrusted"
            )
            return
        moment = ts or _now_iso()
        with self._conn:
            self._conn.execute(
                """
                UPDATE card_files
                SET content_hash = ?, verified_ts = ?, last_seen_ts = ?
                WHERE card_id = ? AND relpath = ? COLLATE NOCASE
                """,
                (content_hash, moment, moment, card_id, relpath),
            )

    def mark_card_unverified(self, card_id: str) -> None:
        """把一张卡的所有文件标记为未验证"""
        with self._conn:
            self._conn.execute(
                """
                UPDATE card_files
                SET verified_ts = NULL
                WHERE card_id = ?
                """,
                (card_id,),
            )

    def select_verification_batch(
        self,
        card_id: str,
        limit: int,
        relpaths: set[str] | None = None,
    ) -> list[ManifestEntry]:
        """
        选择滚动校验批次

        优先选择从未验证过的文件，其次选择最久未验证的文件。

        Args:
            card_id: 卡片标识
            limit: 最多返回数量
            relpaths: 只在这些相对路径中选择；``None`` 表示全部

        Returns:
            按优先级排序的清单记录
        """
        if limit <= 0:
            return []

        rows = self._conn.execute(
            """
            SELECT * FROM card_files
            WHERE card_id = ? AND content_hash IS NOT NULL
            ORDER BY
                (verified_ts IS NOT NULL) ASC,
                verified_ts ASC,
                last_seen_ts ASC,
                relpath ASC
            """,
            (card_id,),
        ).fetchall()

        entries = [self._row_to_entry(row) for row in rows]
        if relpaths is not None:
            wanted = {relpath.casefold() for relpath in relpaths}
            entries = [entry for entry in entries if entry.relpath.casefold() in wanted]
        return entries[:limit]

    def count_entries(self, card_id: str) -> int:
        """一张卡的文件记录数量"""
        row = self._conn.execute(
            "SELECT COUNT(*) AS n FROM card_files WHERE card_id = ?",
            (card_id,),
        ).fetchone()
        return int(row["n"]) if row else 0

    def delete_card(self, card_id: str) -> None:
        """删除一张卡的全部记录"""
        with self._conn:
            self._conn.execute("DELETE FROM cards WHERE card_id = ?", (card_id,))

    # ------------------------------------------------------------------
    # 行转换
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_card(row: sqlite3.Row) -> CardRecord:
        """把数据库行转换为卡片记录"""
        return CardRecord(
            card_id=str(row["card_id"]),
            identity_source=str(row["identity_source"]),
            reliable=bool(row["reliable"]),
            label=str(row["label"]) if row["label"] is not None else None,
            total_bytes=int(row["total_bytes"])
            if row["total_bytes"] is not None
            else None,
            initialized=bool(row["initialized"]),
            first_seen_ts=str(row["first_seen_ts"]),
            last_seen_ts=str(row["last_seen_ts"]),
            last_full_hash_ts=str(row["last_full_hash_ts"])
            if row["last_full_hash_ts"] is not None
            else None,
        )

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> ManifestEntry:
        """把数据库行转换为文件记录"""
        return ManifestEntry(
            card_id=str(row["card_id"]),
            relpath=str(row["relpath"]),
            size=int(row["size"]),
            mtime_ns=int(row["mtime_ns"]),
            content_hash=str(row["content_hash"])
            if row["content_hash"] is not None
            else None,
            source=str(row["source"]),
            verified_ts=str(row["verified_ts"])
            if row["verified_ts"] is not None
            else None,
            first_seen_ts=str(row["first_seen_ts"]),
            last_seen_ts=str(row["last_seen_ts"]),
        )
