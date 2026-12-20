"""
本地预览编排

实现 ``preview`` 命令的本地流程：解析挂载点、识别相机卡、扫描媒体、
只读读取本地账本缓存与卡片清单、执行 L0/L1 分类、生成目标路径预览。
整个过程不访问 NAS，不构建目标后端，不写入任何账本、清单或缓存数据，
也不触发声音、通知或外部钩子。
"""

from __future__ import annotations

import logging
import posixpath
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from nas_photosync.core.photo import PhotoFile
from nas_photosync.core.preview import (
    PREVIEW_WARNING_CACHE_MISSING,
    PREVIEW_WARNING_CACHE_UNREADABLE,
    PREVIEW_WARNING_ITEM_FAILED,
    PREVIEW_WARNING_MANIFEST_MISSING,
    PREVIEW_WARNING_MANIFEST_UNINITIALIZED,
    PREVIEW_WARNING_MANIFEST_UNREADABLE,
    PreviewItem,
    PreviewResult,
    PreviewStatus,
)
from nas_photosync.core.results import SyncStatus
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.media.scanner import PhotoScanner
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.source.detector import SDCardDetector
from nas_photosync.storage.ledger_store import LedgerStore, ProcessedMetadata
from nas_photosync.storage.manifest import ManifestStore
from nas_photosync.sync.discovery import resolve_card_identity, resolve_mount
from nas_photosync.sync.fastskip import (
    FastSkipPlan,
    FastSkipSettings,
    classify_photos,
)

logger = logging.getLogger(__name__)


class PreviewConfig(Protocol):
    """本地预览所需的最小配置视图

    预览不读取目标后端凭据或网络配置，只消费源卡发现、快速跳过、
    路径布局与目标逻辑根目录等本地字段。
    """

    @property
    def fast_skip_known(self) -> str:
        """快速跳过模式，``auto`` 表示启用"""
        ...

    @property
    def full_hash_interval_days(self) -> int:
        """全量哈希提醒间隔天数"""
        ...

    @property
    def verified_ttl_days(self) -> int:
        """可信清单条目最长有效天数；``0`` 表示不限制"""
        ...

    @property
    def source_card_id(self) -> str:
        """卡片标识读取策略"""
        ...

    @property
    def source_mount_point(self) -> str:
        """显式源挂载点"""
        ...

    @property
    def source_scan_roots(self) -> list[str]:
        """源扫描根目录"""
        ...

    @property
    def source_discovery(self) -> str:
        """源设备发现方式"""
        ...

    @property
    def include_videos(self) -> bool:
        """是否把视频纳入扫描与识别"""
        ...

    @property
    def photo_root(self) -> str:
        """目标端逻辑照片根目录"""
        ...

    @property
    def photo_layout(self) -> str:
        """照片目录布局"""
        ...


@dataclass(frozen=True)
class PreviewRequest:
    """一次本地预览请求"""

    device_name: str | None = None
    mount_point: Path | None = None
    policy: str | None = None
    full_hash: bool = False


@dataclass(frozen=True)
class PreviewDeps:
    """本地预览依赖

    组件由 :mod:`nas_photosync.app.runtime` 装配；这里不持有任何目标后端、
    账本客户端或上传器。
    """

    config: PreviewConfig
    detector: SDCardDetector
    scanner: PhotoScanner
    renamer: PhotoRenamer
    database_path: Path
    manifest_path: Path


def _preview_status_from_sync(status: SyncStatus) -> PreviewStatus:
    """
    把挂载点解析阶段的状态映射为预览状态

    Args:
        status: ``resolve_mount`` 返回的同步状态

    Returns:
        对应的预览状态；未知状态按错误处理
    """
    if status is SyncStatus.NOT_CAMERA_CARD:
        return PreviewStatus.NOT_CAMERA_CARD
    if status is SyncStatus.MOUNT_NOT_FOUND:
        return PreviewStatus.MOUNT_NOT_FOUND
    return PreviewStatus.ERROR


def _load_local_ledger(
    database_path: Path,
    warnings: list[str],
) -> tuple[bool, set[str], list[ProcessedMetadata]]:
    """
    只读加载本地账本缓存

    Args:
        database_path: 本地 SQLite 缓存路径
        warnings: 收集降级 warning code 的列表

    Returns:
        ``(缓存是否可用, 已处理哈希集合, 已处理元数据列表)``
    """
    if not database_path.exists():
        warnings.append(PREVIEW_WARNING_CACHE_MISSING)
        logger.warning("Local ledger cache not found: %s", database_path)
        return False, set(), []

    try:
        store = LedgerStore(database_path, read_only=True)
        try:
            processed_hashes = store.processed_hashes()
            processed_metadata = store.processed_metadata()
        finally:
            store.close()
    except Exception as exc:  # noqa: BLE001 - 本地缓存损坏必须降级，不能阻断预览
        warnings.append(PREVIEW_WARNING_CACHE_UNREADABLE)
        logger.warning("Local ledger cache is unreadable: %s", exc)
        return False, set(), []
    return True, processed_hashes, processed_metadata


def _load_local_manifest(
    manifest_path: Path,
    warnings: list[str],
) -> ManifestStore | None:
    """
    只读打开本地卡片清单

    Args:
        manifest_path: 本地清单 SQLite 路径
        warnings: 收集降级 warning code 的列表

    Returns:
        只读 :class:`ManifestStore`；缺失或不可读时返回 ``None``
    """
    if not manifest_path.exists():
        warnings.append(PREVIEW_WARNING_MANIFEST_MISSING)
        logger.info("Local card manifest not found: %s", manifest_path)
        return None
    try:
        return ManifestStore(manifest_path, read_only=True)
    except Exception as exc:  # noqa: BLE001 - 清单损坏时降级为无清单
        warnings.append(PREVIEW_WARNING_MANIFEST_UNREADABLE)
        logger.warning("Local card manifest is unreadable: %s", exc)
        return None


def _build_preview_items(
    plan: FastSkipPlan,
    *,
    scanner: PhotoScanner,
    renamer: PhotoRenamer,
    photo_root: str,
    warnings: list[str],
) -> list[PreviewItem]:
    """
    为候选照片生成目标路径预览

    读取 EXIF/容器时间，失败时回退 mtime；单项失败只跳过该条并记录
    warning，不影响整次预览。

    Args:
        plan: 快速跳过分类结果
        scanner: 媒体扫描器
        renamer: 照片重命名器
        photo_root: 目标照片根目录
        warnings: 收集降级 warning code 的列表

    Returns:
        成功生成目标路径的预览条目列表
    """
    items: list[PreviewItem] = []
    failed = False
    renamer.reset()
    try:
        for photo in plan.candidates:
            try:
                exif_time = scanner.read_exif_datetime(photo.path)
            except Exception as exc:  # noqa: BLE001 - EXIF 读取失败回退 mtime
                logger.debug(
                    "preview: failed to read EXIF for %s (%s)",
                    photo.path,
                    type(exc).__name__,
                )
                exif_time = None

            photo_time = (
                exif_time
                if exif_time is not None
                else datetime.fromtimestamp(photo.modification_time)
            )
            try:
                relative = renamer.rename_photo(photo.filename, photo_time)
            except Exception as exc:  # noqa: BLE001 - 单项失败不阻断整次预览
                logger.warning(
                    "preview: cannot generate target for %s: %s", photo.path, exc
                )
                failed = True
                continue
            items.append(
                PreviewItem(
                    source=photo.path,
                    target=posixpath.join(photo_root, relative),
                    size=photo.size,
                    relative_path=relative,
                )
            )
    finally:
        renamer.reset()
    if failed:
        warnings.append(PREVIEW_WARNING_ITEM_FAILED)
    return items


def _build_plan(
    deps: PreviewDeps,
    request: PreviewRequest,
    *,
    mount_point: Path,
    photos: list[PhotoFile],
    card: CardIdentity,
    manifest: ManifestStore | None,
    processed_hashes: set[str],
    processed_metadata: list[ProcessedMetadata],
    manifest_initialized: bool,
    warnings: list[str],
) -> FastSkipPlan:
    """
    根据本地状态生成快速跳过预览计划

    Args:
        deps: 预览依赖
        request: 预览请求
        mount_point: 卡片挂载点
        photos: 扫描到的媒体列表
        card: 卡片身份
        manifest: 只读清单或 ``None``
        processed_hashes: 本地已处理哈希集合
        processed_metadata: 本地已处理元数据
        manifest_initialized: 当前卡片清单是否已初始化
        warnings: 收集降级 warning code 的列表

    Returns:
        :class:`FastSkipPlan`
    """
    if manifest is not None and not manifest_initialized:
        warnings.append(PREVIEW_WARNING_MANIFEST_UNINITIALIZED)
        logger.info("Card manifest is not initialized; fast skip is degraded")

    settings = FastSkipSettings(
        enabled=deps.config.fast_skip_known == "auto",
        full_hash=request.full_hash,
        verify_sample=0,
        verified_ttl_days=deps.config.verified_ttl_days,
    )
    if manifest is None:
        return FastSkipPlan.candidates_only(
            photos,
            reason="manifest_unavailable",
            card=card,
        )
    return classify_photos(
        photos,
        mount_point=mount_point,
        card=card,
        manifest=manifest,
        processed_metadata=processed_metadata,
        processed_hashes=processed_hashes,
        settings=settings,
        exif_reader=deps.scanner.read_exif_datetime,
    )


def build_preview(deps: PreviewDeps, request: PreviewRequest) -> PreviewResult:
    """
    执行一次完全离线的本地预览

    Args:
        deps: 本地预览依赖
        request: 预览请求参数

    Returns:
        :class:`PreviewResult`；本地错误也会转换为结构化结果
    """
    warnings: list[str] = []
    layout = deps.config.photo_layout

    mount, early_result = resolve_mount(
        device_name=request.device_name,
        mount_point=request.mount_point,
        udev_mode=False,
        policy=request.policy,
        detector=deps.detector,
        feedback=None,
        udev_mount_retry_timeout=0.0,
        configured_mount_point=deps.config.source_mount_point,
        scan_roots=deps.config.source_scan_roots,
        discovery=deps.config.source_discovery,
        include_videos=deps.config.include_videos,
    )
    if early_result is not None:
        return PreviewResult(
            status=_preview_status_from_sync(early_result.status),
            mount_point=early_result.mount_point,
            device=early_result.device,
            layout=layout,
            detail=early_result.detail or early_result.message,
            warnings=tuple(warnings),
        )
    assert mount is not None

    try:
        photos = deps.scanner.scan_directory(mount)
    except Exception as exc:  # noqa: BLE001 - 扫描失败转为结构化错误
        logger.error("Preview scan failed: %s", exc)
        return PreviewResult(
            status=PreviewStatus.ERROR,
            mount_point=mount,
            layout=layout,
            detail=f"scan failed: {exc}",
            warnings=tuple(warnings),
        )
    if not photos:
        logger.info("No photos on the SD card")
        return PreviewResult(
            status=PreviewStatus.NO_PHOTOS,
            mount_point=mount,
            layout=layout,
            detail="No photos on the SD card",
            warnings=tuple(warnings),
        )

    cache_available, processed_hashes, processed_metadata = _load_local_ledger(
        deps.database_path,
        warnings,
    )
    manifest = _load_local_manifest(deps.manifest_path, warnings)
    manifest_initialized = False
    try:
        card = resolve_card_identity(
            mount,
            manifest=manifest,
            full_hash_interval_days=deps.config.full_hash_interval_days,
        )
        if manifest is not None and card.card_id is not None:
            record = manifest.get_card(card.card_id)
            manifest_initialized = record is not None and record.initialized
        plan = _build_plan(
            deps,
            request,
            mount_point=mount,
            photos=photos,
            card=card,
            manifest=manifest,
            processed_hashes=processed_hashes,
            processed_metadata=processed_metadata,
            manifest_initialized=manifest_initialized,
            warnings=warnings,
        )
        logger.info(
            "Offline preview: using local cache only (processed=%s, manifest=%s)",
            len(processed_hashes),
            "available" if manifest is not None else "unavailable",
        )
        logger.info(
            "Preview classification: trusted=%s (L0=%s, L1=%s), candidate=%s",
            len(plan.trusted),
            plan.reasons.get("l0", 0),
            plan.reasons.get("l1", 0),
            len(plan.candidates),
        )
        candidates = _build_preview_items(
            plan,
            scanner=deps.scanner,
            renamer=deps.renamer,
            photo_root=deps.config.photo_root,
            warnings=warnings,
        )
    finally:
        if manifest is not None:
            try:
                manifest.close()
            except Exception as exc:  # noqa: BLE001 - 关闭失败不掩盖主结果
                logger.warning("Failed to close the preview manifest: %s", exc)

    return PreviewResult(
        status=PreviewStatus.SUCCESS,
        mount_point=mount,
        card_id=card.card_id,
        card_identity_source=card.source,
        card_reliable=card.reliable,
        layout=layout,
        cache_available=cache_available,
        processed_hashes=len(processed_hashes),
        manifest_available=manifest is not None,
        manifest_initialized=manifest_initialized,
        total=len(photos),
        trusted=len(plan.trusted),
        candidate_count=len(plan.candidates),
        l0=plan.reasons.get("l0", 0),
        l1=plan.reasons.get("l1", 0),
        classification_reasons=tuple(sorted(plan.reasons.items())),
        candidates=tuple(candidates),
        warnings=tuple(warnings),
    )
