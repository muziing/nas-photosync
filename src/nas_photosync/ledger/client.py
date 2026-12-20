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
from nas_photosync.core.fsutil import (
    atomic_write_text,
    ensure_private_dir,
    iter_regular_files,
    open_regular_file,
    remove_regular_file,
)
from nas_photosync.storage.ledger_store import LedgerStore, parse_checksum_digest
from nas_photosync.target import RemoteBackend
from nas_photosync.target.contracts import RemoteFile

logger = logging.getLogger(__name__)

# 生成 host_id 时主机名前缀允许的最大字符数；为 ``-<8位随机十六进制>``
# 预留 9 个字符，保证总长度不超过 64。
_HOST_LABEL_MAX_CHARS = 55

# 主机名中不属于 host_id 允许字符集合的连续片段统一折叠为连字符
_HOST_LABEL_INVALID_CHARS = re.compile(r"[^A-Za-z0-9._-]+")

# 账本段/outbox 读取上限：避免不可信超大段或单行占满内存/CPU
MAX_LEDGER_SEGMENT_BYTES = 16 * 1024 * 1024
MAX_LEDGER_SEGMENT_LINES = 100_000
MAX_LEDGER_LINE_BYTES = 1024 * 1024
MAX_LEDGER_SIDECAR_BYTES = 4096
MAX_HOST_ID_FILE_BYTES = 1024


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
            fd = open_regular_file(
                host_id_file,
                os.O_RDONLY,
                enforce_mode=None,
                purpose="host_id file",
            )
            try:
                info = os.fstat(fd)
                if info.st_size > MAX_HOST_ID_FILE_BYTES:
                    raise OSError(
                        f"host_id file exceeds size limit of "
                        f"{MAX_HOST_ID_FILE_BYTES} bytes: {host_id_file}"
                    )
                with os.fdopen(fd, encoding="utf-8", newline="") as handle:
                    fd = -1
                    value = handle.read(MAX_HOST_ID_FILE_BYTES + 1).strip()
            finally:
                if fd >= 0:
                    os.close(fd)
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
    ensure_private_dir(host_id_file.parent, mode=0o700, purpose="state")
    atomic_write_text(host_id_file, value + "\n", mode=0o600)
    return value


def new_segment_name(now: datetime | None = None) -> str:
    """生成唯一的段文件名"""
    current = now or datetime.now(UTC)
    timestamp = current.strftime("%Y%m%dT%H%M%SZ")
    return f"{timestamp}-{uuid.uuid4().hex[:8]}.jsonl"


def _sha256_text(content: str) -> str:
    """计算文本 UTF-8 字节的 SHA-256"""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _sha256_candidates(data: bytes) -> set[str]:
    """
    生成原始字节与换行规范化形式对应的候选摘要

    Args:
        data: 原始字节

    Returns:
        包含原始、LF 规范化（如适用）与 CRLF 形式（如适用）的摘要集合
    """
    candidates = {hashlib.sha256(data).hexdigest()}
    lf = data.replace(b"\r\n", b"\n")
    if lf != data:
        candidates.add(hashlib.sha256(lf).hexdigest())
    crlf = lf.replace(b"\n", b"\r\n")
    if crlf != data:
        candidates.add(hashlib.sha256(crlf).hexdigest())
    return candidates


def _sha256_text_candidates(content: str) -> set[str]:
    """计算文本内容的候选 SHA-256 集合（兼容到手的 CRLF/LF 文本）"""
    return _sha256_candidates(content.encode("utf-8"))


def _sha256_file_candidates(path: Path) -> tuple[str, set[str]]:
    """
    计算文件原始摘要以及换行规范化后的候选摘要

    使用 ``O_NOFOLLOW`` 打开并校验普通文件，拒绝符号链接本地镜像段。

    Args:
        path: 待计算文件

    Returns:
        ``(原始字节摘要, 可接受的摘要集合)``
    """
    fd = open_regular_file(
        path,
        os.O_RDONLY,
        enforce_mode=None,
        purpose="local ledger segment",
    )
    try:
        info = os.fstat(fd)
        if info.st_size > MAX_LEDGER_SEGMENT_BYTES:
            raise OSError(
                f"local ledger segment exceeds size limit "
                f"({info.st_size} > {MAX_LEDGER_SEGMENT_BYTES} bytes): {path}"
            )
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            data = handle.read()
    finally:
        if fd >= 0:
            os.close(fd)
    raw = hashlib.sha256(data).hexdigest()
    return raw, _sha256_candidates(data)


def _read_text_exact(
    path: Path,
    *,
    max_bytes: int | None = None,
) -> str:
    """
    按原始换行读取文本，不做平台换行转换

    使用 ``O_NOFOLLOW`` 打开并校验普通文件，并在读取前按大小上限拒绝超大
    本地账本段、边车或 outbox 段；边车可传更小的 ``max_bytes``。

    Args:
        path: 文件路径
        max_bytes: 可选大小上限；``None`` 使用 :data:`MAX_LEDGER_SEGMENT_BYTES`

    Returns:
        UTF-8 文本内容

    Raises:
        OSError: 打开/读取失败或文件超过大小上限
    """
    limit = MAX_LEDGER_SEGMENT_BYTES if max_bytes is None else max(0, int(max_bytes))
    fd = open_regular_file(
        path,
        os.O_RDONLY,
        enforce_mode=None,
        purpose="local ledger file",
    )
    try:
        info = os.fstat(fd)
        if info.st_size > limit:
            raise OSError(
                f"local ledger file exceeds size limit "
                f"({info.st_size} > {limit} bytes): {path}"
            )
        with os.fdopen(fd, encoding="utf-8", newline="") as handle:
            fd = -1
            return handle.read()
    finally:
        if fd >= 0:
            os.close(fd)


def _parse_outbox_events(content: str, relative: str) -> list[LedgerEvent]:
    """
    严格解析 outbox 段内容

    outbox 段必须先完整通过 JSONL 与事件 schema 校验，才允许写入缓存、
    推送或移出 outbox；空段、缺少结尾换行（疑似截断）或任意非法事件都会
    导致整段被拒绝并保留。

    Args:
        content: 段文本
        relative: 段相对路径，用于错误信息

    Returns:
        按行解析出的事件列表（至少一个）

    Raises:
        ValueError: 段为空、疑似截断或包含非法事件
    """
    if not content:
        raise ValueError("outbox segment is empty")
    if len(content.encode("utf-8")) > MAX_LEDGER_SEGMENT_BYTES:
        raise ValueError(
            f"outbox segment exceeds size limit of {MAX_LEDGER_SEGMENT_BYTES} bytes"
        )
    if not content.endswith("\n"):
        raise ValueError("outbox segment appears truncated (missing trailing newline)")
    lines = content.splitlines()
    if len(lines) > MAX_LEDGER_SEGMENT_LINES:
        raise ValueError(
            f"outbox segment exceeds line limit of {MAX_LEDGER_SEGMENT_LINES}"
        )
    events: list[LedgerEvent] = []
    for line_no, line in enumerate(lines, 1):
        if len(line.encode("utf-8")) > MAX_LEDGER_LINE_BYTES:
            raise ValueError(
                f"outbox line {line_no} in {relative} exceeds "
                f"{MAX_LEDGER_LINE_BYTES} bytes"
            )
        stripped = line.strip()
        if not stripped:
            continue
        try:
            events.append(LedgerEvent.from_json(stripped))
        except Exception as exc:
            raise ValueError(
                f"invalid outbox line {line_no} in {relative}: {exc}"
            ) from exc
    if not events:
        raise ValueError("outbox segment contains no events")
    return events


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
        ensure_private_dir(self._local_root, mode=0o700, purpose="local mirror")
        ensure_private_dir(self._outbox_root, mode=0o700, purpose="outbox")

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
        if not remove_regular_file(path):
            logger.debug("Refusing or failing to remove ledger temp file %s", path)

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

    def _local_sidecar_path(self, segment: Path) -> Path:
        """返回本地镜像段对应的 ``.sha256`` 边车路径"""
        return segment.with_name(segment.name + ".sha256")

    def _verify_local_segment(
        self, segment: Path, relative: str
    ) -> tuple[bool, str, set[str], bool]:
        """
        校验本地镜像段的文件内容摘要

        优先使用 SQLite 中记录的段摘要与同目录 ``.sha256`` 边车；两者都
        存在时必须都一致。返回是否通过、实际原始摘要、可接受的候选摘要
        集合（原始字节/LF/CRLF 形式），以及是否存在任何可校验的摘要依据。

        Args:
            segment: 本地镜像段文件
            relative: 相对本地镜像根的路径

        Returns:
            ``(是否通过, 实际摘要, 候选摘要集合, 是否有校验依据)``
        """
        actual, actual_candidates = _sha256_file_candidates(segment)
        expected: list[tuple[str, str]] = []
        record = self.store.get_segment(relative)
        if record is not None and record.get("sha256"):
            expected.append(("recorded", str(record["sha256"])))
        sidecar = self._local_sidecar_path(segment)
        try:
            self._ensure_contained(self._local_root, sidecar, "local")
        except LedgerPathError as exc:
            logger.error(
                "Rejected local ledger checksum sidecar for %s: %s", relative, exc
            )
            return False, actual, actual_candidates, True
        if sidecar.exists() or sidecar.is_symlink():
            try:
                checksum_text = _read_text_exact(
                    sidecar, max_bytes=MAX_LEDGER_SIDECAR_BYTES
                )
            except (OSError, UnicodeError) as exc:
                logger.error(
                    "Failed to read local ledger checksum sidecar for %s: %s",
                    relative,
                    exc,
                )
                return False, actual, actual_candidates, True
            digest = parse_checksum_digest(checksum_text)
            if digest is None:
                logger.error("Invalid local ledger checksum sidecar for %s", relative)
                return False, actual, actual_candidates, True
            expected.append(("sidecar", digest))
        if not expected:
            return True, actual, actual_candidates, False
        for source, digest in expected:
            if digest not in actual_candidates:
                logger.error(
                    "Local ledger segment verification failed for %s "
                    "(%s expected %s, got %s)",
                    relative,
                    source,
                    digest,
                    actual,
                )
                return False, actual, actual_candidates, True
        return True, actual, actual_candidates, True

    def _record_local_segment(
        self,
        relative: str,
        local_path: Path,
        size: int,
        digest: str,
    ) -> None:
        """
        记录段摘要并尽力写入本地镜像 ``.sha256`` 边车

        Args:
            relative: 相对本地镜像根的路径
            local_path: 本地镜像段文件
            size: 文件大小
            digest: 内容 SHA-256
        """
        self.store.record_segment(relative, size, digest)
        sidecar = self._local_sidecar_path(local_path)
        try:
            self._ensure_contained(self._local_root, sidecar, "local")
            ensure_private_dir(local_path.parent, mode=0o700, purpose="local mirror")
            atomic_write_text(sidecar, digest + "\n", mode=0o600)
        except (LedgerPathError, OSError) as exc:
            logger.warning(
                "Failed to write local ledger checksum sidecar for %s: %s",
                relative,
                exc,
            )

    def _fsync_directory(self, path: Path) -> None:
        """尽力同步目录项；平台不支持时只记录 debug 日志"""
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        except OSError as exc:
            logger.debug("Cannot open directory for fsync %s: %s", path, exc)
            return
        try:
            os.fsync(fd)
        except OSError as exc:
            logger.debug("Failed to fsync directory %s: %s", path, exc)
        finally:
            os.close(fd)

    def _write_outbox_segment(self, path: Path, content: str) -> None:
        """
        原子写入 outbox 段

        先在同目录创建独占临时文件并 fsync，再以 ``os.replace`` 替换目标
        并尽力同步目录；失败时清理临时文件，避免留下截断段。

        Args:
            path: outbox 段最终路径
            content: 完整 JSONL 文本

        Raises:
            LedgerPathError: 目标或临时路径越界
            OSError: 写入、fsync 或替换失败
        """
        self._ensure_contained(self._outbox_root, path, "outbox")
        ensure_private_dir(path.parent, mode=0o700, purpose="outbox")
        atomic_write_text(path, content, mode=0o600)

    def _apply_local_mirror(self) -> int:
        """应用本地镜像里尚未处理的段；回放前校验已记录摘要/边车"""
        applied = 0
        failed = 0
        for segment in iter_regular_files(self._local_root, ".jsonl"):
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
            try:
                ok, digest, _candidates, had_evidence = self._verify_local_segment(
                    segment, relative
                )
            except OSError as exc:
                failed += 1
                logger.error("Cannot read local mirror segment %s: %s", relative, exc)
                continue
            if not ok:
                failed += 1
                logger.error(
                    "Skipping local mirror segment %s because verification failed",
                    relative,
                )
                continue
            if not had_evidence:
                logger.warning(
                    "Replaying local mirror segment %s without a recorded digest "
                    "or sidecar",
                    relative,
                )
            self.store.apply_segment_file(segment)
            self._record_local_segment(
                relative,
                segment,
                segment.stat().st_size,
                digest,
            )
            applied += 1
        if failed:
            logger.error(
                "Skipped %s local mirror segment(s) that failed verification",
                failed,
            )
        return applied

    def _read_remote_checksum(self, remote_path: str) -> str | None:
        """
        读取远端段 ``.sha256`` 边车并返回合法摘要

        Args:
            remote_path: 远端段路径

        Returns:
            小写 64 位十六进制摘要；边车缺失或格式非法时返回 ``None``
        """
        try:
            checksum_text = self.backend.read_text(remote_path + ".sha256")
        except Exception as exc:
            logger.error(
                "Segment is missing its checksum file: %s (%s)", remote_path, exc
            )
            return None
        if len(checksum_text.encode("utf-8")) > MAX_LEDGER_SIDECAR_BYTES:
            logger.error(
                "Segment checksum file exceeds size limit of %s bytes: %s",
                MAX_LEDGER_SIDECAR_BYTES,
                remote_path,
            )
            return None
        expected = parse_checksum_digest(checksum_text)
        if expected is None:
            logger.error("Segment checksum file is invalid: %s", remote_path)
        return expected

    def _verify_remote_segment(
        self,
        remote_path: str,
        content: str,
        *,
        strict: bool = False,
    ) -> bool:
        """
        校验远程段的 ``.sha256`` 边车文件

        Args:
            remote_path: 远端段路径
            content: 段文本
            strict: 为 True 时即使配置关闭 ``verify_segments`` 也强制校验

        Returns:
            校验是否通过
        """
        if not self.paths.verify_segments and not strict:
            return True
        expected = self._read_remote_checksum(remote_path)
        if expected is None:
            return False
        actual = _sha256_text(content)
        if expected not in _sha256_text_candidates(content):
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

        if not self.paths.verify_segments:
            logger.warning(
                "Ledger segment checksum verification is disabled by "
                "ledger.verify_segments=false"
            )
        if not read_only:
            self.backend.ensure_dir(self.paths.remote_root)
        applied = self._apply_local_mirror()
        failed_verification = 0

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
            remote_path = self.remote_path(relative)
            if not force and local_path.exists():
                try:
                    local_ok, local_digest, local_candidates, had_evidence = (
                        self._verify_local_segment(local_path, relative)
                    )
                except OSError as exc:
                    local_ok, local_digest, local_candidates, had_evidence = (
                        False,
                        "",
                        set(),
                        False,
                    )
                    logger.error(
                        "Cannot read local mirror segment %s: %s", relative, exc
                    )
                if local_ok and had_evidence:
                    self.store.apply_segment_file(local_path)
                    self._record_local_segment(
                        relative,
                        local_path,
                        local_path.stat().st_size,
                        local_digest,
                    )
                    applied += 1
                    continue
                if local_ok and not had_evidence:
                    if not self.paths.verify_segments:
                        logger.warning(
                            "Applying unverified local mirror segment %s "
                            "(ledger.verify_segments=false)",
                            relative,
                        )
                        self.store.apply_segment_file(local_path)
                        self._record_local_segment(
                            relative,
                            local_path,
                            local_path.stat().st_size,
                            local_digest,
                        )
                        applied += 1
                        continue
                    expected = self._read_remote_checksum(remote_path)
                    if expected is not None and expected in local_candidates:
                        logger.warning(
                            "Applying local mirror segment %s verified against "
                            "the remote checksum sidecar",
                            relative,
                        )
                        self.store.apply_segment_file(local_path)
                        self._record_local_segment(
                            relative,
                            local_path,
                            local_path.stat().st_size,
                            local_digest,
                        )
                        applied += 1
                        continue
                    if expected is None:
                        failed_verification += 1
                        continue
                    logger.error(
                        "Local mirror segment %s does not match the remote "
                        "checksum sidecar; re-downloading",
                        relative,
                    )
                else:
                    logger.error(
                        "Local mirror segment %s failed verification; "
                        "re-downloading from the remote ledger",
                        relative,
                    )

            try:
                content = self.backend.read_text(remote_path)
            except Exception as exc:
                logger.error("Failed to pull ledger segment %s: %s", remote_path, exc)
                continue
            content_size = len(content.encode("utf-8"))
            if content_size > MAX_LEDGER_SEGMENT_BYTES:
                failed_verification += 1
                logger.error(
                    "Rejected oversized ledger segment %s (%s > %s bytes)",
                    remote_path,
                    content_size,
                    MAX_LEDGER_SEGMENT_BYTES,
                )
                continue

            if not self._verify_remote_segment(remote_path, content):
                failed_verification += 1
                continue

            try:
                ensure_private_dir(
                    local_path.parent, mode=0o700, purpose="local mirror"
                )
                atomic_write_text(local_path, content, mode=0o600)
            except OSError as exc:
                logger.error(
                    "Failed to write local ledger segment %s: %s", relative, exc
                )
                continue

            self.store.apply_segment_file(local_path)
            self._record_local_segment(
                relative,
                local_path,
                local_path.stat().st_size,
                _sha256_text(content),
            )
            applied += 1

        if failed_verification:
            logger.error(
                "Skipped %s ledger segment(s) because integrity or checksum "
                "verification failed",
                failed_verification,
            )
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
        for path in iter_regular_files(self._local_root, ".jsonl"):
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
        if not self.paths.verify_segments:
            logger.warning(
                "ledger.verify_segments=false is ignored in strict mode; "
                "checksum verification remains enforced"
            )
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
            content_size = len(content.encode("utf-8"))
            if content_size > MAX_LEDGER_SEGMENT_BYTES:
                logger.error(
                    "Rejected oversized ledger segment %s (%s > %s bytes)",
                    relative,
                    content_size,
                    MAX_LEDGER_SEGMENT_BYTES,
                )
                raise LedgerPullError(
                    f"ledger segment {relative} exceeds size limit of "
                    f"{MAX_LEDGER_SEGMENT_BYTES} bytes"
                )

            if not self._verify_remote_segment(remote_path, content, strict=True):
                raise LedgerPullError(
                    f"ledger segment checksum verification failed: {relative}"
                )

            try:
                local_path = self.local_path(relative)
            except LedgerPathError as exc:
                raise LedgerPullError(
                    f"invalid local mirror path {relative!r}: {exc}"
                ) from exc
            try:
                ensure_private_dir(
                    local_path.parent, mode=0o700, purpose="local mirror"
                )
                atomic_write_text(local_path, content, mode=0o600)
            except OSError as exc:
                raise LedgerPullError(
                    f"cannot write local ledger segment {relative}: {exc}"
                ) from exc

            try:
                self.store.apply_segment_file(local_path, strict=True)
            except ValueError as exc:
                raise LedgerPullError(
                    f"invalid ledger segment {relative}: {exc}"
                ) from exc
            self._record_local_segment(
                relative,
                local_path,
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
        """推送本机 outbox 段到 NAS，并移动到本地镜像"""
        validated = validate_ledger_relative_path(relative)
        host_part = validated.split("/", 1)[0]
        if host_part != self._host_id:
            raise LedgerPathError(
                f"refusing to push a ledger segment for another host: {relative!r}"
            )
        self._ensure_contained(self._outbox_root, local_path, "outbox")
        content = _read_text_exact(local_path)
        _parse_outbox_events(content, validated)
        remote_path = self.remote_path(validated)

        self.backend.write_text_atomic(remote_path, content)
        if self.paths.verify_segments:
            self.backend.write_text_atomic(
                remote_path + ".sha256",
                _sha256_text(content) + "\n",
            )

        mirror_path = self.local_path(validated)
        ensure_private_dir(mirror_path.parent, mode=0o700, purpose="local mirror")
        os.replace(local_path, mirror_path)
        self._record_local_segment(
            validated,
            mirror_path,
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
        invalid: list[str] = []
        chunk_size = max(1, self.paths.segment_max_events)
        for start in range(0, len(events), chunk_size):
            chunk = events[start : start + chunk_size]
            name = new_segment_name()
            relative = validate_ledger_relative_path(
                posixpath.join(self._host_id, name)
            )

            outbox_path = self.outbox_path(name)
            ensure_private_dir(outbox_path.parent, mode=0o700, purpose="outbox")
            content = "\n".join(event.to_json() for event in chunk) + "\n"
            try:
                _parse_outbox_events(content, relative)
            except ValueError as exc:
                logger.error(
                    "Refusing to write invalid serialized ledger segment %s: %s",
                    relative,
                    exc,
                )
                invalid.append(relative)
                continue
            self._write_outbox_segment(outbox_path, content)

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

        if failed or invalid:
            reasons: list[str] = []
            if invalid:
                reasons.append("以下账本段序列化校验失败: " + ", ".join(invalid))
            if failed:
                reasons.append(
                    "以下账本段推送失败，已保留在 outbox: " + ", ".join(failed)
                )
            raise LedgerPushError("; ".join(reasons))
        return pushed

    def flush_outbox(self) -> int:
        """
        重试推送上次遗留的 outbox 段

        Returns:
            成功推送的段数量
        """
        host_outbox = self._outbox_root / self._host_id
        if host_outbox.is_symlink():
            logger.error("Refusing to flush outbox: host directory is a symlink")
            return 0
        try:
            self._ensure_contained(self._outbox_root, host_outbox, "outbox")
        except LedgerPathError as exc:
            logger.error("Refusing to flush outbox: %s", exc)
            return 0
        if not host_outbox.exists():
            return 0
        if not host_outbox.is_dir():
            logger.error("Refusing to flush outbox: host path is not a directory")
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
            if segment.is_symlink() or not segment.is_file():
                logger.error(
                    "Refusing to flush outbox segment %s: not a regular file",
                    relative,
                )
                continue
            try:
                self._ensure_contained(self._outbox_root, segment, "outbox")
            except LedgerPathError as exc:
                logger.error("Refusing to flush outbox segment %s: %s", relative, exc)
                continue
            try:
                content = _read_text_exact(segment)
            except (OSError, UnicodeError) as exc:
                logger.error(
                    "Failed to read outbox segment %s (kept for retry): %s",
                    relative,
                    exc,
                )
                continue
            try:
                events = _parse_outbox_events(content, relative)
            except ValueError as exc:
                logger.error(
                    "Refusing to push invalid or truncated outbox segment %s "
                    "(kept for retry): %s",
                    relative,
                    exc,
                )
                continue
            try:
                self.store.apply_events(events)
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
