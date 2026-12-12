"""
快速跳过健康检查

检查 mtime、文件大小与账本 EXIF 元数据的区分度；任何退化都会关闭对应的
快速跳过层，回退到更保守的哈希计算。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime

from nas_photosync.core.photo import PhotoFile
from nas_photosync.storage.ledger_store import ProcessedMetadata
from nas_photosync.sync.fastskip_models import (
    EXIF_MIN_SAMPLE,
    EXIF_MISSING_RATIO_MAX,
    EXIF_TOP_RATIO_MAX,
    MTIME_DISTINCT_RATIO_MIN,
    MTIME_TOP_RATIO_MAX,
    SIZE_DISTINCT_RATIO_MIN,
    photo_mtime_ns,
)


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
