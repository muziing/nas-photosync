"""
已知照片快速跳过分类器

本模块只负责“哪些照片可以跳过、哪些必须计算哈希”，不负责上传或写账本。
判定分三层：

- L0：本地卡片清单精确命中，不读取文件内容；
- L1：账本元数据 + EXIF 头匹配，只读文件头部；
- L2：调用方计算完整 SHA-256。

核心原则是“宁可多算哈希，不可少算哈希”。任何歧义、缺失或退化都回退 L2。
健康检查负责识别 mtime、文件大小与账本 EXIF 元数据的区分度退化，退化时
关闭对应的快速跳过层。
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from nas_photosync.core.photo import PhotoFile
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.storage.ledger_store import ProcessedMetadata
from nas_photosync.storage.manifest import ManifestEntry, ManifestStore
from nas_photosync.sync.fastskip_models import (
    EXIF_MIN_SAMPLE,
    EXIF_MISSING_RATIO_MAX,
    EXIF_TOP_RATIO_MAX,
    MTIME_DISTINCT_RATIO_MIN,
    MTIME_TOP_RATIO_MAX,
    SIZE_DISTINCT_RATIO_MIN,
    FastSkipPlan,
    FastSkipSettings,
    TrustedMatch,
    VerificationMatch,
    normalize_relpath,
    photo_mtime_ns,
    verified_ts_problem,
)

logger = logging.getLogger(__name__)

# L0 条目 verified_ts 不可用时的统计原因
_VERIFIED_PROBLEM_REASONS = {
    "missing": "manifest_unverified",
    "invalid": "manifest_verified_invalid",
    "stale": "manifest_verified_stale",
}

__all__ = [
    "FastSkipPlan",
    "FastSkipSettings",
    "TrustedMatch",
    "VerificationMatch",
    "classify_photos",
    "normalize_relpath",
    "photo_mtime_ns",
]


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
        if item.captured_local is None:
            missing += 1
        else:
            values.append(item.captured_local)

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
    now: datetime | None = None,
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
        now: 当前时间，用于校验 verified 时间窗口；``None`` 使用系统时钟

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

    if getattr(manifest, "trusted_permissions", True) is False:
        return FastSkipPlan.candidates_only(
            photos,
            reason="manifest_permissions_untrusted",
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
                        problem = verified_ts_problem(
                            l0_entry.verified_ts,
                            ttl_days=settings.verified_ttl_days,
                            now=now,
                        )
                        if problem is None:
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
                        # 未被完整确认或已过期的条目不能走 L0，继续尝试 L1
                        plan.count_reason(_VERIFIED_PROBLEM_REASONS[problem])
                    else:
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
                if item.content_hash in card_hashes and item.captured_local is not None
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
            ledger_exif = _parse_ledger_exif(matched.captured_local or "")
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
