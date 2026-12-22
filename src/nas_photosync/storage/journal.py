"""
上传批次 journal

本地只追加 JSONL 记录每次上传批次的开始、逐文件结果和结束状态，用于：

- 中断后识别上次未完成的批次；
- 清理远端 ``.temp`` 中残留的临时文件；
- 排障时查看每个文件的校验方式、复用状态和错误。

journal 是辅助状态，不是真相来源；任何读写失败都只记录日志，不影响同步。
"""

from __future__ import annotations

import json
import logging
import os
import stat
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nas_photosync.core.filenames import validate_host_id
from nas_photosync.core.fsutil import (
    ensure_private_dir,
    open_regular_file,
    remove_regular_file,
)

logger = logging.getLogger(__name__)

# journal 记录格式版本
JOURNAL_VERSION = 1

# journal 文件保留天数；过期文件由 :meth:`UploadJournal.prune` 清理
JOURNAL_RETENTION_DAYS = 14

# 已成功上传的状态值；其余状态都视为仍可能残留临时文件
_STATE_UPLOADED = "uploaded"

# journal 读取上限：避免损坏或恶意放大的文件占满内存/CPU
MAX_JOURNAL_FILE_BYTES = 16 * 1024 * 1024
MAX_JOURNAL_LINES = 100_000


@dataclass(frozen=True)
class JournalItem:
    """
    批次 journal 中的一个文件

    Attributes:
        item_id: 批次内从 0 开始的稳定编号
        src: 源文件名，用于排障
        name: 初始远端相对路径，例如 ``2026-12/xxx.JPG``
        temp_name: ``.temp`` 中的临时文件名；为空时回退到 ``name`` 的 basename
        size: 文件字节数
        content_hash: 内容 SHA-256，可能为空
        cached_path: 本地缓存路径，可能为空
    """

    item_id: int
    src: str
    name: str
    size: int
    temp_name: str | None = None
    content_hash: str | None = None
    cached_path: Path | None = None


class UploadJournal:
    """上传批次 journal 管理器"""

    def __init__(
        self,
        root: Path,
        host_id: str,
        retention_days: int = JOURNAL_RETENTION_DAYS,
    ) -> None:
        """
        初始化 journal 管理器

        Args:
            root: journal 根目录
            host_id: 主机标识，用作子目录名
            retention_days: 保留天数

        Raises:
            InvalidHostIdError: ``host_id`` 不符合允许的字符集合或长度
        """
        self.root = Path(root).expanduser()
        self.host_id = validate_host_id(host_id)
        self.retention_days = max(0, int(retention_days))

    @property
    def host_dir(self) -> Path:
        """当前主机的 journal 目录（host_id 已在初始化时校验）"""
        return self.root / self.host_id

    def _path(self, batch_id: str) -> Path:
        """批次 journal 文件路径"""
        return self.host_dir / f"{batch_id}.jsonl"

    def begin(self, items: Sequence[JournalItem], remote_root: str) -> str | None:
        """
        开始一个批次并写入 ``batch_start``

        Args:
            items: 本批次文件列表
            remote_root: NAS 照片目录

        Returns:
            批次 ID；写入失败时返回 ``None``，调用方应继续同步
        """
        batch_id = self._new_batch_id()
        record: dict[str, Any] = {
            "v": JOURNAL_VERSION,
            "type": "batch_start",
            "batch": batch_id,
            "ts": _utc_now_iso(),
            "host": self.host_id,
            "remote": remote_root,
            "items": [
                {
                    "id": item.item_id,
                    "src": item.src,
                    "name": item.name,
                    "temp": item.temp_name,
                    "size": item.size,
                    "hash": item.content_hash,
                    "cached": str(item.cached_path) if item.cached_path else None,
                }
                for item in items
            ],
        }
        if not self._append(self._path(batch_id), record):
            return None
        return batch_id

    def record(
        self,
        batch_id: str | None,
        item_id: int,
        *,
        success: bool,
        remote_name: str | None = None,
        verification: str | None = None,
        existing: bool = False,
        seconds: float | None = None,
        error: str | None = None,
    ) -> None:
        """
        记录单个文件的上传结果

        Args:
            batch_id: :meth:`begin` 返回的批次 ID；``None`` 表示跳过
            item_id: 批次内文件编号
            success: 是否成功
            remote_name: 实际使用的远端文件名
            verification: 校验方式
            existing: 是否复用了已存在的目标文件
            seconds: 传输耗时，可能为空
            error: 失败原因
        """
        if batch_id is None:
            return
        record: dict[str, Any] = {
            "v": JOURNAL_VERSION,
            "type": "item",
            "batch": batch_id,
            "id": item_id,
            "state": _STATE_UPLOADED if success else "failed",
            "remote_name": remote_name,
            "verify": verification,
            "existing": existing,
            "seconds": seconds,
            "error": error,
            "ts": _utc_now_iso(),
        }
        self._append(self._path(batch_id), record)

    def finish(
        self,
        batch_id: str | None,
        *,
        uploaded: int,
        failed: int,
        seconds: float | None = None,
    ) -> None:
        """
        结束一个批次

        写入 ``batch_end``；本批全部成功时删除 journal 文件，有失败时保留
        供下次启动清理和排障。

        Args:
            batch_id: 批次 ID；``None`` 表示跳过
            uploaded: 成功文件数
            failed: 失败文件数
            seconds: 批次总耗时，可能为空
        """
        if batch_id is None:
            return
        path = self._path(batch_id)
        self._append(
            path,
            {
                "v": JOURNAL_VERSION,
                "type": "batch_end",
                "batch": batch_id,
                "uploaded": uploaded,
                "failed": failed,
                "seconds": seconds,
                "ts": _utc_now_iso(),
            },
        )
        if failed == 0:
            self._unlink(path, "Completed journal")

    def pending_temp_names(self) -> list[str]:
        """
        收集未成功上传项对应的临时文件名

        Returns:
            去重排序后的临时文件名列表；读取失败时返回已收集的部分
        """
        names: set[str] = set()
        if not self.host_dir.exists():
            return []

        for path in sorted(self.host_dir.glob("*.jsonl")):
            items, uploaded_ids = self._parse_pending(path)
            for item_id, name in items:
                if item_id in uploaded_ids:
                    continue
                names.add(name)
        return sorted(names)

    def prune(self) -> int:
        """
        删除超过保留天数的 journal 文件

        Returns:
            删除的文件数量
        """
        if not self.host_dir.exists():
            return 0

        deadline = datetime.now(UTC) - timedelta(days=self.retention_days)
        removed = 0
        for path in sorted(self.host_dir.glob("*.jsonl")):
            try:
                info = path.lstat()
            except OSError as exc:
                logger.debug("Failed to stat journal %s: %s", path, exc)
                continue
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                continue
            try:
                modified = datetime.fromtimestamp(info.st_mtime, tz=UTC)
            except (OSError, OverflowError, ValueError) as exc:
                logger.debug("Failed to read journal mtime %s: %s", path, exc)
                continue
            if modified >= deadline:
                continue
            if self._unlink(path, "Expired journal"):
                removed += 1
        if removed:
            logger.info("Removed %s expired upload journal(s)", removed)
        return removed

    # ------------------------------------------------------------------
    # 内部实现
    # ------------------------------------------------------------------

    @staticmethod
    def _new_batch_id() -> str:
        """生成唯一批次 ID"""
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        return f"{timestamp}-{uuid.uuid4().hex[:8]}"

    def _append(self, path: Path, record: dict[str, Any]) -> bool:
        """
        追加一条记录并落盘

        Args:
            path: journal 文件路径
            record: 可 JSON 序列化的记录

        Returns:
            写入成功返回 ``True``
        """
        try:
            ensure_private_dir(self.root, mode=0o700, purpose="journal")
            ensure_private_dir(path.parent, mode=0o700, purpose="journal")
            fd = open_regular_file(
                path,
                os.O_WRONLY | os.O_CREAT | os.O_APPEND,
                create_mode=0o600,
                enforce_mode=0o600,
                purpose="journal file",
            )
            with os.fdopen(fd, "a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        except (OSError, TypeError, ValueError) as exc:
            logger.warning("Failed to write upload journal %s: %s", path, exc)
            return False
        return True

    def _unlink(self, path: Path, reason: str) -> bool:
        """
        尽力删除 journal 文件

        Args:
            path: journal 文件路径
            reason: 删除原因，用于日志

        Returns:
            文件不存在或删除成功返回 ``True``
        """
        try:
            info = path.lstat()
        except FileNotFoundError:
            return True
        except OSError as exc:
            logger.warning("Failed to inspect journal %s: %s", path, exc)
            return False
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            logger.warning("Refusing to remove non-regular journal file: %s", path)
            return False
        if not remove_regular_file(path):
            logger.warning("Failed to remove journal %s", path)
            return False
        logger.debug("%s removed: %s", reason, path)
        return True

    def _read_records(self, path: Path) -> list[dict[str, Any]]:
        """
        流式逐行读取 journal 记录，跳过损坏行并限制大小/行数

        Args:
            path: journal 文件路径

        Returns:
            解析成功的记录列表；读取失败或超限时返回已解析部分
        """
        records: list[dict[str, Any]] = []
        fd = -1
        try:
            fd = open_regular_file(
                path,
                os.O_RDONLY,
                enforce_mode=None,
                purpose="journal file",
            )
            info = os.fstat(fd)
            if info.st_size > MAX_JOURNAL_FILE_BYTES:
                logger.warning(
                    "Skipping upload journal %s: size %s exceeds limit %s bytes",
                    path,
                    info.st_size,
                    MAX_JOURNAL_FILE_BYTES,
                )
                return []
            with os.fdopen(fd, encoding="utf-8", newline="") as handle:
                fd = -1
                for line_number, line in enumerate(handle, 1):
                    if line_number > MAX_JOURNAL_LINES:
                        logger.warning(
                            "Stopping read of upload journal %s after %s lines "
                            "(limit %s)",
                            path,
                            line_number - 1,
                            MAX_JOURNAL_LINES,
                        )
                        break
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError:
                        logger.warning(
                            "Ignoring corrupt line %s in upload journal %s",
                            line_number,
                            path,
                        )
                        continue
                    if not isinstance(record, dict):
                        logger.warning(
                            "Ignoring non-object record at line %s in upload "
                            "journal %s",
                            line_number,
                            path,
                        )
                        continue
                    records.append(record)
        except (OSError, UnicodeError) as exc:
            logger.warning("Failed to read upload journal %s: %s", path, exc)
            return records
        finally:
            if fd >= 0:
                os.close(fd)
        return records

    def _parse_pending(self, path: Path) -> tuple[list[tuple[int, str]], set[int]]:
        """
        解析一个 journal 中未成功上传的项

        Args:
            path: journal 文件路径

        Returns:
            ``(条目列表, 已成功编号集合)``；条目为 ``(编号, 临时文件名)``
        """
        items: list[tuple[int, str]] = []
        uploaded_ids: set[int] = set()
        for record in self._read_records(path):
            record_type = record.get("type")
            if record_type == "batch_start":
                raw_items = record.get("items")
                if not isinstance(raw_items, list):
                    continue
                for raw_item in raw_items:
                    if not isinstance(raw_item, dict):
                        continue
                    item_id = raw_item.get("id")
                    # 新 journal 显式记录 ``temp``；旧 journal 的 ``name``
                    # 本身就是 .temp 下的 basename，可以直接回退使用。
                    name = raw_item.get("temp") or raw_item.get("name")
                    if isinstance(item_id, int) and isinstance(name, str) and name:
                        items.append((item_id, name))
            elif record_type == "item" and record.get("state") == _STATE_UPLOADED:
                item_id = record.get("id")
                if isinstance(item_id, int):
                    uploaded_ids.add(item_id)
        return items, uploaded_ids


def _utc_now_iso() -> str:
    """返回当前 UTC 时间的 ISO 字符串"""
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
