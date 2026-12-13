"""
滚动校验阶段

对快速跳过计划中的抽样照片重新计算哈希；一旦发现不一致，整卡回退到
全量哈希，避免错误信任清单。
"""

from __future__ import annotations

import logging

from nas_photosync.core.photo import PhotoFile
from nas_photosync.media.scanner import PhotoScanner
from nas_photosync.platforms.cardid import CardIdentity
from nas_photosync.storage.manifest import ManifestStore
from nas_photosync.sync.fastskip import FastSkipPlan

logger = logging.getLogger(__name__)


def verify_samples(
    plan: FastSkipPlan,
    card: CardIdentity,
    photos: list[PhotoFile],
    *,
    scanner: PhotoScanner,
    manifest: ManifestStore | None,
    force_full_hash: bool,
) -> tuple[FastSkipPlan, bool]:
    """
    执行滚动校验，必要时整卡回退全量哈希

    Args:
        plan: 快速跳过分类结果
        card: 卡片标识
        photos: 本次扫描到的全部照片
        scanner: 照片扫描器，用于计算抽样照片哈希
        manifest: 本地卡片清单；``None`` 表示不可用
        force_full_hash: 用户是否显式要求全量哈希

    Returns:
        ``(plan, full_hash_effective)``；校验失败时返回 candidates-only 计划
    """
    full_hash_effective = force_full_hash or not plan.trusted
    if not plan.verification:
        return plan, full_hash_effective

    logger.info("Spot-checking %s photos...", len(plan.verification))
    verification_photos = [match.photo for match in plan.verification]
    scanner.calculate_hashes(verification_photos)
    mismatches = [
        match
        for match in plan.verification
        if match.photo.content_hash != match.expected_hash
    ]
    if mismatches:
        logger.error(
            "Spot check found %s mismatches; falling back to a full hash for the card",
            len(mismatches),
        )
        for match in mismatches[:5]:
            logger.error(
                "  mismatch: %s expected %s got %s",
                match.relpath,
                match.expected_hash,
                match.photo.content_hash,
            )
        if manifest is not None and card.card_id is not None:
            try:
                manifest.mark_card_unverified(card.card_id)
            except Exception as exc:  # noqa: BLE001 - 清单失败不应阻塞同步
                logger.warning("Failed to mark the manifest as unverified: %s", exc)
        return (
            FastSkipPlan.candidates_only(
                photos,
                reason="verification_mismatch",
                card=card,
            ),
            True,
        )

    logger.info("Spot check passed")
    if manifest is not None and card.card_id is not None:
        for match in plan.verification:
            if not match.photo.content_hash:
                continue
            try:
                manifest.mark_verified(
                    card.card_id,
                    match.relpath,
                    match.photo.content_hash,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Failed to write verification state to the manifest: %s", exc
                )
    return plan, full_hash_effective
