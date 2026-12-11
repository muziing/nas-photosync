"""
已知照片快速跳过分类器

本模块只负责“哪些照片可以跳过、哪些必须计算哈希”，不负责上传或写账本。
判定分三层：

- L0：本地卡片清单精确命中，不读取文件内容；
- L1：账本元数据 + EXIF 头匹配，只读文件头部；
- L2：调用方计算完整 SHA-256。

核心原则是“宁可多算哈希，不可少算哈希”。任何歧义、缺失或退化都回退 L2。
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from snapsync.media.scanner import PhotoFile
from snapsync.platforms.cardid import IS_WINDOWS, CardIdentity
from snapsync.storage.ledger_store import ProcessedMetadata
from snapsync.storage.manifest import ManifestEntry, ManifestStore

logger = logging.getLogger(__name__)

# 退化检测阈值：工程起点，后续可按真实数据调整
MTIME_DISTINCT_RATIO_MIN = 0.5
MTIME_TOP_RATIO_MAX = 0.25
EXIF_MISSING_RATIO_MAX = 0.10
EXIF_TOP_RATIO_MAX = 0.10
EXIF_MIN_SAMPLE = 50
SIZE_DISTINCT_RATIO_MIN = 0.5


@dataclass(frozen=True)
class FastSkipSettings:
    """快速跳过运行参数"""

    enabled: bool
    full_hash: bool
    verify_sample: int


@dataclass(frozen=True)
class TrustedMatch:
    """本次判定为已处理的照片"""

    photo: PhotoFile
    relpath: str
    content_hash: str
    source: str
    verified_ts: str | None


@dataclass(frozen=True)
class VerificationMatch:
    """需要滚动校验的照片"""

    photo: PhotoFile
    relpath: str
    expected_hash: str
    entry: ManifestEntry


@dataclass
class FastSkipPlan:
    """一次扫描的分类结果"""

    trusted: list[TrustedMatch] = field(default_factory=list)
    candidates: list[PhotoFile] = field(default_factory=list)
    verification: list[VerificationMatch] = field(default_factory=list)
    reasons: dict[str, int] = field(default_factory=dict)
    degraded: dict[str, str] = field(default_factory=dict)
    card_id: str | None = None
    card_reliable: bool = False
    manifest_initialized: bool = False

    @property
    def trusted_photos(self) -> list[PhotoFile]:
        """trusted 照片列表"""
        return [match.photo for match in self.trusted]

    def count_reason(self, reason: str) -> None:
        """增加一个原因计数"""
        self.reasons[reason] = self.reasons.get(reason, 0) + 1

    @classmethod
    def candidates_only(
        cls,
        photos: list[PhotoFile],
        *,
        reason: str,
        card: CardIdentity | None = None,
        manifest_initialized: bool = False,
    ) -> FastSkipPlan:
        """构造“全部走全量哈希”的结果"""
        plan = cls(
            candidates=list(photos),
            card_id=card.card_id if card is not None else None,
            card_reliable=card.reliable if card is not None else False,
            manifest_initialized=manifest_initialized,
        )
        plan.count_reason(reason)
        return plan


def normalize_relpath(path: Path, mount_point: Path) -> str:
    """
    把照片路径转换为相对卡根的 POSIX 路径

    Args:
        path: 照片绝对路径
        mount_point: SD 卡挂载点

    Returns:
        相对路径；Windows 下统一小写，避免大小写差异
    """
    try:
        relative = path.relative_to(mount_point)
    except ValueError:
        relative = Path(path.name)
    text = relative.as_posix()
    return text.lower() if IS_WINDOWS else text


def photo_mtime_ns(photo: PhotoFile) -> int:
    """获取照片纳秒级修改时间"""
    if photo.modification_time_ns is not None:
        return photo.modification_time_ns
    return int(photo.modification_time * 1_000_000_000)


def _parse_ledger_exif(value: str) -> datetime | None:
    """解析账本中的 EXIF 本地时间"""
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=None, microsecond=0)


def _parse_photo_exif(value: datetime) -> datetime:
    """把照片 EXIF 时间归一化为 naive、秒级"""
    return value.replace(tzinfo=None, microsecond=0)


def _is_default_exif(value: datetime) -> bool:
    """判断明显异常的默认 EXIF 时间"""
    return value.year < 2000


def _check_mtime_health(photos: list[PhotoFile]) -> tuple[bool, str]:
    """检查 mtime 是否具有区分度"""
    if len(photos) < 2:
        return True, "样本过少，跳过退化判断"

    values = Counter(photo_mtime_ns(photo) for photo in photos)
    distinct_ratio = len(values) / len(photos)
    top_ratio = max(values.values()) / len(photos)
    if distinct_ratio < MTIME_DISTINCT_RATIO_MIN:
        return False, (
            f"不同 mtime 比例 {distinct_ratio:.1%} < {MTIME_DISTINCT_RATIO_MIN:.0%}"
        )
    if top_ratio > MTIME_TOP_RATIO_MAX:
        return False, (f"单个 mtime 覆盖 {top_ratio:.1%} > {MTIME_TOP_RATIO_MAX:.0%}")
    return True, "ok"


def _check_size_health(photos: list[PhotoFile]) -> tuple[bool, str]:
    """检查文件大小是否具有区分度"""
    if len(photos) < 2:
        return True, "样本过少，跳过退化判断"

    values = Counter(photo.size for photo in photos)
    distinct_ratio = len(values) / len(photos)
    if distinct_ratio < SIZE_DISTINCT_RATIO_MIN:
        return False, (
            f"不同 size 比例 {distinct_ratio:.1%} < {SIZE_DISTINCT_RATIO_MIN:.0%}"
        )
    return True, "ok"


def _check_exif_health(
    card_hashes: set[str],
    processed_metadata: list[ProcessedMetadata],
) -> tuple[bool, str]:
    """检查本卡账本元数据中的 EXIF 时间是否具有区分度"""
    if not card_hashes:
        return False, "本卡没有可用账本元数据"

    values: list[str] = []
    missing = 0
    for item in processed_metadata:
        if item.content_hash not in card_hashes:
            continue
        if item.exif_time is None:
            missing += 1
        else:
            values.append(item.exif_time)

    total = len(values) + missing
    if total == 0:
        return False, "本卡没有可用 EXIF 元数据"

    missing_ratio = missing / total
    if missing_ratio > EXIF_MISSING_RATIO_MAX:
        return False, (
            f"EXIF 缺失比例 {missing_ratio:.1%} > {EXIF_MISSING_RATIO_MAX:.0%}"
        )

    if len(values) >= EXIF_MIN_SAMPLE:
        counts = Counter(values)
        top_ratio = max(counts.values()) / len(values)
        if top_ratio > EXIF_TOP_RATIO_MAX:
            return False, (
                f"单个 EXIF 时间覆盖 {top_ratio:.1%} > {EXIF_TOP_RATIO_MAX:.0%}"
            )

    for value in values:
        parsed = _parse_ledger_exif(value)
        if parsed is not None and _is_default_exif(parsed):
            return False, f"发现异常默认 EXIF 时间: {value}"

    return True, "ok"


def _build_metadata_index(
    processed_metadata: list[ProcessedMetadata],
) -> dict[tuple[str, int], list[ProcessedMetadata]]:
    """构建 (原文件名, 大小) → 账本记录 索引"""
    index: dict[tuple[str, int], list[ProcessedMetadata]] = defaultdict(list)
    for item in processed_metadata:
        index[(item.src_name, item.size)].append(item)
    return index


def classify_photos(
    photos: list[PhotoFile],
    *,
    mount_point: Path,
    card: CardIdentity,
    manifest: ManifestStore,
    processed_metadata: list[ProcessedMetadata],
    processed_hashes: set[str],
    settings: FastSkipSettings,
    exif_reader: Callable[[Path], datetime | None],
) -> FastSkipPlan:
    """
    按 L0/L1/L2 规则分类照片

    Args:
        photos: 已扫描照片列表
        mount_point: SD 卡挂载点
        card: 卡片标识
        manifest: 本地清单
        processed_metadata: 已处理照片元数据
        processed_hashes: 已处理内容哈希集合
        settings: 快速跳过参数
        exif_reader: 只读 EXIF 时间的函数

    Returns:
        :class:`FastSkipPlan`
    """
    if settings.full_hash:
        return FastSkipPlan.candidates_only(
            photos,
            reason="full_hash",
            card=card,
        )

    if not settings.enabled:
        return FastSkipPlan.candidates_only(
            photos,
            reason="disabled",
            card=card,
        )

    if card.card_id is None or not card.reliable:
        return FastSkipPlan.candidates_only(
            photos,
            reason="unreliable_card_id",
            card=card,
        )

    card_record = manifest.get_card(card.card_id)
    if card_record is None or not card_record.initialized:
        return FastSkipPlan.candidates_only(
            photos,
            reason="manifest_not_initialized",
            card=card,
        )

    entries = manifest.entries_for_card(card.card_id)
    card_hashes = {
        entry.content_hash
        for entry in entries.values()
        if entry.content_hash is not None
    }
    # 清单键在不同平台可能大小写不同（Windows 小写、Linux 原始），
    # 相机卡为 FAT/exFAT，同一路径只可能有一个文件，按 casefold 建索引。
    entries_by_key: dict[str, ManifestEntry] = {}
    ambiguous_keys: set[str] = set()
    for path, entry in entries.items():
        key = path.casefold()
        if key in entries_by_key:
            ambiguous_keys.add(key)
        else:
            entries_by_key[key] = entry

    mtime_ok, mtime_reason = _check_mtime_health(photos)
    size_ok, size_reason = _check_size_health(photos)
    exif_ok, exif_reason = _check_exif_health(card_hashes, processed_metadata)

    plan = FastSkipPlan(
        card_id=card.card_id,
        card_reliable=card.reliable,
        manifest_initialized=card_record.initialized,
    )
    plan.degraded["mtime"] = mtime_reason
    plan.degraded["size"] = size_reason
    plan.degraded["exif"] = exif_reason

    l0_enabled = mtime_ok
    l1_enabled = exif_ok and size_ok
    if not l0_enabled:
        plan.count_reason("mtime_degenerate")
    if not l1_enabled:
        plan.count_reason("exif_or_size_degenerate")

    metadata_index = _build_metadata_index(processed_metadata)
    basename_counts = Counter(photo.filename for photo in photos)
    # 大小写敏感的文件系统上可能存在仅大小写不同的两个路径；此时清单键会
    # 互相歧义，不能据此走 L0（相机卡的 FAT/exFAT 不会出现该情况）。
    relpath_keys = [
        normalize_relpath(photo.path, mount_point).casefold() for photo in photos
    ]
    ambiguous_paths = {key for key, count in Counter(relpath_keys).items() if count > 1}

    for photo in photos:
        relpath = normalize_relpath(photo.path, mount_point)

        if l0_enabled and relpath.casefold() in ambiguous_paths:
            plan.count_reason("case_ambiguous_path")
        elif l0_enabled:
            entry_key = relpath.casefold()
            l0_entry = (
                None if entry_key in ambiguous_keys else entries_by_key.get(entry_key)
            )
            if l0_entry is not None:
                if l0_entry.size == photo.size and l0_entry.mtime_ns == photo_mtime_ns(
                    photo
                ):
                    if (
                        l0_entry.content_hash is not None
                        and l0_entry.content_hash in processed_hashes
                    ):
                        plan.trusted.append(
                            TrustedMatch(
                                photo=photo,
                                relpath=relpath,
                                content_hash=l0_entry.content_hash,
                                source=l0_entry.source,
                                verified_ts=l0_entry.verified_ts,
                            )
                        )
                        plan.count_reason("l0")
                        continue
                    plan.count_reason("manifest_hash_not_processed")
                else:
                    plan.count_reason("manifest_changed")
            else:
                plan.count_reason("manifest_missing_entry")

        if l1_enabled:
            if basename_counts[photo.filename] != 1:
                plan.count_reason("duplicate_basename")
                plan.candidates.append(photo)
                continue

            matches = metadata_index.get((photo.filename, photo.size), [])
            matches = [
                item
                for item in matches
                if item.content_hash in card_hashes and item.exif_time is not None
            ]
            if len(matches) != 1:
                plan.count_reason(
                    "metadata_ambiguous" if len(matches) > 1 else "no_metadata"
                )
                plan.candidates.append(photo)
                continue

            matched = matches[0]
            photo_exif = exif_reader(photo.path)
            if photo_exif is None:
                plan.count_reason("exif_unreadable")
                plan.candidates.append(photo)
                continue

            photo_exif = _parse_photo_exif(photo_exif)
            ledger_exif = _parse_ledger_exif(matched.exif_time or "")
            if ledger_exif is None:
                plan.count_reason("ledger_exif_invalid")
                plan.candidates.append(photo)
                continue
            if _is_default_exif(photo_exif):
                plan.count_reason("exif_default")
                plan.candidates.append(photo)
                continue
            if photo_exif != ledger_exif:
                plan.count_reason("exif_mismatch")
                plan.candidates.append(photo)
                continue

            plan.trusted.append(
                TrustedMatch(
                    photo=photo,
                    relpath=relpath,
                    content_hash=matched.content_hash,
                    source="ledger_metadata",
                    verified_ts=None,
                )
            )
            plan.count_reason("l1")
            continue

        plan.candidates.append(photo)

    if settings.verify_sample > 0 and plan.trusted:
        trusted_relpaths = {match.relpath for match in plan.trusted}
        batch = manifest.select_verification_batch(
            card.card_id,
            settings.verify_sample,
            trusted_relpaths,
        )
        trusted_by_relpath = {match.relpath.casefold(): match for match in plan.trusted}
        for entry in batch:
            match = trusted_by_relpath.get(entry.relpath.casefold())
            if match is None or entry.content_hash is None:
                continue
            plan.verification.append(
                VerificationMatch(
                    photo=match.photo,
                    relpath=entry.relpath,
                    expected_hash=entry.content_hash,
                    entry=entry,
                )
            )

    return plan
