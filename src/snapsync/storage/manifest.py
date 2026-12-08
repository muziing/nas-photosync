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
from datetime import UTC, datetime
from pathlib import Path

from snapsync.core.events import utc_now_iso

logger = logging.getLogger(__name__)

# 当前清单 schema 版本
SCHEMA_VERSION = 1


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

    def __init__(self, db_path: str | Path) -> None:
        """
        初始化清单存储

        Args:
            db_path: SQLite 文件路径
        """
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._conn = self._open_connection()
            self._init_schema()
        except sqlite3.DatabaseError as exc:
            logger.error("清单数据库损坏，尝试备份并重建: %s", exc)
            self._backup_corrupt_file()
            self._conn = self._open_connection()
            self._init_schema()

    def _open_connection(self) -> sqlite3.Connection:
        """打开数据库连接并设置常用 PRAGMA"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _backup_corrupt_file(self) -> None:
        """关闭连接、备份并移除损坏的清单文件"""
        conn = getattr(self, "_conn", None)
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass

        suffix = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        backup = self.db_path.with_name(f"{self.db_path.name}.corrupt.{suffix}")
        try:
            self.db_path.replace(backup)
            logger.error("已备份损坏清单到 %s", backup)
        except OSError as exc:
            logger.error("备份损坏清单失败: %s", exc)
            try:
                self.db_path.unlink(missing_ok=True)
            except OSError:
                pass

        # 旧 WAL/SHM 文件不能留给新数据库，否则可能再次触发损坏
        for suffix in ("-wal", "-shm"):
            sidecar = self.db_path.with_name(f"{self.db_path.name}{suffix}")
            try:
                sidecar.unlink(missing_ok=True)
            except OSError:
                pass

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
            """
        )
        version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
        if version == 0:
            self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif version > SCHEMA_VERSION:
            raise RuntimeError(f"清单 schema 版本过新: {version} > {SCHEMA_VERSION}")
        self._conn.commit()

    def close(self) -> None:
        """关闭数据库连接"""
        self._conn.close()

    def __enter__(self) -> ManifestStore:
        return self

    def __exit__(self, *exc_info: object) -> None:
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

    def get_entry(self, card_id: str, relpath: str) -> ManifestEntry | None:
        """获取单个文件记录"""
        row = self._conn.execute(
            """
            SELECT * FROM card_files
            WHERE card_id = ? AND relpath = ?
            """,
            (card_id, relpath),
        ).fetchone()
        return self._row_to_entry(row) if row else None

    def entries_for_card(self, card_id: str) -> dict[str, ManifestEntry]:
        """获取一张卡的全部文件记录"""
        rows = self._conn.execute(
            "SELECT * FROM card_files WHERE card_id = ?", (card_id,)
        ).fetchall()
        return {str(row["relpath"]): self._row_to_entry(row) for row in rows}

    def upsert_entry(self, entry: ManifestEntry) -> None:
        """插入或更新文件记录"""
        with self._conn:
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
                WHERE card_id = ? AND relpath = ?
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
        moment = ts or _now_iso()
        with self._conn:
            self._conn.execute(
                """
                UPDATE card_files
                SET content_hash = ?, verified_ts = ?, last_seen_ts = ?
                WHERE card_id = ? AND relpath = ?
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
            entries = [entry for entry in entries if entry.relpath in relpaths]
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
