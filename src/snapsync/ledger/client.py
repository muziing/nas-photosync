"""
账本同步模块

负责：

- 从 NAS 拉取账本段
- 将本地新事件推送到 NAS
- 本地 outbox 与镜像管理
- 从 NAS 已有照片迁移生成账本
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import posixpath
import socket
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from snapsync.core.events import (
    EVENT_ADOPTED,
    STATE_PROCESSED,
    LedgerEvent,
    utc_now_iso,
)
from snapsync.media.timezone import TimezoneResolver
from snapsync.remote import RemoteBackend
from snapsync.storage.ledger_store import LedgerStore

logger = logging.getLogger(__name__)


class LedgerPushError(RuntimeError):
    """账本段推送失败"""


@dataclass(frozen=True)
class LedgerPaths:
    """账本路径配置"""

    remote_root: str
    local_root: Path
    outbox_dir: Path
    host_id: str
    verify_segments: bool = True
    segment_max_events: int = 500


def _resolve_host_name() -> str:
    """
    获取当前主机名（跨平台）

    优先使用 :func:`platform.node`，它在 Linux 与 Windows 上都可用；
    若返回空字符串，则回退到 :func:`socket.gethostname`；仍无法获取时
    使用 ``"unknown"``，保证主机 ID 始终可生成。

    Returns:
        非空主机名
    """
    name = platform.node().strip()
    if name:
        return name

    try:
        name = socket.gethostname().strip()
    except OSError:
        logger.debug("获取主机名失败", exc_info=True)
        name = ""
    return name or "unknown"


def load_or_create_host_id(local_root: Path, configured: str = "") -> str:
    """
    读取或生成稳定的主机 ID

    Args:
        local_root: 本地账本根目录
        configured: 配置中显式指定的 host_id

    Returns:
        主机 ID
    """
    if configured.strip():
        return configured.strip()

    host_id_file = Path(local_root).expanduser().parent / "host_id"
    if host_id_file.exists():
        value = host_id_file.read_text(encoding="utf-8").strip()
        if value:
            return value

    value = f"{_resolve_host_name()}-{uuid.uuid4().hex[:8]}"
    host_id_file.parent.mkdir(parents=True, exist_ok=True)
    host_id_file.write_text(value + "\n", encoding="utf-8")
    return value


def new_segment_name(now: datetime | None = None) -> str:
    """生成唯一的段文件名"""
    current = now or datetime.now(UTC)
    timestamp = current.strftime("%Y%m%dT%H%M%SZ")
    return f"{timestamp}-{uuid.uuid4().hex[:8]}.jsonl"


def _sha256_text(content: str) -> str:
    """计算文本的 SHA-256"""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


class LedgerClient:
    """账本客户端"""

    def __init__(
        self,
        backend: RemoteBackend,
        paths: LedgerPaths,
        store: LedgerStore,
    ) -> None:
        self.backend = backend
        self.paths = paths
        self.store = store
        self._local_root = Path(paths.local_root).expanduser()
        self._outbox_root = Path(paths.outbox_dir).expanduser()
        self._local_root.mkdir(parents=True, exist_ok=True)
        self._outbox_root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 路径
    # ------------------------------------------------------------------

    def remote_path(self, relative: str) -> str:
        """远程段路径"""
        return posixpath.join(self.paths.remote_root, relative)

    def local_path(self, relative: str) -> Path:
        """本地镜像路径"""
        return self._local_root / relative

    def outbox_path(self, name: str) -> Path:
        """本地 outbox 路径"""
        return self._outbox_root / self.paths.host_id / name

    # ------------------------------------------------------------------
    # 拉取
    # ------------------------------------------------------------------

    def _apply_local_mirror(self) -> int:
        """应用本地镜像里尚未处理的段"""
        applied = 0
        for segment in sorted(self._local_root.rglob("*.jsonl")):
            relative = segment.relative_to(self._local_root).as_posix()
            if self.store.segment_seen(relative):
                continue
            self.store.apply_segment_file(segment)
            self.store.record_segment(relative, segment.stat().st_size)
            applied += 1
        return applied

    def _verify_remote_segment(self, remote_path: str, content: str) -> bool:
        """校验远程段的 .sha256 边车文件"""
        if not self.paths.verify_segments:
            return True
        try:
            checksum_text = self.backend.read_text(remote_path + ".sha256")
        except Exception:
            logger.warning("段缺少校验文件: %s", remote_path)
            return False

        expected = checksum_text.strip().split()[0] if checksum_text.strip() else ""
        actual = _sha256_text(content)
        if expected != actual:
            logger.error(
                "段校验失败: %s（期望 %s，实际 %s）",
                remote_path,
                expected,
                actual,
            )
            return False
        return True

    def pull(self, force: bool = False) -> int:
        """
        拉取 NAS 上尚未同步的账本段

        Args:
            force: 为 True 时重新下载所有远端段，用于修复损坏的本地镜像

        Returns:
            新增应用的段数量
        """
        self.backend.ensure_dir(self.paths.remote_root)
        applied = self._apply_local_mirror()

        remote_files = self.backend.list_files(self.paths.remote_root, suffix=".jsonl")
        for remote_file in sorted(remote_files, key=lambda item: item.path):
            relative = remote_file.path
            if not force and self.store.segment_seen(relative):
                continue

            local_path = self.local_path(relative)
            if not force and local_path.exists():
                self.store.apply_segment_file(local_path)
                self.store.record_segment(relative, local_path.stat().st_size)
                applied += 1
                continue

            remote_path = self.remote_path(relative)
            try:
                content = self.backend.read_text(remote_path)
            except Exception as exc:
                logger.error("拉取账本段失败 %s: %s", remote_path, exc)
                continue

            if not self._verify_remote_segment(remote_path, content):
                continue

            local_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = local_path.with_name(f"{local_path.name}.tmp.{os.getpid()}")
            tmp_path.write_text(content, encoding="utf-8")
            os.replace(tmp_path, local_path)

            self.store.apply_segment_file(local_path)
            self.store.record_segment(
                relative,
                local_path.stat().st_size,
                _sha256_text(content),
            )
            applied += 1

        if applied:
            logger.info("应用了 %s 个账本段", applied)
        return applied

    # ------------------------------------------------------------------
    # 推送
    # ------------------------------------------------------------------

    def _push_file(self, local_path: Path, relative: str) -> None:
        """推送单个段到 NAS，并移动到本地镜像"""
        content = local_path.read_text(encoding="utf-8")
        remote_path = self.remote_path(relative)

        self.backend.write_text_atomic(remote_path, content)
        if self.paths.verify_segments:
            self.backend.write_text_atomic(
                remote_path + ".sha256",
                _sha256_text(content) + "\n",
            )

        mirror_path = self.local_path(relative)
        mirror_path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(local_path, mirror_path)
        self.store.record_segment(
            relative,
            mirror_path.stat().st_size,
            _sha256_text(content),
        )

    def append(self, events: list[LedgerEvent]) -> list[str]:
        """
        写入事件并推送到 NAS

        Args:
            events: 事件列表

        Returns:
            成功推送的段相对路径列表

        Raises:
            LedgerPushError: 远程推送失败（本地 outbox 保留）
        """
        if not events:
            return []

        pushed: list[str] = []
        failed: list[str] = []
        chunk_size = max(1, self.paths.segment_max_events)
        for start in range(0, len(events), chunk_size):
            chunk = events[start : start + chunk_size]
            name = new_segment_name()
            relative = posixpath.join(self.paths.host_id, name)

            outbox_path = self.outbox_path(name)
            outbox_path.parent.mkdir(parents=True, exist_ok=True)
            content = "\n".join(event.to_json() for event in chunk) + "\n"
            outbox_path.write_text(content, encoding="utf-8")

            # 先应用本地缓存，保证即使推送失败，本地判断也正确
            self.store.apply_events(chunk)

            try:
                self._push_file(outbox_path, relative)
            except Exception as exc:
                logger.error("推送账本段失败 %s: %s", relative, exc)
                failed.append(relative)
                continue

            pushed.append(relative)
            logger.info("已推送账本段 %s（%s 个事件）", relative, len(chunk))

        if failed:
            raise LedgerPushError(
                "以下账本段推送失败，已保留在 outbox: " + ", ".join(failed)
            )
        return pushed

    def flush_outbox(self) -> int:
        """
        重试推送上次遗留的 outbox 段

        Returns:
            成功推送的段数量
        """
        host_outbox = self._outbox_root / self.paths.host_id
        if not host_outbox.exists():
            return 0

        pushed = 0
        for segment in sorted(host_outbox.glob("*.jsonl")):
            relative = posixpath.join(self.paths.host_id, segment.name)
            try:
                self.store.apply_segment_file(segment)
                self._push_file(segment, relative)
            except Exception as exc:
                logger.warning(
                    "outbox 段推送失败 %s（保留待重试）: %s",
                    relative,
                    exc,
                )
                continue
            pushed += 1

        return pushed


# ----------------------------------------------------------------------
# 从 NAS 已有照片迁移
# ----------------------------------------------------------------------


def _parse_exif_datetime(value: str | None) -> datetime | None:
    """解析 exiftool 的日期字符串（不含时区部分）"""
    if not value:
        return None
    text = value.strip()
    # exiftool 可能返回 "2026:11:21 15:27:40+08:00"
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _parse_file_modify_date(value: str | None) -> datetime | None:
    """解析 exiftool 的 FileModifyDate（可能带时区）"""
    if not value:
        return None
    text = value.strip()
    for fmt in (
        "%Y:%m:%d %H:%M:%S%z",
        "%Y:%m:%d %H:%M:%S",
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _original_filename(renamed: str) -> str:
    """从重命名后的文件名中提取原始文件名

    支持两种格式：

    - ``YYYYMMDD_HHMMSS_mmm_原名.JPG``
    - ``YYYYMMDD_HHMMSS_mmm_001_原名.JPG``（带冲突计数器）
    """
    parts = renamed.split("_")
    if len(parts) < 4:
        return renamed

    # 前三段是日期、时间、毫秒
    prefix = parts[:3]
    remainder = parts[3:]
    if len(remainder) >= 2 and remainder[0].isdigit() and len(remainder[0]) == 3:
        remainder = remainder[1:]
    if not prefix or not remainder:
        return renamed
    return "_".join(remainder)


def import_from_nas(
    backend: RemoteBackend,
    client: LedgerClient,
    store: LedgerStore,
    photo_root: str,
    default_timezone: str,
    host_id: str,
) -> dict[str, int]:
    """
    扫描 NAS 上已有照片，生成 adopted 账本事件

    需要 NAS 上存在 ``sha256sum`` 和 ``exiftool``。

    Args:
        backend: 远程后端
        client: 账本客户端
        store: 本地缓存
        photo_root: 照片根目录（CAMERA_PHOTOS）
        default_timezone: 默认时区
        host_id: 导入主机 ID

    Returns:
        统计信息
    """
    logger.info("开始扫描 NAS 照片: %s", photo_root)
    hashes = backend.hash_files(photo_root)
    logger.info("SHA-256 完成: %s 个文件", len(hashes))

    exiftool_cmd = (
        "exiftool -j -n "
        "-DateTimeOriginal -CreateDate -ModifyDate -FileModifyDate "
        "-GPSLatitude -GPSLongitude -FileSize -r "
        f"{_shell_quote(photo_root)}"
    )
    logger.info("读取 EXIF: %s", photo_root)
    exif_output = backend.run_shell(exiftool_cmd, timeout=1800)
    exif_entries = json.loads(exif_output or "[]")
    exif_by_relative: dict[str, dict[str, Any]] = {}
    for entry in exif_entries:
        source = str(entry.get("SourceFile", ""))
        if not source:
            continue
        relative = posixpath.relpath(source, photo_root)
        exif_by_relative[relative] = entry

    # 第一轮：准备照片日期，供时区批量推断
    resolver = TimezoneResolver(default_timezone=default_timezone)
    prepared: list[dict[str, Any]] = []
    for index, (relative, content_hash) in enumerate(sorted(hashes.items())):
        entry = exif_by_relative.get(relative, {})
        exif_dt = (
            _parse_exif_datetime(entry.get("DateTimeOriginal"))
            or _parse_exif_datetime(entry.get("CreateDate"))
            or _parse_exif_datetime(entry.get("ModifyDate"))
        )
        file_dt = _parse_file_modify_date(entry.get("FileModifyDate"))
        if exif_dt is not None:
            photo_date = exif_dt
            time_source = "exif"
        elif file_dt is not None:
            photo_date = file_dt.replace(tzinfo=None)
            time_source = "mtime"
        else:
            photo_date = datetime.fromtimestamp(0)
            time_source = "mtime"

        prepared.append(
            {
                "index": index,
                "relative": relative,
                "hash": content_hash,
                "exif_dt": exif_dt,
                "photo_date": photo_date,
                "time_source": time_source,
                "latitude": entry.get("GPSLatitude"),
                "longitude": entry.get("GPSLongitude"),
                "size": int(entry.get("FileSize") or 0),
            }
        )

    timezone_by_index = resolver.batch_resolve_timezones(
        [
            {
                "index": item["index"],
                "date": item["photo_date"],
                "latitude": item["latitude"],
                "longitude": item["longitude"],
            }
            for item in prepared
        ]
    )

    now = utc_now_iso()
    events: list[LedgerEvent] = []
    for item in prepared:
        index = int(item["index"])
        content_hash = str(item["hash"])
        relative = str(item["relative"])
        timezone = timezone_by_index[index]
        exif_dt = item["exif_dt"]
        time_source = str(item["time_source"])
        photo_date = item["photo_date"]

        if exif_dt is not None:
            local_dt = exif_dt.replace(tzinfo=ZoneInfo(timezone))
            exif_time = exif_dt.isoformat()
        else:
            local_dt = photo_date.replace(tzinfo=ZoneInfo(timezone))
            exif_time = None
        taken_at = (
            local_dt.astimezone(UTC)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z")
        )

        existing = store.get_photo(content_hash)
        if existing is None:
            rev = 1
        elif existing["state"] == STATE_PROCESSED:
            rev = int(existing["rev"])
        else:
            rev = int(existing["rev"]) + 1

        events.append(
            LedgerEvent(
                event=EVENT_ADOPTED,
                hash=content_hash,
                rev=rev,
                host=host_id,
                ts=now,
                name=relative,
                size=int(item["size"]),
                src=_original_filename(posixpath.basename(relative)),
                exif_time=exif_time,
                tz=timezone,
                taken_at=taken_at,
                time_source=time_source,
                note="import-from-nas",
            )
        )

    for start in range(0, len(events), client.paths.segment_max_events):
        client.append(events[start : start + client.paths.segment_max_events])

    store.mark_present(set(hashes.keys()))
    logger.info(
        "迁移完成: %s 个哈希，%s 个事件",
        len(hashes),
        len(events),
    )
    return {
        "hashes": len(hashes),
        "events": len(events),
        "segments": (len(events) + client.paths.segment_max_events - 1)
        // client.paths.segment_max_events,
    }


def _shell_quote(value: str) -> str:
    """为远程 shell 命令引用路径"""
    import shlex

    return shlex.quote(value)
