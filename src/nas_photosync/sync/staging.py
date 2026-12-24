"""
本地暂存与内联哈希阶段

候选照片复制到本地 SSD 时同时计算 SHA-256，取代“先在卡上算哈希、再复制
一遍”的两遍读取流程：每张候选照片只从源卡完整读取一次，复制阶段得到的
哈希直接用于已处理过滤、内容去重、清单记录和上传校验。

已处理或重复内容的照片在哈希后立即丢弃 ``.part``，不做 ``fsync``、不做
读回校验，避免为不会上传的数据付出落盘成本。
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from nas_photosync.core.events import utc_now_iso
from nas_photosync.core.photo import PhotoFile
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.ledger.client import LedgerClient
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.media.scanner import PhotoScanner
from nas_photosync.media.timezone import CaptureTimeResolver
from nas_photosync.platforms.feedback import Feedback
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.storage.journal import UploadJournal
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.storage.manifest import ManifestStore
from nas_photosync.sync.batch import BatchStats, _process_batch
from nas_photosync.sync.cache import (
    CachedPhoto,
    CacheSpaceError,
    LocalCache,
    SourceChangedError,
    StagedPhoto,
)
from nas_photosync.sync.fastskip import FastSkipPlan
from nas_photosync.sync.manifest_sync import (
    begin_manifest_pass,
    finish_manifest_pass,
    record_hashed_photos,
)
from nas_photosync.sync.outcome import no_new_photos_result, upload_result
from nas_photosync.sync.upload import _cleanup_previous_uploads
from nas_photosync.target.uploader import UploadEngine

logger = logging.getLogger(__name__)

# 每暂存多少张照片输出一次进度日志
STAGING_PROGRESS_INTERVAL = 100


@dataclass(frozen=True)
class StagingDeps:
    """暂存与上传阶段依赖

    本地缓存对象由本模块按 ``performance`` 配置创建，调用方只需提供已经
    装配好的上传、账本与清单依赖。
    """

    uploader: UploadEngine
    renamer: PhotoRenamer
    resolver: CaptureTimeResolver
    store: LedgerStore
    ledger: LedgerClient
    host_id: str
    scanner: PhotoScanner
    feedback: Feedback
    manifest: ManifestStore | None
    journal_dir: Path | None
    performance: dict[str, Any]


def stage_and_upload(
    candidates: list[PhotoFile],
    *,
    deps: StagingDeps,
    plan: FastSkipPlan,
    card: CardIdentity,
    mount_point: Path,
    processed: set[str],
    full_hash_effective: bool,
    detected_mount: Path | None,
    udev_mode: bool,
    before_upload: Callable[[], SyncResult | None],
    record_manifest_hashes: bool = True,
) -> SyncResult:
    """
    暂存候选照片、内联计算哈希并上传新照片

    流程按批次执行：每张照片复制并内联计算哈希后立即过滤，已处理或重复
    内容直接删除 ``.part``；只有要上传的照片落盘校验，随后按批次读 EXIF、
    上传并更新清单。批次大小由缓存上限决定，峰值占用约等于一批新照片。

    Args:
        candidates: 快速跳过判定为需要计算哈希的照片
        deps: 上传、账本与清单依赖
        plan: 快速跳过计划，用于写入 trusted 清单条目
        card: 卡片标识
        mount_point: 当前挂载点
        processed: 账本中已处理的内容哈希集合
        full_hash_effective: 本轮是否按全量哈希处理
        detected_mount: 已识别的挂载点，用于结果对象
        udev_mode: 是否由 udev 触发（无新照片时不响铃）
        before_upload: 每批上传前的检查回调，返回非空结果时中止
        record_manifest_hashes: 是否把本轮暂存哈希写入清单并标记已验证；
            本地账本缓存权限异常时为 ``False``，避免不可信结果持久化

    Returns:
        结构化同步结果
    """
    now = utc_now_iso()
    try:
        begin_manifest_pass(
            deps.manifest,
            card=card,
            mount_point=mount_point,
            plan=plan,
            now=now,
        )
    except Exception as exc:  # noqa: BLE001 - 清单是缓存，不能阻塞同步
        _warn_manifest_failure(exc)

    cache = _build_cache(deps.performance)
    _prune_expired_sessions(cache, deps.performance)

    if not candidates:
        _finish_manifest(deps.manifest, card, now, full_hash_effective)
        return no_new_photos_result(
            udev_mode=udev_mode,
            feedback=deps.feedback,
            mount_point=detected_mount,
        )

    if not deps.uploader.test_connection():
        logger.error("Cannot reach the NAS")
        deps.feedback.play_failure()
        return SyncResult(
            status=SyncStatus.NAS_UNREACHABLE,
            message="Cannot reach the NAS",
            mount_point=detected_mount,
        )

    try:
        storage_info = cache.check_storage()
    except CacheSpaceError as exc:
        logger.error("Insufficient local cache space: %s", exc)
        deps.feedback.play_failure()
        return SyncResult(
            status=SyncStatus.LOCAL_CACHE_FULL,
            message="Not enough free space for the local cache",
            detail=str(exc),
            mount_point=detected_mount,
        )

    logger.info(
        "Cache directory: %s, free space: %.1fGB, cache limit: %.1fGB, device type: %s",
        cache.cache_dir,
        storage_info.available_gb,
        cache.get_effective_cache_size_gb(),
        "SSD" if storage_info.is_ssd else "HDD",
    )

    journal = (
        UploadJournal(deps.journal_dir, deps.host_id)
        if deps.journal_dir is not None
        else None
    )
    if journal is not None:
        _cleanup_previous_uploads(journal, deps.uploader)

    batches = cache.calculate_batches(candidates)
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "-" + uuid.uuid4().hex[:8]

    success_count = 0
    staging_failed = 0
    source_changed_count = 0
    upload_failed = 0
    verified_count = 0
    size_only_count = 0
    new_count = 0
    already_processed = 0
    duplicate_content = 0
    seen: set[str] = set()

    for batch_index, batch in enumerate(batches, 1):
        logger.info(
            "Batch %s/%s: staging %s candidate(s) (computing SHA-256 while copying)",
            batch_index,
            len(batches),
            len(batch),
        )
        cache.create_session(f"{run_id}-batch{batch_index:03d}")

        staged = _stage_and_commit_batch(
            cache,
            batch,
            processed=processed,
            seen=seen,
        )
        source_changed_count += staged.source_changed
        staging_failed += staged.failed
        already_processed += staged.already_processed
        duplicate_content += staged.duplicate
        new_count += len(staged.uploads)

        if record_manifest_hashes and (
            deps.manifest is None
            or getattr(deps.manifest, "trusted_permissions", True) is not False
        ):
            _record_hashes(deps.manifest, card, mount_point, staged.hashed, now)

        logger.info(
            "Batch %s/%s: %s new, %s already processed, %s duplicate content, "
            "%s source changed, %s failed",
            batch_index,
            len(batches),
            len(staged.uploads),
            staged.already_processed,
            staged.duplicate,
            staged.source_changed,
            staged.failed,
        )

        upload_stats = BatchStats(success=0, failed=0, verified=0, size_only=0)
        if staged.uploads:
            abort = before_upload()
            if abort is not None:
                logger.warning("Aborting upload: %s", abort.message)
                logger.info(
                    "Keeping cache directory (source card check failed): %s",
                    cache.session_dir,
                )
                return SyncResult(
                    status=abort.status,
                    uploaded=success_count,
                    failed=(upload_failed + staging_failed + source_changed_count),
                    verified=verified_count,
                    size_only=size_only_count,
                    message=abort.message,
                    detail=abort.detail,
                    mount_point=abort.mount_point or detected_mount,
                )

            local_photos = deps.scanner.read_exif_from_photos(staged.uploads)
            upload_stats = _process_batch(
                local_photos,
                deps.uploader,
                deps.renamer,
                deps.resolver,
                deps.store,
                deps.ledger,
                deps.host_id,
                journal=journal,
            )
            success_count += upload_stats.success
            upload_failed += upload_stats.failed
            verified_count += upload_stats.verified
            size_only_count += upload_stats.size_only

        _cleanup_batch(cache, deps.performance, staged, upload_stats)

    _finish_manifest(deps.manifest, card, now, full_hash_effective)

    logger.info(
        "Candidate summary: %s staged as new, %s already processed, "
        "%s duplicate content, %s source changed, %s staging failed",
        new_count,
        already_processed,
        duplicate_content,
        source_changed_count,
        staging_failed,
    )

    if (
        success_count == 0
        and staging_failed == 0
        and source_changed_count == 0
        and upload_failed == 0
    ):
        return no_new_photos_result(
            udev_mode=udev_mode,
            feedback=deps.feedback,
            mount_point=detected_mount,
        )

    return upload_result(
        success_count=success_count,
        fail_count=staging_failed + source_changed_count + upload_failed,
        verified_count=verified_count,
        size_only_count=size_only_count,
        source_changed_count=source_changed_count,
        verify_mode=deps.uploader.verify_mode,
        feedback=deps.feedback,
        mount_point=detected_mount,
    )


def _build_cache(performance: dict[str, Any]) -> LocalCache:
    """
    按配置创建本地缓存对象

    Args:
        performance: ``performance`` 配置字典

    Returns:
        本地缓存对象
    """
    return LocalCache(
        cache_dir=str(performance.get("cache_dir", "~/.cache/nas-photosync")),
        max_cache_size_gb=float(performance.get("max_cache_size_gb", 20.0)),
        min_free_gb=max(0.0, float(performance.get("cache_min_free_gb", 5))),
        check_ssd=True,
    )


def _prune_expired_sessions(cache: LocalCache, performance: dict[str, Any]) -> None:
    """
    启动时清理超过保留天数的旧缓存会话

    清理失败只记录警告，不影响本次同步；保留天数为 0 时关闭。

    Args:
        cache: 本地缓存
        performance: ``performance`` 配置字典
    """
    retention_days = max(0, int(performance.get("cache_retention_days", 7)))
    if retention_days <= 0:
        logger.debug("Cache retention is disabled")
        return

    try:
        cache.prune_expired_sessions(retention_days)
    except OSError as exc:
        logger.warning("Failed to prune expired cache sessions: %s", exc)


def _cleanup_on_success(performance: dict[str, Any]) -> bool:
    """
    是否在上传成功后清理本次暂存

    Args:
        performance: ``performance`` 配置字典

    Returns:
        是否清理
    """
    return bool(performance.get("cleanup_on_success", True))


def _cleanup_batch(
    cache: LocalCache,
    performance: dict[str, Any],
    staged: BatchStagingStats,
    upload_stats: BatchStats,
) -> None:
    """
    按校验结果决定是否清理本批暂存

    只有“全部上传成功且每个成功文件都通过 size/hash 校验”才删除暂存。
    失败、未校验（`upload.verify.mode: off`）或源卡变化时保留缓存并记录
    原因，便于排查、重试或由保留天数策略统一清理。

    Args:
        cache: 本地缓存
        performance: ``performance`` 配置字典
        staged: 本批暂存统计
        upload_stats: 本批上传统计；未上传时为全 0
    """
    if not _cleanup_on_success(performance):
        logger.info(
            "Keeping cache directory (cleanup_on_success is disabled): %s",
            cache.session_dir,
        )
        return

    reasons = _keep_cache_reasons(staged, upload_stats)
    if reasons:
        logger.info(
            "Keeping cache directory (%s): %s",
            "; ".join(reasons),
            cache.session_dir,
        )
        return

    cache.cleanup()


def _keep_cache_reasons(
    staged: BatchStagingStats,
    upload_stats: BatchStats,
) -> list[str]:
    """
    汇总本批不能清理缓存的原因

    Args:
        staged: 本批暂存统计
        upload_stats: 本批上传统计

    Returns:
        原因列表；为空表示可以安全清理
    """
    reasons: list[str] = []
    if staged.source_changed:
        reasons.append(f"{staged.source_changed} source file(s) changed")
    if staged.failed:
        reasons.append(f"{staged.failed} staging failure(s)")
    if upload_stats.failed:
        reasons.append(f"{upload_stats.failed} upload failure(s)")

    verified = upload_stats.verified + upload_stats.size_only
    unverified = upload_stats.success - verified
    if unverified:
        reasons.append(f"{unverified} unverified upload(s)")
    return reasons


@dataclass
class BatchStagingStats:
    """一批照片的暂存与过滤结果

    Attributes:
        hashed: 本轮真实计算过哈希的源照片（含已处理与重复内容）
        uploads: 需要上传的照片，指向本地暂存副本
        source_changed: 源文件在复制前/中变化的数量
        failed: 暂存或落盘校验失败的数量
        already_processed: 内容已在账本中的数量
        duplicate: 与本轮已有内容重复的数量
    """

    hashed: list[PhotoFile]
    uploads: list[PhotoFile]
    source_changed: int = 0
    failed: int = 0
    already_processed: int = 0
    duplicate: int = 0


def _stage_and_commit_batch(
    cache: LocalCache,
    batch: list[PhotoFile],
    *,
    processed: set[str],
    seen: set[str],
) -> BatchStagingStats:
    """
    逐张暂存、过滤并提交一批照片

    每张照片复制并算出哈希后立即决定去留：已处理或重复内容直接删除
    ``.part``，不落盘；需要上传的才走 commit。这样峰值占用只与真正要上传
    的照片有关，最坏情况（整卡都是已处理照片）也不会一次性堆满整批暂存。

    Args:
        cache: 本地缓存
        batch: 本批候选照片
        processed: 账本中已处理的内容哈希
        seen: 本轮已保留的内容哈希，跨批次去重

    Returns:
        :class:`BatchStagingStats`
    """
    stats = BatchStagingStats(hashed=[], uploads=[])
    total = len(batch)

    for index, photo in enumerate(batch, 1):
        staged: StagedPhoto | None = None
        try:
            staged = cache.stage_photo(photo)
        except SourceChangedError as exc:
            stats.source_changed += 1
            logger.warning(
                "Source file changed while staging; skipping %s: %s", photo.path, exc
            )
        except Exception as exc:  # noqa: BLE001 - 单张失败不能中断整批
            stats.failed += 1
            logger.error("Failed to stage photo %s: %s", photo.path, exc)

        if index % STAGING_PROGRESS_INTERVAL == 0 or index == total:
            logger.info("Staging progress: %s/%s", index, total)

        if staged is None:
            continue

        stats.hashed.append(photo)
        content_hash = staged.content_hash
        if content_hash in processed:
            cache.discard_staged(staged)
            stats.already_processed += 1
            continue
        if content_hash in seen:
            logger.info("Skipping duplicate photo content: %s", photo.filename)
            cache.discard_staged(staged)
            stats.duplicate += 1
            continue

        try:
            upload = _upload_photo(cache.commit_staged(staged))
        except Exception as exc:  # noqa: BLE001 - 单张失败不能中断整批
            stats.failed += 1
            logger.error("Failed to commit staged photo %s: %s", photo.path, exc)
            continue

        # 提交成功才记入去重集合：失败后相同内容仍有机会重试
        seen.add(content_hash)
        stats.uploads.append(upload)

    return stats


def _upload_photo(cached: CachedPhoto) -> PhotoFile:
    """
    把缓存照片转换为指向暂存文件的上传对象

    ``source_path`` 保留源卡路径，清单和 journal 用它识别原始文件。

    Args:
        cached: 缓存照片

    Returns:
        上传阶段使用的照片对象
    """
    return PhotoFile(
        path=cached.cached_path,
        filename=cached.filename,
        size=cached.size,
        modification_time=cached.modification_time,
        content_hash=cached.content_hash,
        capture_local=cached.capture_local,
        capture_utc=cached.capture_utc,
        gps_latitude=cached.gps_latitude,
        gps_longitude=cached.gps_longitude,
        gps_datetime=cached.gps_datetime,
        explicit_offset_minutes=cached.explicit_offset_minutes,
        camera_key=cached.camera_key,
        modification_time_ns=cached.modification_time_ns,
        source_path=cached.original_path,
        kind=cached.kind,
        time_source=cached.time_source,
    )


def _record_hashes(
    manifest: ManifestStore | None,
    card: CardIdentity,
    mount_point: Path,
    hashed: list[PhotoFile],
    now: str,
) -> None:
    """
    把本批真实计算过哈希的照片写入清单

    Args:
        manifest: 本地清单；``None`` 表示不可用
        card: 卡片标识
        mount_point: 当前挂载点
        hashed: 已计算哈希的源照片
        now: 本轮 UTC 时间
    """
    try:
        record_hashed_photos(
            manifest,
            card=card,
            mount_point=mount_point,
            photos=hashed,
            now=now,
        )
    except Exception as exc:  # noqa: BLE001 - 清单是缓存，不能阻塞同步
        _warn_manifest_failure(exc)


def _finish_manifest(
    manifest: ManifestStore | None,
    card: CardIdentity,
    now: str,
    full_hash: bool,
) -> None:
    """
    结束清单更新并标记初始化/全量哈希时间

    Args:
        manifest: 本地清单；``None`` 表示不可用
        card: 卡片标识
        now: 本轮 UTC 时间
        full_hash: 本轮是否按全量哈希处理
    """
    try:
        finish_manifest_pass(manifest, card=card, now=now, full_hash=full_hash)
    except Exception as exc:  # noqa: BLE001 - 清单是缓存，不能阻塞同步
        _warn_manifest_failure(exc)


def _warn_manifest_failure(exc: Exception) -> None:
    """
    记录清单写入失败的统一告警

    Args:
        exc: 捕获到的异常
    """
    logger.warning(
        "Failed to update the manifest; the next run will fall back to a full hash: %s",
        exc,
    )
