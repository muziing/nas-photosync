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
import logging
import os
import platform
import posixpath
import socket
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from nas_photosync.core.events import LedgerEvent
from nas_photosync.remote import RemoteBackend
from nas_photosync.storage.ledger_store import LedgerStore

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
        logger.debug("Failed to get the host name", exc_info=True)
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
        """保存远端后端、账本路径与本地缓存，并准备本地镜像目录"""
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

    def known_host_ids(self) -> set[str]:
        """
        返回本地镜像中已出现的主机标识

        每个主机只写自己的 ``<host_id>/`` 子目录；本地镜像拉取后会包含所有
        共享同一账本的主机。该方法只读目录名，不读取段内容。

        Returns:
            主机标识集合；本地镜像不可读时返回空集合
        """
        try:
            return {
                path.name
                for path in self._local_root.iterdir()
                if path.is_dir() and not path.name.startswith(".")
            }
        except OSError:
            return set()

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
            logger.warning("Segment is missing its checksum file: %s", remote_path)
            return False

        expected = checksum_text.strip().split()[0] if checksum_text.strip() else ""
        actual = _sha256_text(content)
        if expected != actual:
            logger.error(
                "Segment verification failed: %s (expected %s, got %s)",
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
                logger.error("Failed to pull ledger segment %s: %s", remote_path, exc)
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
            logger.info("Applied %s ledger segments", applied)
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
                logger.error("Failed to push ledger segment %s: %s", relative, exc)
                failed.append(relative)
                continue

            pushed.append(relative)
            logger.info("Pushed ledger segment %s (%s events)", relative, len(chunk))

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
                    "Failed to push outbox segment %s (kept for retry): %s",
                    relative,
                    exc,
                )
                continue
            pushed += 1

        return pushed
