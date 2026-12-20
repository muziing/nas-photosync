"""
相机卡只读备份核验

本模块实现 ``verify-card`` 的核心流程：扫描整张卡、计算或读取内容哈希、
逐文件对照账本与 NAS 位置，并生成结构化结论。它不写卡、不追加账本、不
上传、不卸载，也不修改清单业务字段。

依赖方向与 ``sync/`` 其他模块一致：只依赖 core、media、source、storage、
target 和 ledger，不依赖 app 或 cli。配置文件、日志和组件装配由 app 层
负责。
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nas_photosync.core.events import (
    EVENT_IGNORED,
    STATE_FORGOTTEN,
    STATE_PROCESSED,
)
from nas_photosync.core.filenames import validate_host_id
from nas_photosync.core.fsutil import open_regular_file
from nas_photosync.core.media import (
    HEIF_EXTENSIONS,
    JPG_EXTENSIONS,
    RAW_EXTENSIONS,
    extension_of,
)
from nas_photosync.core.photo import PhotoFile, photo_stat_mismatch
from nas_photosync.core.verify import (
    CardVerifyResult,
    FileState,
    FileVerdict,
    ManifestCounts,
    MediaCounts,
    RemoteCounts,
    SidecarCounts,
    VerifyCounts,
    VerifyMode,
    VerifyVerdict,
)
from nas_photosync.ledger.client import LedgerClient, LedgerPullError
from nas_photosync.media.scanner import CardScan, PhotoScanner
from nas_photosync.source.cardid import CardIdentity, identify_card
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.storage.manifest import ManifestStore
from nas_photosync.sync.fastskip_models import (
    normalize_relpath,
    photo_mtime_ns,
    verified_ts_problem,
)
from nas_photosync.target.contracts import RemoteFile, TargetBackend

logger = logging.getLogger(__name__)

# 阻止 safe 的文件状态
_BLOCKING_STATES = frozenset(
    {
        FileState.NOT_UPLOADED,
        FileState.FORGOTTEN,
        FileState.MISSING_ON_NAS,
        FileState.REMOTE_SIZE_MISMATCH,
        FileState.OUT_OF_SCOPE,
    }
)

# 只能给出 incomplete 的文件状态
_INCOMPLETE_STATES = frozenset(
    {
        FileState.UNREADABLE,
        FileState.CHANGED_DURING_SCAN,
        FileState.UNVERIFIED,
        FileState.PRESENCE_UNKNOWN,
        FileState.UNKNOWN,
    }
)


@dataclass(frozen=True)
class _Classified:
    """单个哈希的账本与远端判定结果"""

    state: FileState
    ledger_state: str | None = None
    ledger_event: str | None = None
    nas_names: tuple[str, ...] = ()
    detail: str = ""


def _media_counts(photos: list[PhotoFile]) -> MediaCounts:
    """
    统计同步范围内的媒体分类

    Args:
        photos: 同步范围媒体列表

    Returns:
        :class:`MediaCounts`
    """
    counts = MediaCounts(total=len(photos))
    for photo in photos:
        extension = extension_of(photo.filename)
        if photo.kind == "video":
            counts.video += 1
        elif extension in JPG_EXTENSIONS:
            counts.jpg += 1
        elif extension in RAW_EXTENSIONS:
            counts.raw += 1
        elif extension in HEIF_EXTENSIONS:
            counts.heif += 1
    return counts


def _hash_photo(photo: PhotoFile) -> tuple[str | None, str]:
    """
    读取文件内容并计算 SHA-256，同时检测文件是否在读取期间变化

    以 ``O_NOFOLLOW`` 打开源文件并通过 ``fstat`` 校验扫描快照与读取前后
    的 inode/大小/mtime，避免扫描后源路径被替换为符号链接或其他文件。

    Args:
        photo: 待哈希的媒体文件

    Returns:
        ``(哈希, 错误说明)``；成功时错误说明为空字符串
    """
    try:
        fd = open_regular_file(
            photo.path,
            os.O_RDONLY,
            enforce_mode=None,
            purpose="source photo",
        )
    except OSError as exc:
        return None, f"read error: {exc}"

    try:
        before = os.fstat(fd)
        if photo_stat_mismatch(photo, before) is not None:
            return None, "file changed during scan"
        digest = hashlib.sha256()
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
            after = os.fstat(handle.fileno())
    except OSError as exc:
        return None, f"read error: {exc}"
    finally:
        if fd >= 0:
            os.close(fd)

    if (
        after.st_size != before.st_size
        or after.st_mtime_ns != before.st_mtime_ns
        or after.st_ino != before.st_ino
        or after.st_dev != before.st_dev
    ):
        return None, "file changed during scan"
    return digest.hexdigest(), ""


class CardVerifier:
    """相机卡只读核验器"""

    def __init__(
        self,
        *,
        scanner: PhotoScanner,
        store: LedgerStore,
        backend: TargetBackend,
        ledger: LedgerClient | None,
        manifest: ManifestStore | None,
        photo_root: str,
        videos_enabled: bool,
        outbox_dir: Path | None,
        host_id: str,
        case_sensitive: bool,
        verified_ttl_days: int = 0,
    ) -> None:
        """
        初始化核验器

        Args:
            scanner: 媒体扫描器；应以 ``include_videos=True`` 构造
            store: 本地账本缓存
            backend: 目标端后端
            ledger: 账本客户端；离线模式传 ``None``
            manifest: 本地卡片清单；仅 quick 模式需要
            photo_root: NAS 照片根目录
            videos_enabled: 配置是否启用视频同步，用于告警
            outbox_dir: 本地 outbox 根目录
            host_id: 当前主机标识
            case_sensitive: 目标端路径是否大小写敏感
            verified_ttl_days: quick 模式信任的 ``verified_ts`` 最长有效天数；
                ``0`` 表示只要求存在合法时间戳而不限制时间窗口
        """
        self._scanner = scanner
        self._store = store
        self._backend = backend
        self._ledger = ledger
        self._manifest = manifest
        self._photo_root = photo_root
        self._videos_enabled = videos_enabled
        self._outbox_dir = outbox_dir
        self._host_id = validate_host_id(host_id) if host_id else ""
        self._case_sensitive = case_sensitive
        self._verified_ttl_days = max(0, verified_ttl_days)

        self._locations: dict[str, list[str]] = {}
        self._remote_by_name: dict[str, RemoteFile] | None = None
        self._remote_by_folded: dict[str, list[RemoteFile]] = {}
        self._remote_ambiguous: set[str] = set()
        self._remote_checked = False
        self._remote_counts = RemoteCounts()
        self._manifest_counts = ManifestCounts()
        self._size_unchecked = False

    def verify(
        self,
        mount_point: Path,
        card: CardIdentity,
        *,
        mode: VerifyMode,
        offline: bool,
        strict_ignored: bool,
    ) -> CardVerifyResult:
        """
        执行核验

        Args:
            mount_point: 卡片挂载点
            card: 核验开始时识别到的卡片身份
            mode: full 或 quick
            offline: 是否跳过 NAS 访问
            strict_ignored: 是否把 ignored 文件视为未备份

        Returns:
            :class:`CardVerifyResult`
        """
        warnings: list[str] = []
        cache_untrusted = getattr(self._store, "trusted_permissions", True) is False
        if cache_untrusted:
            warnings.append("ledger_cache_permissions_untrusted")
        outbox_pending = self._count_outbox()
        if outbox_pending:
            warnings.append("outbox_pending")

        try:
            scan = self._scanner.scan_card(mount_point)
        except Exception as exc:  # noqa: BLE001 - 扫描失败要转成结构化结果
            logger.error("Card scan failed: %s", exc)
            return self._make_result(
                verdict=VerifyVerdict.ERROR,
                mode=mode,
                mount_point=mount_point,
                card=card,
                offline=offline,
                strict_ignored=strict_ignored,
                verdicts=[],
                scan=CardScan(
                    photos=[],
                    out_of_scope=[],
                    sidecars=Counter(),
                    unknown_extensions=Counter(),
                    empty_media=[],
                ),
                warnings=warnings,
                detail=f"card scan failed: {exc}",
                outbox_pending=outbox_pending,
            )

        media = _media_counts(scan.photos)
        warnings.extend(self._scan_warnings(scan, media, mode, offline))

        if not offline:
            if self._ledger is None:
                return self._make_result(
                    verdict=VerifyVerdict.ERROR,
                    mode=mode,
                    mount_point=mount_point,
                    card=card,
                    offline=offline,
                    strict_ignored=strict_ignored,
                    verdicts=[],
                    scan=scan,
                    warnings=warnings,
                    detail="ledger client is unavailable",
                    outbox_pending=outbox_pending,
                )
            try:
                self._ledger.pull(strict=True, read_only=True)
                if cache_untrusted and mode == VerifyMode.FULL:
                    # 缓存打开时已清空并由严格拉取重建；完整模式可恢复信任
                    self._store.mark_strict_rebuild_complete()
            except LedgerPullError as exc:
                logger.error("Strict ledger pull failed: %s", exc)
                return self._make_result(
                    verdict=VerifyVerdict.INCOMPLETE,
                    mode=mode,
                    mount_point=mount_point,
                    card=card,
                    offline=offline,
                    strict_ignored=strict_ignored,
                    verdicts=[],
                    scan=scan,
                    warnings=warnings,
                    detail=f"ledger_incomplete: {exc}",
                    outbox_pending=outbox_pending,
                )
            except Exception as exc:  # noqa: BLE001 - 网络/主机密钥等
                logger.error("Ledger pull failed: %s", exc)
                return self._make_result(
                    verdict=VerifyVerdict.INCOMPLETE,
                    mode=mode,
                    mount_point=mount_point,
                    card=card,
                    offline=offline,
                    strict_ignored=strict_ignored,
                    verdicts=[],
                    scan=scan,
                    warnings=warnings,
                    detail=f"ledger pull failed: {exc}",
                    outbox_pending=outbox_pending,
                )

            try:
                remote_files = self._backend.list_files(self._photo_root)
            except Exception as exc:  # noqa: BLE001 - NAS 不可达/权限
                logger.error("Cannot list NAS photos: %s", exc)
                return self._make_result(
                    verdict=VerifyVerdict.INCOMPLETE,
                    mode=mode,
                    mount_point=mount_point,
                    card=card,
                    offline=offline,
                    strict_ignored=strict_ignored,
                    verdicts=[],
                    scan=scan,
                    warnings=warnings,
                    detail=f"nas_unreachable: {exc}",
                    outbox_pending=outbox_pending,
                )
            self._set_remote_files(remote_files)
            self._remote_checked = True
            self._remote_counts.checked = True
            warnings.append("remote_content_not_hashed")

        self._locations = self._build_locations()

        if mode == VerifyMode.QUICK:
            verdicts = self._quick_verdicts(
                scan.photos,
                mount_point,
                card,
                warnings,
                offline=offline,
            )
        else:
            verdicts = self._full_verdicts(
                scan.photos,
                mount_point,
                offline=offline,
            )
        verdicts.extend(self._out_of_scope_verdicts(scan.out_of_scope, mount_point))
        verdicts.extend(self._empty_verdicts(scan.empty_media, mount_point))

        source_changed = self._source_changed(mount_point, card)
        detail = ""
        if source_changed:
            detail = "source_changed: card identity or mount point changed"

        if self._size_unchecked:
            warnings.append("remote_size_not_checked")

        blocking = set(_BLOCKING_STATES)
        if strict_ignored:
            blocking.add(FileState.IGNORED)
        states = {item.state for item in verdicts}
        if states & blocking:
            verdict = VerifyVerdict.NOT_SAFE
        elif states & _INCOMPLETE_STATES or outbox_pending or source_changed:
            verdict = VerifyVerdict.INCOMPLETE
        elif mode == VerifyMode.FULL and not offline and self._remote_checked:
            verdict = VerifyVerdict.SAFE
        else:
            verdict = VerifyVerdict.LIKELY_SAFE

        return self._make_result(
            verdict=verdict,
            mode=mode,
            mount_point=mount_point,
            card=card,
            offline=offline,
            strict_ignored=strict_ignored,
            verdicts=verdicts,
            scan=scan,
            warnings=warnings,
            detail=detail,
            outbox_pending=outbox_pending,
        )

    def _scan_warnings(
        self,
        scan: CardScan,
        media: MediaCounts,
        mode: VerifyMode,
        offline: bool,
    ) -> list[str]:
        """
        根据扫描结果生成稳定警告代码

        Args:
            scan: 整卡扫描结果
            media: 同步范围媒体计数
            mode: 核验模式
            offline: 是否离线

        Returns:
            警告代码列表
        """
        warnings: list[str] = []
        if scan.sidecars:
            warnings.append("sidecars_present")
        if scan.unknown_extensions:
            warnings.append("unsupported_present")
        if not self._videos_enabled and media.video:
            warnings.append("videos_disabled_by_config")
        if scan.empty_media:
            warnings.append("empty_media_present")
        if mode == VerifyMode.QUICK:
            warnings.append("quick_mode_not_authoritative")
        if offline:
            warnings.append("offline_presence_not_checked")
        return warnings

    def _count_outbox(self) -> int:
        """
        统计当前主机未推送的 outbox 段数量

        Returns:
            ``.jsonl`` 段数量；目录不存在或不可读时为 0
        """
        if self._outbox_dir is None or not self._host_id:
            return 0
        directory = Path(self._outbox_dir) / self._host_id
        try:
            return sum(1 for path in directory.glob("*.jsonl") if path.is_file())
        except OSError:
            return 0

    def _set_remote_files(self, files: list[RemoteFile]) -> None:
        """
        建立远端文件索引

        Args:
            files: ``list_files`` 返回的文件列表
        """
        self._remote_by_name = {item.path: item for item in files}
        self._remote_by_folded = defaultdict(list)
        self._remote_ambiguous.clear()
        for item in files:
            self._remote_by_folded[item.path.casefold()].append(item)

    def _lookup_remote(self, name: str) -> RemoteFile | None:
        """
        查找账本位置对应的远端文件

        Args:
            name: 账本中的相对路径

        Returns:
            :class:`RemoteFile`；不存在或大小写歧义时返回 ``None``
        """
        if self._remote_by_name is None:
            return None
        if self._case_sensitive:
            return self._remote_by_name.get(name)

        matches = self._remote_by_folded.get(name.casefold(), [])
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            self._remote_ambiguous.add(name.casefold())
        return None

    def _build_locations(self) -> dict[str, list[str]]:
        """
        从账本缓存建立哈希到已知位置的索引

        Returns:
            哈希到相对路径列表的映射
        """
        locations: dict[str, list[str]] = defaultdict(list)
        for row in self._store.all_locations():
            content_hash = str(row.get("hash") or "")
            name = str(row.get("name") or "")
            if content_hash and name:
                locations[content_hash].append(name)
        return dict(locations)

    def _full_verdicts(
        self,
        photos: list[PhotoFile],
        mount_point: Path,
        *,
        offline: bool,
    ) -> list[FileVerdict]:
        """
        full 模式：逐文件计算完整 SHA-256 并判定

        Args:
            photos: 同步范围媒体
            mount_point: 卡片挂载点
            offline: 是否使用本地缓存判断存在性

        Returns:
            所有文件的判定结果
        """
        verdicts: list[FileVerdict] = []
        total = len(photos)
        for index, photo in enumerate(photos, 1):
            relpath = normalize_relpath(photo.path, mount_point)
            content_hash, detail = _hash_photo(photo)
            if content_hash is None:
                state = (
                    FileState.CHANGED_DURING_SCAN
                    if detail == "file changed during scan"
                    else FileState.UNREADABLE
                )
                classified = _Classified(state=state, detail=detail)
            else:
                classified = self._classify_hash(content_hash, offline=offline)
            verdicts.append(
                self._file_verdict(
                    relpath=relpath,
                    photo=photo,
                    content_hash=content_hash,
                    classified=classified,
                )
            )
            if index % 100 == 0 or index == total:
                logger.info("Hash progress: %s/%s", index, total)
        return verdicts

    def _quick_verdicts(
        self,
        photos: list[PhotoFile],
        mount_point: Path,
        card: CardIdentity,
        warnings: list[str],
        *,
        offline: bool,
    ) -> list[FileVerdict]:
        """
        quick 模式：只信任清单中曾完整校验且元数据未变的条目

        Args:
            photos: 同步范围媒体
            mount_point: 卡片挂载点
            card: 卡片身份
            warnings: 警告代码列表，就地追加
            offline: 是否使用本地缓存判断存在性

        Returns:
            所有文件的判定结果
        """
        self._manifest_counts.used = self._manifest is not None
        if getattr(self._store, "trusted_permissions", True) is False:
            warnings.append("ledger_cache_permissions_untrusted")
            self._manifest_counts.unverified = len(photos)
            return [self._unverified_verdict(photo, mount_point) for photo in photos]
        if self._manifest is None:
            warnings.append("manifest_missing")
            self._manifest_counts.unverified = len(photos)
            return [self._unverified_verdict(photo, mount_point) for photo in photos]

        if getattr(self._manifest, "trusted_permissions", True) is False:
            warnings.append("manifest_permissions_untrusted")
            self._manifest_counts.unverified = len(photos)
            return [self._unverified_verdict(photo, mount_point) for photo in photos]

        card_record = None
        manifest_ready = bool(card.card_id and card.reliable)
        if manifest_ready and card.card_id is not None:
            card_record = self._manifest.get_card(card.card_id)
            if card_record is None or not card_record.initialized:
                manifest_ready = False
            elif (
                card_record.total_bytes is not None
                and card.total_bytes is not None
                and abs(card_record.total_bytes - card.total_bytes)
                > max(1, int(card_record.total_bytes * 0.01))
            ):
                manifest_ready = False

        if not manifest_ready:
            warnings.append("manifest_unreliable")
            self._manifest_counts.unverified = len(photos)
            return [self._unverified_verdict(photo, mount_point) for photo in photos]

        assert self._manifest is not None
        assert card.card_id is not None
        verdicts: list[FileVerdict] = []
        for photo in photos:
            relpath = normalize_relpath(photo.path, mount_point)
            entry = self._manifest.get_entry(card.card_id, relpath)
            if (
                entry is None
                or entry.size != photo.size
                or entry.mtime_ns != photo_mtime_ns(photo)
                or not entry.content_hash
                or verified_ts_problem(
                    entry.verified_ts,
                    ttl_days=self._verified_ttl_days,
                )
                is not None
            ):
                self._manifest_counts.unverified += 1
                verdicts.append(self._unverified_verdict(photo, mount_point))
                continue

            self._manifest_counts.verified += 1
            classified = self._classify_hash(entry.content_hash, offline=offline)
            verdicts.append(
                self._file_verdict(
                    relpath=relpath,
                    photo=photo,
                    content_hash=entry.content_hash,
                    classified=classified,
                )
            )
        return verdicts

    def _unverified_verdict(self, photo: PhotoFile, mount_point: Path) -> FileVerdict:
        """
        构造 quick 模式的未验证文件结果

        Args:
            photo: 媒体文件
            mount_point: 卡片挂载点

        Returns:
            ``unverified`` 状态的文件判定
        """
        return FileVerdict(
            relpath=normalize_relpath(photo.path, mount_point),
            size=photo.size,
            kind=photo.kind,
            state=FileState.UNVERIFIED,
        )

    def _out_of_scope_verdicts(
        self,
        photos: list[PhotoFile],
        mount_point: Path,
    ) -> list[FileVerdict]:
        """
        构造同步范围外媒体的判定

        Args:
            photos: 超范围媒体列表
            mount_point: 卡片挂载点

        Returns:
            ``out_of_scope`` 状态的文件判定
        """
        return [
            FileVerdict(
                relpath=normalize_relpath(photo.path, mount_point),
                size=photo.size,
                kind=photo.kind,
                state=FileState.OUT_OF_SCOPE,
                detail="outside the sync scan scope",
            )
            for photo in photos
        ]

    def _empty_verdicts(
        self,
        photos: list[PhotoFile],
        mount_point: Path,
    ) -> list[FileVerdict]:
        """
        构造 0 字节媒体的判定

        Args:
            photos: 空媒体列表
            mount_point: 卡片挂载点

        Returns:
            ``empty`` 状态的文件判定
        """
        return [
            FileVerdict(
                relpath=normalize_relpath(photo.path, mount_point),
                size=0,
                kind=photo.kind,
                state=FileState.EMPTY,
                detail="zero-byte media file",
            )
            for photo in photos
        ]

    def _file_verdict(
        self,
        *,
        relpath: str,
        photo: PhotoFile,
        content_hash: str | None,
        classified: _Classified,
    ) -> FileVerdict:
        """
        组合单文件判定结果

        Args:
            relpath: 相对卡根路径
            photo: 媒体文件
            content_hash: 内容哈希；未读取时为 ``None``
            classified: 账本/远端判定

        Returns:
            :class:`FileVerdict`
        """
        return FileVerdict(
            relpath=relpath,
            size=photo.size,
            kind=photo.kind,
            state=classified.state,
            content_hash=content_hash,
            ledger_state=classified.ledger_state,
            ledger_event=classified.ledger_event,
            nas_names=classified.nas_names,
            detail=classified.detail,
        )

    def _classify_hash(self, content_hash: str, *, offline: bool) -> _Classified:
        """
        根据账本记录和远端位置判定一个内容哈希

        Args:
            content_hash: SHA-256
            offline: 是否使用本地缓存判断存在性

        Returns:
            :class:`_Classified`
        """
        record = self._store.get_photo(content_hash)
        if record is None:
            return _Classified(state=FileState.NOT_UPLOADED)

        ledger_state = str(record.get("state") or "")
        ledger_event = str(record.get("last_event") or "")
        names = tuple(self._locations.get(content_hash, ()))
        base: dict[str, Any] = {
            "ledger_state": ledger_state or None,
            "ledger_event": ledger_event or None,
            "nas_names": names,
        }

        if ledger_state == STATE_FORGOTTEN:
            return _Classified(state=FileState.FORGOTTEN, **base)
        if ledger_state != STATE_PROCESSED:
            return _Classified(
                state=FileState.UNKNOWN,
                detail=f"unknown ledger state: {ledger_state!r}",
                **base,
            )

        if offline:
            return self._classify_offline(record, names, base)
        return self._classify_online(record, names, base)

    def _classify_offline(
        self,
        record: dict[str, Any],
        names: tuple[str, ...],
        base: dict[str, Any],
    ) -> _Classified:
        """
        使用本地缓存判定一个已处理哈希

        Args:
            record: ``photos`` 表记录
            names: 已知位置
            base: 公共账本字段

        Returns:
            :class:`_Classified`
        """
        if not names:
            if record.get("last_event") == EVENT_IGNORED:
                return _Classified(state=FileState.IGNORED, **base)
            return _Classified(state=FileState.MISSING_ON_NAS, **base)

        present = record.get("present")
        if present == 1:
            self._size_unchecked = True
            return _Classified(state=FileState.BACKED_UP, **base)
        if present == 0:
            return _Classified(state=FileState.MISSING_ON_NAS, **base)
        return _Classified(state=FileState.PRESENCE_UNKNOWN, **base)

    def _classify_online(
        self,
        record: dict[str, Any],
        names: tuple[str, ...],
        base: dict[str, Any],
    ) -> _Classified:
        """
        使用 NAS 目录列表判定一个已处理哈希

        Args:
            record: ``photos`` 表记录
            names: 已知位置
            base: 公共账本字段

        Returns:
            :class:`_Classified`
        """
        if not names:
            if record.get("last_event") == EVENT_IGNORED:
                return _Classified(state=FileState.IGNORED, **base)
            return _Classified(state=FileState.MISSING_ON_NAS, **base)

        self._remote_ambiguous.clear()
        present_files = [
            remote
            for name in names
            if (remote := self._lookup_remote(name)) is not None
        ]
        if self._remote_ambiguous:
            return _Classified(
                state=FileState.UNKNOWN,
                detail="ambiguous case-insensitive remote paths",
                **base,
            )

        if not present_files:
            self._remote_counts.missing += 1
            return _Classified(state=FileState.MISSING_ON_NAS, **base)

        expected_size = record.get("size")
        if not isinstance(expected_size, int):
            self._size_unchecked = True
            self._remote_counts.present += 1
            return _Classified(state=FileState.BACKED_UP, **base)

        for remote in present_files:
            if remote.size == expected_size:
                self._remote_counts.present += 1
                return _Classified(state=FileState.BACKED_UP, **base)

        self._remote_counts.size_mismatch += 1
        return _Classified(
            state=FileState.REMOTE_SIZE_MISMATCH,
            detail="remote size differs from the ledger",
            **base,
        )

    def _source_changed(self, mount_point: Path, card: CardIdentity) -> bool:
        """
        复核卡是否仍在且身份未变化

        Args:
            mount_point: 卡片挂载点
            card: 开始时的卡片身份

        Returns:
            是否检测到源卡变化
        """
        try:
            if not mount_point.exists():
                return True
            current = identify_card(mount_point)
        except Exception as exc:  # noqa: BLE001 - 平台命令失败按变化处理
            logger.warning("Cannot re-identify the card: %s", exc)
            return True

        if card.card_id and current.card_id and card.card_id != current.card_id:
            return True
        return bool(
            card.total_bytes
            and current.total_bytes
            and card.total_bytes != current.total_bytes
        )

    def _make_result(
        self,
        *,
        verdict: VerifyVerdict,
        mode: VerifyMode,
        mount_point: Path,
        card: CardIdentity,
        offline: bool,
        strict_ignored: bool,
        verdicts: list[FileVerdict],
        scan: CardScan,
        warnings: list[str],
        detail: str,
        outbox_pending: int,
    ) -> CardVerifyResult:
        """
        汇总最终结果

        Args:
            verdict: 整体结论
            mode: 核验模式
            mount_point: 挂载点
            card: 卡片身份
            offline: 是否离线
            strict_ignored: 是否严格处理 ignored
            verdicts: 全部文件判定
            scan: 整卡扫描结果
            warnings: 警告代码
            detail: 技术细节
            outbox_pending: 未推送 outbox 段数量

        Returns:
            :class:`CardVerifyResult`
        """
        counts = VerifyCounts()
        issues: list[FileVerdict] = []
        for item in verdicts:
            counts.add(item.state)
            if item.state != FileState.BACKED_UP:
                issues.append(item)

        sidecars = SidecarCounts(
            total=sum(scan.sidecars.values()),
            extensions=dict(sorted(scan.sidecars.items())),
        )
        return CardVerifyResult(
            verdict=verdict,
            mode=mode,
            mount_point=mount_point,
            card_id=card.card_id,
            identity_source=card.source,
            card_reliable=card.reliable,
            remote_checked=self._remote_checked,
            offline=offline,
            strict_ignored=strict_ignored,
            counts=counts,
            media=_media_counts(scan.photos),
            remote=self._remote_counts,
            manifest=self._manifest_counts,
            sidecars=sidecars,
            outbox_pending=outbox_pending,
            warnings=tuple(dict.fromkeys(warnings)),
            issues=tuple(issues),
            detail=detail,
        )
