"""
本地账本缓存

SQLite 只作为可重建的缓存，不作为真相来源。
真相来源是 NAS 上的只追加账本段文件。
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nas_photosync.core.events import (
    EVENT_ADOPTED,
    EVENT_UPLOADED,
    STATE_PROCESSED,
    LedgerEvent,
    utc_now_iso,
)
from nas_photosync.storage.sqlite import (
    backup_corrupt,
    close_quietly,
    connect,
    connect_readonly,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProcessedMetadata:
    """已处理照片的元数据

    用于快速跳过中的 L1 匹配：原文件名 + 大小唯一，再用 EXIF 时间确认。
    """

    content_hash: str
    src_name: str
    size: int
    exif_time: str | None
    kind: str | None = None


class LedgerStore:
    """账本 SQLite 缓存

    记录每个内容哈希的状态、EXIF 元数据和已知文件位置。
    所有数据都可以通过回放账本段重建。
    """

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
        if read_only:
            try:
                self._conn = connect_readonly(self.db_path)
                self._validate_readonly_schema()
            except Exception:
                close_quietly(getattr(self, "_conn", None))
                raise
            return
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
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
            self._conn = connect(self.db_path)
            self._init_schema()
        except Exception:
            # schema 版本过新等非损坏错误也必须关闭连接后再抛出
            close_quietly(getattr(self, "_conn", None))
            raise

    def _init_schema(self) -> None:
        """初始化表结构"""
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
                exif_time    TEXT,
                tz           TEXT,
                taken_at     TEXT,
                time_source  TEXT,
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

    def _validate_readonly_schema(self) -> None:
        """
        校验只读缓存具备预览所需的表和列

        只执行 ``SELECT ... LIMIT 1`` 探针，不写入任何数据；缺少表或旧 schema
        缺少 ``kind`` 列时抛出异常，由调用方降级为无本地状态。

        Raises:
            sqlite3.DatabaseError: 数据库损坏或 schema 不兼容
        """
        self._conn.execute("SELECT hash FROM photos LIMIT 1").fetchall()
        self._conn.execute(
            "SELECT hash, src_name, size, exif_time, kind FROM photos LIMIT 1"
        ).fetchall()

    def _ensure_columns(self) -> None:
        """为旧缓存补充新增列；本地 SQLite 是可重建缓存，允许原地迁移"""
        columns = {
            str(row["name"])
            for row in self._conn.execute("PRAGMA table_info(photos)").fetchall()
        }
        if "kind" not in columns:
            self._conn.execute("ALTER TABLE photos ADD COLUMN kind TEXT")

    def close(self) -> None:
        """关闭数据库连接"""
        self._conn.close()

    def __enter__(self) -> LedgerStore:
        """进入上下文并返回自身"""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """退出上下文，关闭数据库连接"""
        self.close()

    # ------------------------------------------------------------------
    # 事件写入
    # ------------------------------------------------------------------

    def apply_events(self, events: Iterable[LedgerEvent]) -> int:
        """
        合并账本事件

        状态按 ``rev`` 取最新；同 ``rev`` 时按 ``(ts, host)`` 兜底。
        所有事件的文件位置都会合并到 ``photo_locations``。

        Args:
            events: 账本事件

        Returns:
            实际更新状态的事件数量
        """
        updated = 0
        with self._conn:
            for event in events:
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
                         exif_time, tz, taken_at, time_source, kind, host,
                         event_ts, present, checked_ts)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(hash) DO UPDATE SET
                            algo = excluded.algo,
                            state = excluded.state,
                            rev = excluded.rev,
                            last_event = excluded.last_event,
                            size = COALESCE(excluded.size, photos.size),
                            src_name = COALESCE(
                                excluded.src_name, photos.src_name
                            ),
                            exif_time = COALESCE(
                                excluded.exif_time, photos.exif_time
                            ),
                            tz = COALESCE(excluded.tz, photos.tz),
                            taken_at = COALESCE(
                                excluded.taken_at, photos.taken_at
                            ),
                            time_source = COALESCE(
                                excluded.time_source, photos.time_source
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
                            event.exif_time,
                            event.tz,
                            event.taken_at,
                            event.time_source,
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

        默认跳过无法解析的行并记录警告；``strict=True`` 时改为抛出
        ``ValueError``，供 ``verify-card`` 要求完整账本时使用。

        Args:
            path: 段文件路径
            strict: 为 True 时任何无效行都视为错误

        Returns:
            实际合并的事件数量

        Raises:
            ValueError: ``strict=True`` 且存在无法解析的行
        """
        events: list[LedgerEvent] = []
        with open(path, encoding="utf-8") as handle:
            for line_no, line in enumerate(handle, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(LedgerEvent.from_json(line))
                except Exception as exc:
                    if strict:
                        raise ValueError(
                            f"invalid ledger line {path}:{line_no}: {exc}"
                        ) from exc
                    logger.warning(
                        "Skipping invalid ledger line %s:%s: %s", path, line_no, exc
                    )
        return self.apply_events(events)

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
            SELECT hash, src_name, size, exif_time, kind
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
                exif_time=str(row["exif_time"])
                if row["exif_time"] is not None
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
        """获取某个哈希的下一个状态版本号"""
        row = self._conn.execute(
            "SELECT rev FROM photos WHERE hash = ?", (content_hash,)
        ).fetchone()
        if row is None:
            return 1
        return int(row["rev"]) + 1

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
                   p.exif_time, p.tz, p.taken_at, p.time_source, p.host,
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
            包含 ``hash``、``name``、``source``、``size``、``taken_at``、
            ``event_ts``、``kind`` 的字典列表
        """
        rows = self._conn.execute(
            """
            SELECT l.hash, l.name, l.source,
                   p.size, p.taken_at, p.event_ts, p.kind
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

        Args:
            mirror_root: 本地账本根目录（包含 ``<host>/*.jsonl``）

        Returns:
            回放的段数量
        """
        mirror_root = Path(mirror_root).expanduser()
        with self._conn:
            self._conn.execute("DELETE FROM photos")
            self._conn.execute("DELETE FROM photo_locations")
            self._conn.execute("DELETE FROM ledger_segments")

        segments = sorted(mirror_root.rglob("*.jsonl"))
        for segment in segments:
            self.apply_segment_file(segment)
            relative = segment.relative_to(mirror_root).as_posix()
            self.record_segment(
                relative,
                segment.stat().st_size,
            )

        logger.info("Replayed %s segments from the local mirror", len(segments))
        return len(segments)
