"""
同步计划与目标路径预览共享逻辑

集中提供快速跳过计划构建与候选照片目标路径解析，供同步流水线和本地预览
共用，避免两套流程在配置视图、降级原因、EXIF 回退与重命名失败处理上逐渐
产生行为差异。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Protocol

from nas_photosync.core.capture import candidate_from_photo
from nas_photosync.core.photo import PhotoFile
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.media.scanner import PhotoScanner
from nas_photosync.media.timezone import CaptureTimeResolver
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.storage.ledger_store import ProcessedMetadata
from nas_photosync.storage.manifest import ManifestStore
from nas_photosync.sync.fastskip import FastSkipPlan, FastSkipSettings, classify_photos

logger = logging.getLogger(__name__)


class FastSkipConfigView(Protocol):
    """快速跳过与源卡发现所需的公共配置视图

    同步流水线与本地预览只消费这些字段，用 Protocol 声明避免 ``sync``
    包反向依赖 ``app.config``。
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


def build_fast_skip_plan(
    *,
    photos: list[PhotoFile],
    mount_point: Path,
    card: CardIdentity,
    manifest: ManifestStore | None,
    processed_metadata: list[ProcessedMetadata],
    processed_hashes: set[str],
    config: FastSkipConfigView,
    full_hash: bool,
    verify_sample: int = 0,
    degraded_reason: str | None = None,
    exif_reader: Callable[[Path], datetime | None],
    now: datetime | None = None,
) -> FastSkipPlan:
    """
    根据配置与本地状态构建快速跳过计划

    降级优先级与既有流水线/预览行为一致：显式降级原因（例如账本缓存不可信）
    优先于清单不可用，二者都退化为全部候选走完整哈希。

    Args:
        photos: 扫描到的媒体列表
        mount_point: 卡片挂载点
        card: 卡片身份
        manifest: 清单存储；``None`` 表示不可用
        processed_metadata: 账本中已处理照片元数据
        processed_hashes: 账本中已处理内容哈希集合
        config: 最少配置视图
        full_hash: 是否强制全量哈希
        verify_sample: 滚动校验数量；预览传 ``0``
        degraded_reason: 显式降级原因；``None`` 表示无额外降级
        exif_reader: 只读 EXIF 时间函数
        now: 当前时间，供 TTL 判定使用；``None`` 使用系统时钟

    Returns:
        :class:`FastSkipPlan`
    """
    settings = FastSkipSettings(
        enabled=config.fast_skip_known == "auto",
        full_hash=full_hash,
        verify_sample=verify_sample,
        verified_ttl_days=config.verified_ttl_days,
    )
    if degraded_reason is not None:
        return FastSkipPlan.candidates_only(
            photos,
            reason=degraded_reason,
            card=card,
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
        exif_reader=exif_reader,
        now=now,
    )


def resolve_preview_targets(
    candidates: Sequence[PhotoFile],
    *,
    scanner: PhotoScanner,
    renamer: PhotoRenamer,
    log_prefix: str,
    rename_failure_message: str = "cannot preview target",
    resolver: CaptureTimeResolver | None = None,
) -> list[tuple[PhotoFile, str | None]]:
    """
    计算候选照片的目标相对路径

    EXIF 时间读取失败时回退文件 mtime；单个文件重命名失败只跳过该条并记录
    告警，不中断整次计划。调用前后均重置重命名器，避免跨卡片/跨请求状态污染。

    Args:
        candidates: 候选照片列表
        scanner: 照片扫描器（提供 EXIF 时间读取）
        renamer: 照片重命名器
        log_prefix: 日志前缀（``dry-run`` / ``preview``）
        rename_failure_message: 重命名失败告警中的动作描述
        resolver: 可选的拍摄时间解析器；提供时使用完整偏移解析结果命名

    Returns:
        与输入同序的 ``(照片, 相对目标路径或 None)`` 列表
    """
    results: list[tuple[PhotoFile, str | None]] = []
    renamer.reset()
    captures: dict[int, datetime] = {}
    if resolver is not None:
        try:
            scanner.read_exif_from_photos(list(candidates))
            resolved = resolver.resolve_batch(
                [candidate_from_photo(photo) for photo in candidates]
            )
            captures = {
                id(photo): capture.captured_local
                for photo, capture in zip(candidates, resolved, strict=True)
            }
        except Exception as exc:  # noqa: BLE001 - 预演解析失败退回单文件读取
            logger.debug(
                "%s: batch capture-time resolution failed (%s)",
                log_prefix,
                type(exc).__name__,
            )
            captures = {}
    try:
        for photo in candidates:
            if id(photo) in captures:
                photo_time = captures[id(photo)]
            else:
                try:
                    exif_time = scanner.read_exif_datetime(photo.path)
                except Exception as exc:  # noqa: BLE001 - EXIF 读取失败回退 mtime
                    logger.debug(
                        "%s: failed to read EXIF for %s (%s)",
                        log_prefix,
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
            except Exception as exc:  # noqa: BLE001 - 单项失败不阻断整次计划
                logger.warning(
                    "%s: %s for %s: %s",
                    log_prefix,
                    rename_failure_message,
                    photo.path,
                    exc,
                )
                results.append((photo, None))
                continue
            results.append((photo, relative))
    finally:
        renamer.reset()
    return results
