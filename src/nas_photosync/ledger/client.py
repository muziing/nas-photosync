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
import re
import socket
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from nas_photosync.core.events import LedgerEvent
from nas_photosync.core.filenames import (
    MAX_FILENAME_BYTES,
    InvalidFilenameError,
    InvalidHostIdError,
    contains_control_character,
    sanitize_filename,
    validate_basename,
    validate_host_id,
)
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.target import RemoteBackend
from nas_photosync.target.contracts import RemoteFile

logger = logging.getLogger(__name__)

# 生成 host_id 时主机名前缀允许的最大字符数；为 ``-<8位随机十六进制>``
# 预留 9 个字符，保证总长度不超过 64。
_HOST_LABEL_MAX_CHARS = 55

# 主机名中不属于 host_id 允许字符集合的连续片段统一折叠为连字符
_HOST_LABEL_INVALID_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


class LedgerPushError(RuntimeError):
    """账本段推送失败"""


class LedgerPullError(RuntimeError):
    """账本段严格拉取失败"""


class LedgerPathError(ValueError):
    """账本相对路径不安全、越界或不符合 ``<host_id>/<segment>.jsonl`` 结构"""


def _validate_ledger_segment_name(segment: str) -> str:
    """
    校验账本段文件名

    复用统一的跨平台文件名规则：拒绝空名、路径分隔符、控制字符/代理项、
    超过 255 UTF-8 字节的名称，以及需要清洗才能跨平台落盘的名称（例如
    Windows 非法字符、保留设备名、尾随空格/点）。

    Args:
        segment: 单个文件名组件（不含目录）

    Returns:
        原样返回合法段文件名

    Raises:
        LedgerPathError: 名称为空、过长、不可跨平台落盘或不是 ``.jsonl`` 段
    """
    try:
        validate_basename(segment)
    except InvalidFilenameError as exc:
        raise LedgerPathError(f"invalid ledger segment name: {segment!r}") from exc
    if len(segment.encode("utf-8")) > MAX_FILENAME_BYTES:
        raise LedgerPathError(
            f"ledger segment name exceeds {MAX_FILENAME_BYTES} UTF-8 bytes: "
            f"{segment[:32]!r}..."
        )
    try:
        sanitized = sanitize_filename(segment)
    except InvalidFilenameError as exc:
        raise LedgerPathError(f"invalid ledger segment name: {segment!r}") from exc
    if sanitized != segment:
        raise LedgerPathError(
            f"ledger segment name is not portable across platforms: {segment!r}"
        )
    if not segment.endswith(".jsonl") or segment == ".jsonl":
        raise LedgerPathError(f"ledger segment name must end with .jsonl: {segment!r}")
    return segment


def validate_ledger_relative_path(relative: str) -> str:
    """
    集中校验账本段相对路径

    只接受形如 ``<host_id>/<segment>.jsonl`` 的规范化 POSIX 相对路径：
    拒绝空路径、绝对路径、空段、``.``/``..``、NUL 与控制字符、代理项、
    反斜杠、多余层级以及非 ``.jsonl`` 后缀。调用方在拼接本地镜像路径后
    还必须做包含性检查，防止符号链接或根目录拼接越界。

    Args:
        relative: 相对于账本根的段路径

    Returns:
        原样返回通过校验的相对路径

    Raises:
        LedgerPathError: 路径不安全或结构不符合要求
    """
    if not relative:
        raise LedgerPathError("ledger path is empty")
    if contains_control_character(relative):
        raise LedgerPathError(
            f"ledger path contains control character or surrogate: {relative!r}"
        )
    if relative.startswith("/"):
        raise LedgerPathError(f"ledger path must be relative: {relative!r}")
    if "\\" in relative:
        raise LedgerPathError(f"ledger path must use '/' separators: {relative!r}")
    parts = relative.split("/")
    if len(parts) != 2:
        raise LedgerPathError(
            f"ledger path must be <host_id>/<segment>.jsonl: {relative!r}"
        )
    host_part, segment = parts
    try:
        validate_host_id(host_part)
    except InvalidHostIdError as exc:
        raise LedgerPathError(
            f"ledger path host segment is invalid: {relative!r}: {exc}"
        ) from exc
    _validate_ledger_segment_name(segment)
    return relative


@dataclass(frozen=True)
class LedgerPaths:
    """账本路径配置"""

    remote_root: str
    local_root: Path
    outbox_dir: Path
    host_id: str
    verify_segments: bool = True
    segment_max_events: int = 500

    def __post_init__(self) -> None:
        """校验 host_id，避免路径组件包含穿越字符"""
        try:
            validate_host_id(self.host_id)
        except InvalidHostIdError as exc:
            raise InvalidHostIdError(f"invalid ledger host_id: {exc}") from exc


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


def _sanitize_host_label(raw: str) -> str:
    """
    把主机名收敛为合法的 host_id 前缀

    主机名中的非法字符替换为连字符，并去除首尾的点和连字符；
    规范化后为空时回退到 ``"unknown"``，并按长度上限截断。

    Args:
        raw: 原始主机名

    Returns:
        可用于生成 host_id 的安全前缀
    """
    cleaned = _HOST_LABEL_INVALID_CHARS.sub("-", raw.strip())
    cleaned = cleaned.strip(".-")
    if not cleaned:
        return "unknown"
    return cleaned[:_HOST_LABEL_MAX_CHARS]


def load_or_create_host_id(local_root: Path, configured: str = "") -> str:
    """
    读取或生成稳定的合法主机 ID

    配置中显式指定的值必须符合 :func:`validate_host_id`，否则直接报错
    （fail-closed）。本地 ``host_id`` 文件内容非法、为空或不可读时重新
    生成合法值并覆盖写入，同时记录告警。

    Args:
        local_root: 本地账本根目录
        configured: 配置中显式指定的 host_id

    Returns:
        合法且稳定的主机 ID

    Raises:
        InvalidHostIdError: 配置中显式指定的 host_id 不合法
    """
    configured_value = configured.strip()
    if configured_value:
        try:
            return validate_host_id(configured_value)
        except InvalidHostIdError as exc:
            raise InvalidHostIdError(
                f"invalid configured ledger host_id {configured_value!r}: {exc}"
            ) from exc

    host_id_file = Path(local_root).expanduser().parent / "host_id"
    if host_id_file.exists():
        try:
            value = host_id_file.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError) as exc:
            logger.warning(
                "Failed to read host_id file %s: %s; regenerating a new host_id. "
                "Existing local mirror/outbox/journal directories for an older "
                "host_id are not migrated automatically",
                host_id_file,
                exc,
            )
        else:
            if value:
                try:
                    return validate_host_id(value)
                except InvalidHostIdError:
                    logger.warning(
                        "Invalid host_id in %s: %r; regenerating a new host_id. "
                        "Existing local mirror/outbox/journal directories for the "
                        "old host_id are not migrated automatically; review or "
                        "clean them manually if needed",
                        host_id_file,
                        value,
                    )
            else:
                logger.warning(
                    "Empty host_id file %s; regenerating a new host_id. Existing "
                    "local mirror/outbox/journal directories for an older host_id "
                    "are not migrated automatically",
                    host_id_file,
                )

    raw_name = _resolve_host_name()
    label = _sanitize_host_label(raw_name)
    if label != raw_name:
        logger.warning(
            "Host name %r is not a safe host_id prefix; using %r",
            raw_name,
            label,
        )
    value = f"{label}-{uuid.uuid4().hex[:8]}"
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
        self._host_id = validate_host_id(paths.host_id)
        self._local_root = Path(paths.local_root).expanduser()
        self._outbox_root = Path(paths.outbox_dir).expanduser()
        self._local_root.mkdir(parents=True, exist_ok=True)
        self._outbox_root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 路径
    # ------------------------------------------------------------------

    @staticmethod
    def _ensure_contained(root: Path, path: Path, label: str) -> Path:
        """
        确保解析后的路径仍位于给定根目录内

        Args:
            root: 允许的根目录
            path: 待检查的路径
            label: 路径用途，用于错误信息

        Returns:
            原样返回通过检查的路径

        Raises:
            LedgerPathError: 解析符号链接后路径越出根目录
        """
        if not path.resolve().is_relative_to(root.resolve()):
            raise LedgerPathError(f"ledger {label} path escapes its root: {path!r}")
        return path

    def remote_path(self, relative: str) -> str:
        """远程段路径；校验相对路径后拼接到远端账本根"""
        validated = validate_ledger_relative_path(relative)
        return posixpath.join(posixpath.normpath(self.paths.remote_root), validated)

    def local_path(self, relative: str) -> Path:
        """本地镜像路径；校验相对路径并确保解析后仍在镜像根内"""
        validated = validate_ledger_relative_path(relative)
        candidate = self._local_root / validated
        return self._ensure_contained(self._local_root, candidate, "local")

    def outbox_path(self, name: str) -> Path:
        """本地 outbox 路径；校验主机标识与段文件名并确保不越界"""
        segment = _validate_ledger_segment_name(name)
        candidate = self._outbox_root / self._host_id / segment
        return self._ensure_contained(self._outbox_root, candidate, "outbox")

    @staticmethod
    def _remove_temp_file(path: Path) -> None:
        """
        尽力清理写入失败留下的临时文件

        Args:
            path: 待清理的临时文件路径
        """
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.debug("Failed to remove ledger temp file %s: %s", path, exc)

    def known_host_ids(self) -> set[str]:
        """
        返回本地镜像中已出现的主机标识

        每个主机只写自己的 ``<host_id>/`` 子目录；本地镜像拉取后会包含所有
        共享同一账本的主机。该方法只读目录名，不读取段内容；不符合
        ``host_id`` 规则的目录会被忽略并记录告警。

        Returns:
            主机标识集合；本地镜像不可读时返回空集合
        """
        identifiers: set[str] = set()
        try:
            for path in self._local_root.iterdir():
                if not path.is_dir() or path.name.startswith("."):
                    continue
                try:
                    identifiers.add(validate_host_id(path.name))
                except InvalidHostIdError:
                    logger.warning(
                        "Ignoring local mirror directory with invalid host_id: %r",
                        path.name,
                    )
        except OSError:
            return set()
        return identifiers

    # ------------------------------------------------------------------
    # 拉取
    # ------------------------------------------------------------------

    def _validate_remote_entries(
        self,
        remote_files: list[RemoteFile],
        *,
        strict: bool,
    ) -> list[tuple[str, RemoteFile]]:
        """
        校验远端列表返回的每个账本条目

        Args:
            remote_files: 后端列出的文件条目
            strict: 为 True 时遇到非法条目立即抛出 ``LedgerPullError``

        Returns:
            校验后的 ``(相对路径, RemoteFile)`` 列表

        Raises:
            LedgerPullError: ``strict=True`` 且存在越界或异常路径
        """
        validated: list[tuple[str, RemoteFile]] = []
        for item in remote_files:
            try:
                relative = validate_ledger_relative_path(item.path)
            except LedgerPathError as exc:
                if strict:
                    raise LedgerPullError(
                        f"invalid remote ledger path {item.path!r}: {exc}"
                    ) from exc
                logger.error(
                    "Rejected unsafe remote ledger path %r: %s", item.path, exc
                )
                continue
            validated.append((relative, item))
        return validated

    def _apply_local_mirror(self) -> int:
        """应用本地镜像里尚未处理的合法段；越界或异常路径跳过并告警"""
        applied = 0
        for segment in sorted(self._local_root.rglob("*.jsonl")):
            relative = segment.relative_to(self._local_root).as_posix()
            try:
                validate_ledger_relative_path(relative)
                self._ensure_contained(self._local_root, segment, "local")
            except LedgerPathError as exc:
                logger.warning(
                    "Ignoring unsafe local mirror segment %r: %s", relative, exc
                )
                continue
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

    def pull(
        self,
        force: bool = False,
        *,
        strict: bool = False,
        read_only: bool = False,
    ) -> int:
        """
        拉取 NAS 上尚未同步的账本段

        Args:
            force: 为 True 时重新下载所有远端段，用于修复损坏的本地镜像
            strict: 为 True 时要求所有远端段完整可读并校验通过；任何失败都
                抛出 :class:`LedgerPullError`，不静默跳过
            read_only: 为 True 时不创建远端账本目录，供只读命令使用

        Returns:
            新增应用的段数量

        Raises:
            LedgerPullError: ``strict=True`` 且远端段缺失、读取或校验失败
        """
        if strict:
            return self._pull_strict(read_only=read_only)

        if not read_only:
            self.backend.ensure_dir(self.paths.remote_root)
        applied = self._apply_local_mirror()

        remote_files = self.backend.list_files(self.paths.remote_root, suffix=".jsonl")
        validated_remote = self._validate_remote_entries(remote_files, strict=False)
        for relative, _remote_file in sorted(
            validated_remote, key=lambda item: item[0]
        ):
            if not force and self.store.segment_seen(relative):
                continue

            try:
                local_path = self.local_path(relative)
            except LedgerPathError as exc:
                logger.error("Rejected local mirror path %r: %s", relative, exc)
                continue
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

            tmp_path = local_path.with_name(f"{local_path.name}.tmp.{os.getpid()}")
            try:
                self._ensure_contained(self._local_root, tmp_path, "local")
                local_path.parent.mkdir(parents=True, exist_ok=True)
                tmp_path.write_text(content, encoding="utf-8")
                os.replace(tmp_path, local_path)
            except LedgerPathError as exc:
                logger.error("Rejected local temp path %r: %s", tmp_path, exc)
                continue
            except OSError as exc:
                self._remove_temp_file(tmp_path)
                logger.error(
                    "Failed to write local ledger segment %s: %s", relative, exc
                )
                continue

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

    def _pull_strict(self, *, read_only: bool) -> int:
        """
        严格拉取所有远端账本段

        与普通 :meth:`pull` 不同，本方法不复用本地镜像中的段，而是重新读取
        每个远端段、校验边车哈希并严格解析。任何缺失或损坏都会抛出
        :class:`LedgerPullError`，避免核验基于不完整账本。

        Args:
            read_only: 为 True 时不创建远端账本目录

        Returns:
            应用的远端段数量

        Raises:
            LedgerPullError: 远端账本状态异常或段读取/校验失败
        """
        local_segments: list[tuple[str, Path]] = []
        for path in sorted(self._local_root.rglob("*.jsonl")):
            relative = path.relative_to(self._local_root).as_posix()
            try:
                validate_ledger_relative_path(relative)
                self._ensure_contained(self._local_root, path, "local")
            except LedgerPathError as exc:
                raise LedgerPullError(
                    f"invalid local mirror segment {relative!r}: {exc}"
                ) from exc
            local_segments.append((relative, path))

        try:
            remote_root_exists = self.backend.exists(self.paths.remote_root)
        except Exception as exc:
            raise LedgerPullError(f"cannot inspect ledger root: {exc}") from exc

        if not remote_root_exists:
            if local_segments:
                raise LedgerPullError(
                    "remote ledger root is missing but the local mirror has segments"
                )
            logger.info("Remote ledger root does not exist; treating it as empty")
            return 0

        if not read_only:
            self.backend.ensure_dir(self.paths.remote_root)

        try:
            remote_files = self.backend.list_files(
                self.paths.remote_root,
                suffix=".jsonl",
            )
        except Exception as exc:
            raise LedgerPullError(f"cannot list ledger segments: {exc}") from exc

        validated_remote = self._validate_remote_entries(remote_files, strict=True)
        if not validated_remote and local_segments:
            raise LedgerPullError(
                "remote ledger is empty but the local mirror has segments"
            )

        remote_names = {relative for relative, _ in validated_remote}
        local_names = {relative for relative, _ in local_segments}
        if local_names - remote_names:
            raise LedgerPullError(
                "local mirror has segments that are not present on the remote ledger"
            )

        applied = 0
        for relative, _remote_file in sorted(
            validated_remote, key=lambda item: item[0]
        ):
            remote_path = self.remote_path(relative)
            try:
                content = self.backend.read_text(remote_path)
            except Exception as exc:
                raise LedgerPullError(
                    f"cannot read ledger segment {relative}: {exc}"
                ) from exc

            if not self._verify_remote_segment(remote_path, content):
                raise LedgerPullError(
                    f"ledger segment checksum verification failed: {relative}"
                )

            try:
                local_path = self.local_path(relative)
            except LedgerPathError as exc:
                raise LedgerPullError(
                    f"invalid local mirror path {relative!r}: {exc}"
                ) from exc
            tmp_path = local_path.with_name(f"{local_path.name}.tmp.{os.getpid()}")
            try:
                self._ensure_contained(self._local_root, tmp_path, "local")
            except LedgerPathError as exc:
                raise LedgerPullError(
                    f"invalid local temp path {relative!r}: {exc}"
                ) from exc
            try:
                local_path.parent.mkdir(parents=True, exist_ok=True)
                tmp_path.write_text(content, encoding="utf-8")
                os.replace(tmp_path, local_path)
            except OSError as exc:
                self._remove_temp_file(tmp_path)
                raise LedgerPullError(
                    f"cannot write local ledger segment {relative}: {exc}"
                ) from exc

            try:
                self.store.apply_segment_file(local_path, strict=True)
            except ValueError as exc:
                raise LedgerPullError(
                    f"invalid ledger segment {relative}: {exc}"
                ) from exc
            self.store.record_segment(
                relative,
                local_path.stat().st_size,
                _sha256_text(content),
            )
            applied += 1

        logger.info("Strictly verified %s ledger segments", applied)
        return applied

    # ------------------------------------------------------------------
    # 推送
    # ------------------------------------------------------------------

    def _push_file(self, local_path: Path, relative: str) -> None:
        """推送单个段到 NAS，并移动到本地镜像"""
        validate_ledger_relative_path(relative)
        self._ensure_contained(self._outbox_root, local_path, "outbox")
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
            relative = validate_ledger_relative_path(
                posixpath.join(self._host_id, name)
            )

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
        host_outbox = self._outbox_root / self._host_id
        try:
            self._ensure_contained(self._outbox_root, host_outbox, "outbox")
        except LedgerPathError as exc:
            logger.error("Refusing to flush outbox: %s", exc)
            return 0
        if not host_outbox.exists():
            return 0

        pushed = 0
        for segment in sorted(host_outbox.glob("*.jsonl")):
            try:
                relative = validate_ledger_relative_path(
                    posixpath.join(self._host_id, segment.name)
                )
            except LedgerPathError as exc:
                logger.warning(
                    "Ignoring invalid outbox segment %r: %s", segment.name, exc
                )
                continue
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
