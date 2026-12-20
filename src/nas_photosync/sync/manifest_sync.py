"""
清单写入策略

负责把一次扫描的结果转换为本地卡片清单更新：卡片记录、trusted 条目、
真实哈希条目以及全量哈希/初始化时间。
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nas_photosync.core.photo import PhotoFile
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.storage.manifest import CardRecord, ManifestEntry, ManifestStore
from nas_photosync.sync.fastskip import (
    FastSkipPlan,
    TrustedMatch,
    normalize_relpath,
    photo_mtime_ns,
)

logger = logging.getLogger(__name__)


def _open_manifest(
    manifest_path: Path,
    *,
    create: bool = True,
) -> ManifestStore | None:
    """
    打开本地卡片清单

    清单不可用时只记录错误并返回 ``None``，调用方自动退回全量哈希。

    Args:
        manifest_path: 清单数据库路径
        create: 为 ``False`` 时，清单不存在则不创建（供 dry-run 使用）

    Returns:
        :class:`ManifestStore` 或 ``None``
    """
    if not create and not manifest_path.exists():
        logger.info("dry-run: no manifest; classifying as an unknown card")
        return None

    try:
        return ManifestStore(manifest_path)
    except Exception as exc:  # noqa: BLE001 - 清单损坏/权限问题不应阻塞同步
        logger.error(
            "Failed to initialise the manifest; falling back to a full "
            "hash this run: %s",
            exc,
        )
        return None


def _is_full_hash_overdue(last_ts: str | None, days: int) -> bool:
    """
    判断是否超过全量哈希提醒间隔

    Args:
        last_ts: 最近一次全量哈希的 UTC ISO 时间；``None`` 表示从未全量
        days: 提醒间隔天数；``0`` 表示关闭

    Returns:
        是否应该提醒用户运行 ``--full-hash``
    """
    if days <= 0:
        return False
    if not last_ts:
        return True
    try:
        last = datetime.fromisoformat(last_ts.replace("Z", "+00:00"))
    except ValueError:
        return False
    if last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    return datetime.now(UTC) - last > timedelta(days=days)


def _card_capacity_mismatch(
    record: CardRecord,
    card: CardIdentity,
) -> bool:
    """
    判断同一卡片标识是否出现明显容量差异

    用于识别克隆卡或异常卡：UUID 相同但容量明显不同，不能信任旧清单。

    Args:
        record: 清单中的卡片记录
        card: 本次识别到的卡片

    Returns:
        是否应视为克隆/异常卡
    """
    if record.total_bytes is None or card.total_bytes is None:
        return False
    difference = abs(record.total_bytes - card.total_bytes)
    tolerance = max(1, int(record.total_bytes * 0.01))
    return difference > tolerance


def _manifest_is_trusted(manifest: ManifestStore) -> bool:
    """
    判断清单当前是否值得信任

    Args:
        manifest: 本地清单存储

    Returns:
        ``False`` 表示权限/属主/schema 异常刚刚隔离过，不得写入可信状态
    """
    return getattr(manifest, "trusted_permissions", True) is not False


def _ensure_card_record(
    manifest: ManifestStore,
    card: CardIdentity,
    now: str,
) -> None:
    """确保卡片记录存在并刷新最近出现时间"""
    if not card.reliable or card.card_id is None:
        return

    existing = manifest.get_card(card.card_id)
    if existing is None:
        manifest.upsert_card(
            CardRecord(
                card_id=card.card_id,
                identity_source=card.source,
                reliable=True,
                label=card.label,
                total_bytes=card.total_bytes,
                initialized=False,
                first_seen_ts=now,
                last_seen_ts=now,
            )
        )
        return

    manifest.upsert_card(
        replace(
            existing,
            identity_source=card.source,
            reliable=True,
            label=card.label or existing.label,
            total_bytes=card.total_bytes or existing.total_bytes,
            last_seen_ts=now,
        )
    )


def _upsert_manifest_entry(
    manifest: ManifestStore,
    *,
    card: CardIdentity,
    mount_point: Path,
    photo: PhotoFile,
    content_hash: str,
    source: str,
    verified_ts: str | None,
    now: str,
) -> None:
    """写入一条清单记录"""
    if card.card_id is None:
        return

    original_path = photo.source_path or photo.path
    relpath = normalize_relpath(original_path, mount_point)
    existing = manifest.get_entry(card.card_id, relpath)
    first_seen = existing.first_seen_ts if existing is not None else now

    # L1 是元数据推断，必须清除旧验证时间；其他来源则保留更新的验证时间，
    # 避免本轮滚动校验刚写入的 verified_ts 被 trusted 更新覆盖。
    clear_verification = source == "ledger_metadata"
    if clear_verification:
        effective_verified = None
    elif (
        existing is not None
        and existing.verified_ts is not None
        and (verified_ts is None or existing.verified_ts > verified_ts)
    ):
        effective_verified = existing.verified_ts
    else:
        effective_verified = verified_ts

    manifest.upsert_entry(
        ManifestEntry(
            card_id=card.card_id,
            relpath=relpath,
            size=photo.size,
            mtime_ns=photo_mtime_ns(photo),
            content_hash=content_hash,
            source=source,
            verified_ts=effective_verified,
            first_seen_ts=first_seen,
            last_seen_ts=now,
        )
    )


def _update_manifest_trusted(
    manifest: ManifestStore,
    *,
    card: CardIdentity,
    mount_point: Path,
    trusted: list[TrustedMatch],
    now: str,
) -> None:
    """更新 trusted 照片的清单记录"""
    for match in trusted:
        _upsert_manifest_entry(
            manifest,
            card=card,
            mount_point=mount_point,
            photo=match.photo,
            content_hash=match.content_hash,
            source=match.source,
            verified_ts=match.verified_ts,
            now=now,
        )


def _update_manifest_hashed(
    manifest: ManifestStore,
    *,
    card: CardIdentity,
    mount_point: Path,
    photos: list[PhotoFile],
    now: str,
) -> None:
    """写入本次真实计算过哈希的照片"""
    for photo in photos:
        if not photo.content_hash:
            continue
        _upsert_manifest_entry(
            manifest,
            card=card,
            mount_point=mount_point,
            photo=photo,
            content_hash=photo.content_hash,
            source="full_hash",
            verified_ts=now,
            now=now,
        )


def begin_manifest_pass(
    manifest: ManifestStore | None,
    *,
    card: CardIdentity,
    mount_point: Path,
    plan: FastSkipPlan,
    now: str,
) -> None:
    """
    开始一轮清单更新：写入卡片记录与 trusted 条目

    这部分与候选照片哈希无关，可以在分批哈希/暂存之前执行一次。

    Args:
        manifest: 本地清单；``None`` 表示不可用
        card: 卡片标识
        mount_point: 当前挂载点
        plan: 快速跳过计划
        now: 本轮 UTC 时间
    """
    if manifest is None or not card.reliable or card.card_id is None:
        return
    if not _manifest_is_trusted(manifest):
        logger.warning(
            "Skipping manifest update: manifest is untrusted until recreated"
        )
        return

    _ensure_card_record(manifest, card, now)
    _update_manifest_trusted(
        manifest,
        card=card,
        mount_point=mount_point,
        trusted=plan.trusted,
        now=now,
    )


def record_hashed_photos(
    manifest: ManifestStore | None,
    *,
    card: CardIdentity,
    mount_point: Path,
    photos: list[PhotoFile],
    now: str,
) -> None:
    """
    写入本轮真实计算过哈希的照片

    分批暂存时每批调用一次，保证清单不必等全部批次结束才落盘。

    Args:
        manifest: 本地清单；``None`` 表示不可用
        card: 卡片标识
        mount_point: 当前挂载点
        photos: 已计算哈希的照片
        now: 本轮 UTC 时间
    """
    if manifest is None or not card.reliable or card.card_id is None:
        return
    if not _manifest_is_trusted(manifest):
        logger.warning("Skipping manifest hash update: manifest is untrusted")
        return

    _update_manifest_hashed(
        manifest,
        card=card,
        mount_point=mount_point,
        photos=photos,
        now=now,
    )


def finish_manifest_pass(
    manifest: ManifestStore | None,
    *,
    card: CardIdentity,
    now: str,
    full_hash: bool,
) -> None:
    """
    结束一轮清单更新：标记初始化与全量哈希时间

    Args:
        manifest: 本地清单；``None`` 表示不可用
        card: 卡片标识
        now: 本轮 UTC 时间
        full_hash: 本轮是否按全量哈希处理
    """
    if manifest is None or not card.reliable or card.card_id is None:
        return
    if not _manifest_is_trusted(manifest):
        return

    manifest.mark_initialized(card.card_id, now)
    if full_hash:
        manifest.mark_full_hash(card.card_id, now)


def _update_manifest_after_scan(
    manifest: ManifestStore | None,
    *,
    card: CardIdentity,
    mount_point: Path,
    plan: FastSkipPlan,
    hashed_photos: list[PhotoFile],
    now: str,
    full_hash: bool,
) -> None:
    """一次扫描结束后统一更新清单（直传模式使用）"""
    begin_manifest_pass(
        manifest,
        card=card,
        mount_point=mount_point,
        plan=plan,
        now=now,
    )
    record_hashed_photos(
        manifest,
        card=card,
        mount_point=mount_point,
        photos=hashed_photos,
        now=now,
    )
    finish_manifest_pass(manifest, card=card, now=now, full_hash=full_hash)
