"""
同步流水线

负责单张相机卡的同步编排：挂载点解析、账本准备、相机卡识别、快速跳过、
哈希计算、清单更新和上传。组件由 :mod:`nas_photosync.app.runtime` 装配，
本模块不负责创建配置或初始化日志。
"""

from __future__ import annotations

import logging
import posixpath
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from nas_photosync.core.fsutil import ensure_private_dir
from nas_photosync.core.photo import PhotoFile
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.ledger.client import LedgerClient, LedgerPaths
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.media.scanner import PhotoScanner
from nas_photosync.media.timezone import TimezoneResolver
from nas_photosync.platforms.feedback import Feedback
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.source.detector import SDCardDetector
from nas_photosync.source.lifecycle import (
    _maybe_eject_card,
)
from nas_photosync.storage.ledger_store import LedgerStore, ProcessedMetadata
from nas_photosync.storage.manifest import ManifestStore
from nas_photosync.sync.discovery import resolve_card_identity, resolve_mount
from nas_photosync.sync.fastskip import FastSkipPlan, FastSkipSettings, classify_photos
from nas_photosync.sync.hashing import hash_candidates
from nas_photosync.sync.staging import StagingDeps, stage_and_upload
from nas_photosync.sync.upload import upload_direct
from nas_photosync.sync.verify import verify_samples
from nas_photosync.target import TargetBackend
from nas_photosync.target.uploader import (
    TARGET_UNWRITABLE,
    TARGET_WRITABLE,
    UploadEngine,
)

logger = logging.getLogger(__name__)

# udev 服务启动时等待挂载点就绪的最长时间
UDEV_MOUNT_RETRY_TIMEOUT = 10.0

# dry-run 逐项预览的最大输出条数，避免整卡日志刷屏
DRY_RUN_PREVIEW_LIMIT = 100

StoreFactory = Callable[[], LedgerStore]
LedgerFactory = Callable[[LedgerStore], LedgerClient]
ManifestFactory = Callable[[bool], ManifestStore | None]


@dataclass(frozen=True)
class SyncRequest:
    """一次同步请求的运行参数"""

    device_name: str | None = None
    mount_point: Path | None = None
    policy: str | None = None
    udev_mode: bool = False
    full_hash: bool = False
    verify_sample: int | None = None
    dry_run: bool = False


class PipelineConfig(Protocol):
    """
    同步流水线所需的配置视图

    流水线只读取少量字段；用 Protocol 声明消费方接口，避免 ``sync`` 包
    反向依赖 ``app.config``。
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
    def verify_sample(self) -> int:
        """默认滚动校验数量"""
        ...

    @property
    def verified_ttl_days(self) -> int:
        """可信清单条目最长有效天数；``0`` 表示不限制"""
        ...

    @property
    def performance(self) -> dict[str, Any]:
        """性能与缓存配置"""
        ...

    @property
    def eject_after_sync(self) -> str:
        """同步后卸载策略"""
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


class LifecycleEventSink(Protocol):
    """
    生命周期事件接收器

    ``sync`` 层不能导入 ``app`` 包，因此用该最小协议隔离外部命令钩子；
    实际实现由 :mod:`nas_photosync.app.hooks` 提供并在
    :mod:`nas_photosync.app.runtime` 注入。
    """

    def emit_started(self, *, mount_point: Path, device: str | None) -> None:
        """相机卡已识别且开始扫描前触发 ``started`` 事件"""
        ...


@dataclass(frozen=True)
class SyncDeps:
    """同步流水线依赖

    这些组件由 :mod:`nas_photosync.app.runtime` 统一装配；其中存储、账本和清单
    通过工厂延迟创建，保持 udev 非相机卡的快速退出行为。
    """

    config: PipelineConfig
    detector: SDCardDetector
    scanner: PhotoScanner
    uploader: UploadEngine
    feedback: Feedback
    renamer: PhotoRenamer
    resolver: TimezoneResolver
    backend: TargetBackend
    paths: LedgerPaths
    host_id: str
    store_factory: StoreFactory
    ledger_factory: LedgerFactory
    manifest_factory: ManifestFactory
    journal_dir: Path | None = None
    lifecycle_hooks: LifecycleEventSink | None = None


class SyncPipeline:
    """单张相机卡的同步流水线"""

    def __init__(self, deps: SyncDeps) -> None:
        """保存注入依赖并初始化每次运行的状态"""
        self.deps = deps
        self._request: SyncRequest | None = None
        self._detected_mount: Path | None = None
        self._store: LedgerStore | None = None
        self._ledger: LedgerClient | None = None
        self._manifest: ManifestStore | None = None
        self._processed: set[str] = set()
        self._processed_metadata: list[ProcessedMetadata] = []
        self._cache_untrusted = False

    def run(self, request: SyncRequest) -> SyncResult:
        """
        执行一次同步

        Args:
            request: 同步请求参数

        Returns:
            结构化同步结果；未预期异常也会转换为 ``SyncStatus.ERROR``
        """
        self._request = request
        self._cache_untrusted = False

        # 与原流程一致：即使未识别到相机卡，也会打开本地缓存并在结束时关闭。
        self._store = self.deps.store_factory()
        if self.deps.config.fast_skip_known == "auto" or request.full_hash:
            self._manifest = self.deps.manifest_factory(not request.dry_run)
        self._ledger = self.deps.ledger_factory(self._store)

        try:
            try:
                result = self._run(request)
            except Exception as exc:  # noqa: BLE001 - 未预期异常必须转为结构化结果
                logger.exception("Unexpected error during sync")
                self.deps.feedback.play_failure()
                result = SyncResult(
                    status=SyncStatus.ERROR,
                    message=str(exc),
                    detail=str(exc),
                    mount_point=self._detected_mount,
                )

            # 无论从哪个分支退出，只要已识别到相机卡就按策略卸载；在返回前
            # 完成卸载以便把结果标记为 ejected，供 runner 在结果事件之后触发
            # ejected 钩子。实际卸载与卸载通知时机保持不变。
            if self._detected_mount is not None and not request.dry_run:
                ejected = _maybe_eject_card(
                    self.deps.config.eject_after_sync,
                    self.deps.detector,
                    self._detected_mount,
                )
                if ejected:
                    result.ejected = True
                    self.deps.feedback.notify_ejected(self._detected_mount)
            return result
        finally:
            if self._manifest is not None:
                try:
                    self._manifest.close()
                except Exception as exc:  # noqa: BLE001 - 关闭失败不应掩盖主结果
                    logger.warning("Failed to close the manifest: %s", exc)
            if self._store is not None:
                self._store.close()

    def _run(self, request: SyncRequest) -> SyncResult:
        """按阶段执行同步流程"""
        mount, early_result = self._resolve_mount()
        if early_result is not None:
            return early_result
        assert mount is not None

        # 从这里开始视为已识别到相机卡，退出时统一按策略卸载
        self._detected_mount = mount
        self._emit_started_hook(mount)
        self.deps.feedback.notify_started(mount)

        logger.info("Scanning SD card photos...")
        photos = self.deps.scanner.scan_directory(mount)
        if not photos:
            logger.info("No photos on the SD card")
            return SyncResult(
                status=SyncStatus.NO_PHOTOS,
                message="No photos on the SD card",
                mount_point=self._detected_mount,
            )

        early_result = self._prepare_ledger()
        if early_result is not None:
            return early_result

        early_result = self._preflight_target()
        if early_result is not None:
            return early_result

        card = self._identify_card(mount)
        plan = self._build_plan(mount, card, photos)

        if request.dry_run:
            logger.info("dry-run: no hashing, no upload, no manifest writes")
            self._preview_dry_run(plan)
            if not request.udev_mode:
                self.deps.feedback.play_success()
            return SyncResult(
                status=SyncStatus.SUCCESS,
                message=(
                    f"dry-run: trusted={len(plan.trusted)}, "
                    f"candidate={len(plan.candidates)}"
                ),
                mount_point=self._detected_mount,
            )

        plan, full_hash_effective = self._verify_samples(plan, card, photos)
        use_local_cache = self._use_local_cache()
        if use_local_cache and not self._cache_can_hold_candidates(plan.candidates):
            logger.warning(
                "Local cache cannot hold the largest candidate; using direct upload "
                "for this run"
            )
            use_local_cache = False
        if use_local_cache:
            result = self._stage_and_upload(mount, card, plan, full_hash_effective)
        else:
            result = self._direct_upload(
                mount,
                card,
                plan,
                photos,
                full_hash_effective,
            )

        if not self._same_card_identity(card, self._identify_card(mount)):
            logger.warning(
                "Source card identity changed after upload; uploaded files were "
                "verified, but the card may have been removed or replaced"
            )
        return result

    def _emit_started_hook(self, mount: Path) -> None:
        """
        在扫描前触发 ``started`` 生命周期事件

        dry-run 不触发；未注入接收器时跳过；钩子异常只记录 WARNING，不
        影响同步结果、退出码、账本写入或卸载。

        Args:
            mount: 已识别相机卡的挂载点
        """
        if self._request is None or self._request.dry_run:
            return
        sink = self.deps.lifecycle_hooks
        if sink is None:
            return
        try:
            sink.emit_started(
                mount_point=mount,
                device=self._request.device_name,
            )
        except Exception as exc:  # noqa: BLE001 - 外部钩子不得影响同步
            logger.warning("Failed to emit started hook event: %s", exc)

    def _preview_dry_run(self, plan: FastSkipPlan) -> None:
        """
        输出候选照片的 source -> target 预览

        dry-run 只读取 EXIF 时间，不计算整文件哈希，也不访问 NAS。预览使用
        当前布局配置；EXIF 缺失时回退文件 mtime。

        Args:
            plan: 快速跳过计划，其中 ``candidates`` 是预计需要上传的照片
        """
        candidates = plan.candidates
        if not candidates:
            logger.info("dry-run: no new photos to preview")
            return

        self.deps.renamer.reset()
        directories: dict[str, int] = {}
        shown = 0
        for photo in candidates:
            try:
                exif_time = self.deps.scanner.read_exif_datetime(photo.path)
            except Exception as exc:  # noqa: BLE001 - 预览失败不能阻断诊断
                logger.debug(
                    "dry-run: failed to read EXIF for %s (%s)",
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
                relative = self.deps.renamer.rename_photo(photo.filename, photo_time)
            except Exception as exc:  # noqa: BLE001 - 单个文件异常不影响汇总
                logger.warning(
                    "dry-run: cannot preview target for %s: %s", photo.path, exc
                )
                continue

            directory = posixpath.dirname(relative) or "."
            directories[directory] = directories.get(directory, 0) + 1
            if shown < DRY_RUN_PREVIEW_LIMIT:
                target = posixpath.join(self.deps.uploader.remote_path, relative)
                logger.info("dry-run: %s -> %s", photo.path, target)
                shown += 1

        if len(candidates) > shown:
            logger.info(
                "dry-run: ... and %s more candidate(s) not shown",
                len(candidates) - shown,
            )
        summary = ", ".join(
            f"{name}: {count}" for name, count in sorted(directories.items())
        )
        logger.info(
            "dry-run: %s candidate(s), target directories: %s",
            len(candidates),
            summary,
        )
        self.deps.renamer.reset()

    def _resolve_mount(self) -> tuple[Path | None, SyncResult | None]:
        """解析设备名、显式挂载点或候选卷，并识别相机卡"""
        assert self._request is not None
        return resolve_mount(
            device_name=self._request.device_name,
            mount_point=self._request.mount_point,
            udev_mode=self._request.udev_mode,
            policy=self._request.policy,
            detector=self.deps.detector,
            feedback=self.deps.feedback,
            udev_mount_retry_timeout=UDEV_MOUNT_RETRY_TIMEOUT,
            configured_mount_point=self.deps.config.source_mount_point,
            scan_roots=self.deps.config.source_scan_roots,
            discovery=self.deps.config.source_discovery,
            include_videos=self.deps.config.include_videos,
        )

    def _prepare_ledger(self) -> SyncResult | None:
        """检查 NAS 主机密钥、推送 outbox、拉取账本并读取已处理集合"""
        assert self._store is not None and self._ledger is not None
        assert self._request is not None

        if not self.deps.backend.check_known_host():
            logger.error(
                "Target authentication is not trusted. For SSH, verify the NAS "
                "host key and add it to known_hosts first."
            )
            if self._request.dry_run:
                logger.info(
                    "For a local-only preview without NAS access, run: "
                    "nasphotosync preview"
                )
            self.deps.feedback.play_failure()
            return SyncResult(
                status=SyncStatus.HOST_KEY_MISSING,
                message="The NAS host key is missing from known_hosts",
                mount_point=self._detected_mount,
            )

        if not self._request.dry_run:
            pushed = self._ledger.flush_outbox()
            if pushed:
                logger.info("Retried pushing %s outbox segments", pushed)

        cache_untrusted = getattr(self._store, "trusted_permissions", True) is False
        self._cache_untrusted = cache_untrusted
        try:
            if cache_untrusted:
                # 缓存权限异常/带待重建标记时可能已被注入伪造 processed 行：
                # 先清空再严格从远端账本重建；仅重建成功才清除不可信标记。
                logger.warning(
                    "Ledger cache is untrusted; discarding the local cache and "
                    "rebuilding from the strict remote ledger"
                )
                self._store.clear_cache()
                fetched = self._ledger.pull(
                    strict=True,
                    read_only=self._request.dry_run,
                )
                self._store.mark_strict_rebuild_complete()
            else:
                fetched = self._ledger.pull(read_only=self._request.dry_run)
        except Exception as exc:
            logger.error("Ledger pull failed: %s", exc)
            if self._request.dry_run:
                logger.info(
                    "For a local-only preview without NAS access, run: "
                    "nasphotosync preview"
                )
            self.deps.feedback.play_failure()
            return SyncResult(
                status=SyncStatus.NAS_UNREACHABLE,
                message=f"Ledger pull failed: {exc}",
                detail=str(exc),
                mount_point=self._detected_mount,
            )
        if fetched:
            logger.info("Ledger sync complete: %s new segments", fetched)

        other_hosts = self._ledger.known_host_ids() - {self.deps.host_id}
        if other_hosts:
            logger.warning(
                "Multiple hosts share this ledger: %s, %s. Concurrent syncs of "
                "different cards may re-transfer duplicate content and append "
                "duplicate events; final files are never overwritten. No "
                "cross-host coordination is implemented.",
                self.deps.host_id,
                ", ".join(sorted(other_hosts)),
            )

        self._processed = self._store.processed_hashes()
        self._processed_metadata = self._store.processed_metadata()
        logger.info("Local ledger has processed %s hashes", len(self._processed))
        return None

    def _preflight_target(self) -> SyncResult | None:
        """
        检查目标后端能力与 NAS 目标目录是否可写

        先确认后端满足 ``transfer.require_atomic_rename``，再检查目录可写性。
        ``unknown`` 只记录警告并继续，避免受限 shell 或临时网络错误阻断
        同步；远端明确不可写时在哈希前失败，不按良性疾病跳过处理。

        Returns:
            ``None`` 表示可以继续；否则返回失败结果
        """
        if not self.deps.uploader.check_atomic_requirement():
            logger.error(
                "Refusing to upload: target backend does not support atomic "
                "no-overwrite placement required by transfer.require_atomic_rename"
            )
            self.deps.feedback.play_failure()
            return SyncResult(
                status=SyncStatus.TARGET_UNSUPPORTED,
                message="The NAS target does not support atomic no-overwrite placement",
                detail=(
                    "transfer.require_atomic_rename is true and the target backend "
                    "cannot place files atomically without overwriting"
                ),
                mount_point=self._detected_mount,
            )
        status = self.deps.uploader.check_target_writable()
        if status == TARGET_UNWRITABLE:
            logger.error(
                "NAS target directory is not writable: %s",
                self.deps.uploader.remote_path,
            )
            self.deps.feedback.play_failure()
            return SyncResult(
                status=SyncStatus.TARGET_UNWRITABLE,
                message="Cannot write to the NAS target directory",
                mount_point=self._detected_mount,
            )
        if status != TARGET_WRITABLE:
            logger.warning(
                "Could not determine whether the NAS target is writable: %s",
                self.deps.uploader.remote_path,
            )
        return None

    @staticmethod
    def _same_card_identity(previous: CardIdentity, current: CardIdentity) -> bool:
        """
        比较同步前后的卡片身份

        优先比较稳定卡标识；标识不可用时退化为容量和卷标比较。两者都无法
        判断时按未变化处理，避免在无法识别卡片的文件系统上误报。

        Args:
            previous: 同步开始时的卡片身份
            current: 再次识别得到的卡片身份

        Returns:
            ``True`` 表示卡片身份未变化
        """
        if previous.card_id:
            # 之前能读到稳定卡标识，现在读不到通常意味着卡被拔出或替换；
            # 按变化处理，宁可中止也不要在换卡后继续上传。
            return previous.card_id == current.card_id
        if previous.total_bytes is not None and current.total_bytes is not None:
            return (
                previous.total_bytes == current.total_bytes
                and previous.label == current.label
            )
        return True

    def _check_card_before_upload(
        self,
        mount_point: Path,
        card: CardIdentity,
    ) -> SyncResult | None:
        """
        上传前再次识别卡片，确认同步期间没有换卡

        Args:
            mount_point: 当前挂载点
            card: 同步开始时的卡片身份

        Returns:
            ``None`` 表示卡片未变化；否则返回 ``SOURCE_CHANGED``
        """
        current_card = self._identify_card(mount_point)
        if self._same_card_identity(card, current_card):
            return None
        logger.error(
            "Source card identity changed before upload: %s -> %s",
            card.card_id or "unknown",
            current_card.card_id or "unknown",
        )
        self.deps.feedback.play_failure()
        return SyncResult(
            status=SyncStatus.SOURCE_CHANGED,
            message="The source card changed during sync",
            mount_point=self._detected_mount,
        )

    def _identify_card(self, mount_point: Path) -> CardIdentity:
        """识别卡片并处理克隆卡/全量哈希提醒"""
        if self.deps.config.source_card_id == "off":
            return CardIdentity(
                card_id=None,
                source="disabled",
                reliable=False,
            )
        return resolve_card_identity(
            mount_point,
            manifest=self._manifest,
            full_hash_interval_days=self.deps.config.full_hash_interval_days,
        )

    def _build_plan(
        self,
        mount_point: Path,
        card: CardIdentity,
        photos: list[PhotoFile],
    ) -> FastSkipPlan:
        """根据清单和账本元数据生成快速跳过计划"""
        assert self._request is not None
        config = self.deps.config
        effective_verify_sample = (
            config.verify_sample
            if self._request.verify_sample is None
            else max(0, self._request.verify_sample)
        )
        settings = FastSkipSettings(
            enabled=config.fast_skip_known == "auto",
            full_hash=self._request.full_hash,
            verify_sample=effective_verify_sample,
            verified_ttl_days=config.verified_ttl_days,
        )
        if self._cache_untrusted or (
            getattr(self._store, "trusted_permissions", True) is False
        ):
            logger.warning(
                "Ledger cache is untrusted; fast skip is disabled for this run"
            )
            plan = FastSkipPlan.candidates_only(
                photos,
                reason="ledger_cache_permissions_untrusted",
                card=card,
            )
        elif self._manifest is None:
            plan = FastSkipPlan.candidates_only(
                photos,
                reason="manifest_unavailable",
                card=card,
            )
        else:
            plan = classify_photos(
                photos,
                mount_point=mount_point,
                card=card,
                manifest=self._manifest,
                processed_metadata=self._processed_metadata,
                processed_hashes=self._processed,
                settings=settings,
                exif_reader=self.deps.scanner.read_exif_datetime,
            )

        trusted_bytes = sum(match.photo.size for match in plan.trusted)
        total_bytes = sum(photo.size for photo in photos)
        logger.info(
            "Fast-skip classification: trusted=%s (L0=%s, L1=%s), "
            "candidate=%s, total %.2f GiB, about %.2f GiB of reads skipped",
            len(plan.trusted),
            plan.reasons.get("l0", 0),
            plan.reasons.get("l1", 0),
            len(plan.candidates),
            total_bytes / (1024**3),
            trusted_bytes / (1024**3),
        )
        if any(reason != "ok" for reason in plan.degraded.values()):
            logger.info(
                "Metadata health: mtime=%s, exif=%s, size=%s",
                plan.degraded.get("mtime", "ok"),
                plan.degraded.get("exif", "ok"),
                plan.degraded.get("size", "ok"),
            )
        if plan.reasons:
            logger.debug("Fast-skip reason statistics: %s", plan.reasons)

        return plan

    def _verify_samples(
        self,
        plan: FastSkipPlan,
        card: CardIdentity,
        photos: list[PhotoFile],
    ) -> tuple[FastSkipPlan, bool]:
        """执行滚动校验，必要时整卡回退全量哈希"""
        assert self._request is not None
        return verify_samples(
            plan,
            card,
            photos,
            scanner=self.deps.scanner,
            manifest=self._manifest,
            force_full_hash=self._request.full_hash,
        )

    def _use_local_cache(self) -> bool:
        """
        是否启用本地 staging

        启用时候选照片在复制到 SSD 时内联计算哈希，只读一遍源卡；禁用时
        走“卡上哈希 + 直传”。

        Returns:
            是否启用本地缓存
        """
        return bool(self.deps.config.performance.get("use_local_cache", True))

    def _cache_can_hold_candidates(self, candidates: list[PhotoFile]) -> bool:
        """
        判断本地缓存能否容纳最大的候选文件

        视频可能远大于照片；当单个文件超过有效缓存上限时，继续 staging
        会写满磁盘或在复制中途失败。此时由调用方自动切换到直传。

        Args:
            candidates: 需要哈希的候选媒体

        Returns:
            ``True`` 表示可以继续使用 staging
        """
        performance = self.deps.config.performance
        if not isinstance(performance, dict) or not candidates:
            return True
        cache_dir = Path(
            str(performance.get("cache_dir", "~/.cache/nas-photosync"))
        ).expanduser()
        try:
            ensure_private_dir(cache_dir, mode=0o700, purpose="cache")
            usage = shutil.disk_usage(cache_dir)
        except OSError as exc:
            logger.warning(
                "Cannot inspect cache space (%s); falling back to direct upload",
                exc,
            )
            return False

        try:
            max_cache_gb = float(performance.get("max_cache_size_gb", 20.0))
            min_free_gb = max(
                0.0,
                float(performance.get("cache_min_free_gb", 5.0)),
            )
        except (TypeError, ValueError):
            max_cache_gb = 20.0
            min_free_gb = 5.0

        available_gb = usage.free / (1024**3)
        usable_gb = min(max_cache_gb, available_gb - min_free_gb)
        if usable_gb <= 0:
            return False
        # 与 calculate_batches 的 90% 余量保持一致，避免单文件刚好超过批次上限
        limit_bytes = int(usable_gb * 1024**3 * 0.9)
        largest = max(photo.size for photo in candidates)
        if largest > limit_bytes:
            logger.warning(
                "Largest candidate is %.2f GiB but the usable cache is %.2f GiB; "
                "falling back to direct upload",
                largest / (1024**3),
                usable_gb,
            )
            return False
        return True

    def _stage_and_upload(
        self,
        mount_point: Path,
        card: CardIdentity,
        plan: FastSkipPlan,
        full_hash_effective: bool,
    ) -> SyncResult:
        """暂存候选照片、内联计算哈希并上传新照片"""
        assert self._request is not None
        assert self._store is not None and self._ledger is not None
        deps = StagingDeps(
            uploader=self.deps.uploader,
            renamer=self.deps.renamer,
            resolver=self.deps.resolver,
            store=self._store,
            ledger=self._ledger,
            host_id=self.deps.host_id,
            scanner=self.deps.scanner,
            feedback=self.deps.feedback,
            manifest=self._manifest,
            journal_dir=self.deps.journal_dir,
            performance=self.deps.config.performance,
        )
        return stage_and_upload(
            plan.candidates,
            deps=deps,
            plan=plan,
            card=card,
            mount_point=mount_point,
            processed=self._processed,
            full_hash_effective=full_hash_effective,
            detected_mount=self._detected_mount,
            udev_mode=self._request.udev_mode,
            before_upload=lambda: self._check_card_before_upload(mount_point, card),
            record_manifest_hashes=not (
                self._cache_untrusted
                or getattr(self._store, "trusted_permissions", True) is False
                or (
                    self._manifest is not None
                    and getattr(self._manifest, "trusted_permissions", True) is False
                )
            ),
        )

    def _direct_upload(
        self,
        mount_point: Path,
        card: CardIdentity,
        plan: FastSkipPlan,
        photos: list[PhotoFile],
        full_hash_effective: bool,
    ) -> SyncResult:
        """直传模式：先在卡上计算哈希，再上传新照片"""
        new_photos, early_result = self._hash_candidates(
            mount_point,
            card,
            plan,
            photos,
            full_hash_effective,
        )
        if early_result is not None:
            return early_result

        early_result = self._check_card_before_upload(mount_point, card)
        if early_result is not None:
            return early_result

        return self._upload(new_photos)

    def _hash_candidates(
        self,
        mount_point: Path,
        card: CardIdentity,
        plan: FastSkipPlan,
        photos: list[PhotoFile],
        full_hash_effective: bool,
    ) -> tuple[list[PhotoFile], SyncResult | None]:
        """计算候选照片哈希、去重并更新清单"""
        assert self._request is not None
        return hash_candidates(
            plan,
            photos,
            card=card,
            mount_point=mount_point,
            scanner=self.deps.scanner,
            manifest=self._manifest,
            processed=self._processed,
            udev_mode=self._request.udev_mode,
            feedback=self.deps.feedback,
            detected_mount=self._detected_mount,
            full_hash_effective=full_hash_effective,
            record_manifest_hashes=not (
                self._cache_untrusted
                or getattr(self._store, "trusted_permissions", True) is False
                or (
                    self._manifest is not None
                    and getattr(self._manifest, "trusted_permissions", True) is False
                )
            ),
        )

    def _upload(self, new_photos: list[PhotoFile]) -> SyncResult:
        """直传模式上传新照片并返回结构化结果"""
        assert self._store is not None and self._ledger is not None
        return upload_direct(
            new_photos,
            uploader=self.deps.uploader,
            renamer=self.deps.renamer,
            resolver=self.deps.resolver,
            store=self._store,
            ledger=self._ledger,
            host_id=self.deps.host_id,
            scanner=self.deps.scanner,
            feedback=self.deps.feedback,
            detected_mount=self._detected_mount,
            journal_dir=self.deps.journal_dir,
        )
