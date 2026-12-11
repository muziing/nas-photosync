"""
同步流水线

负责单张相机卡的同步编排：挂载点解析、账本准备、相机卡识别、快速跳过、
哈希计算、清单更新和上传。组件由 :mod:`snapsync.app.runtime` 装配，
本模块不负责创建配置或初始化日志。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from snapsync.core.photo import PhotoFile
from snapsync.core.results import SyncResult, SyncStatus
from snapsync.device.cardcheck import POLICY_BALANCED
from snapsync.device.detector import SDCardDetector
from snapsync.device.lifecycle import (
    _find_mount_point_with_retry,
    _maybe_eject_card,
)
from snapsync.ledger.client import LedgerClient, LedgerPaths
from snapsync.media.renamer import PhotoRenamer
from snapsync.media.scanner import PhotoScanner
from snapsync.media.timezone import TimezoneResolver
from snapsync.platforms.cardid import CardIdentity, identify_card
from snapsync.platforms.feedback import Feedback
from snapsync.platforms.mounts import list_candidate_mounts
from snapsync.remote import SSHConfig
from snapsync.remote.uploader import NASUploader
from snapsync.storage.ledger_store import LedgerStore, ProcessedMetadata
from snapsync.storage.manifest import ManifestStore
from snapsync.sync.fastskip import FastSkipPlan, FastSkipSettings, classify_photos
from snapsync.sync.hashing import hash_candidates
from snapsync.sync.manifest_sync import (
    _card_capacity_mismatch,
    _is_full_hash_overdue,
)
from snapsync.sync.upload import upload_photos
from snapsync.sync.verify import verify_samples

logger = logging.getLogger(__name__)

# udev 服务启动时等待挂载点就绪的最长时间
UDEV_MOUNT_RETRY_TIMEOUT = 10.0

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
    def performance(self) -> dict[str, Any]:
        """性能与缓存配置"""
        ...

    @property
    def eject_after_sync(self) -> str:
        """同步后卸载策略"""
        ...


@dataclass(frozen=True)
class SyncDeps:
    """同步流水线依赖

    这些组件由 :mod:`snapsync.app.runtime` 统一装配；其中存储、账本和清单
    通过工厂延迟创建，保持 udev 非相机卡的快速退出行为。
    """

    config: PipelineConfig
    detector: SDCardDetector
    scanner: PhotoScanner
    uploader: NASUploader
    feedback: Feedback
    renamer: PhotoRenamer
    resolver: TimezoneResolver
    ssh_config: SSHConfig
    paths: LedgerPaths
    host_id: str
    store_factory: StoreFactory
    ledger_factory: LedgerFactory
    manifest_factory: ManifestFactory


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

    def run(self, request: SyncRequest) -> SyncResult:
        """
        执行一次同步

        Args:
            request: 同步请求参数

        Returns:
            结构化同步结果；未预期异常也会转换为 ``SyncStatus.ERROR``
        """
        self._request = request

        # 与原流程一致：即使未识别到相机卡，也会打开本地缓存并在结束时关闭。
        self._store = self.deps.store_factory()
        if self.deps.config.fast_skip_known == "auto" or request.full_hash:
            self._manifest = self.deps.manifest_factory(not request.dry_run)
        self._ledger = self.deps.ledger_factory(self._store)

        try:
            return self._run(request)
        except Exception as exc:  # noqa: BLE001 - 未预期异常必须转为结构化结果
            logger.exception("同步过程中发生未预期异常")
            self.deps.feedback.play_failure()
            return SyncResult(
                status=SyncStatus.ERROR,
                message=str(exc),
                mount_point=self._detected_mount,
            )
        finally:
            # 无论从哪个分支退出，只要已识别到相机卡就按策略卸载
            if self._detected_mount is not None and not request.dry_run:
                ejected = _maybe_eject_card(
                    self.deps.config.eject_after_sync,
                    self.deps.detector,
                    self._detected_mount,
                )
                if ejected:
                    self.deps.feedback.notify_ejected(self._detected_mount)
            if self._manifest is not None:
                try:
                    self._manifest.close()
                except Exception as exc:  # noqa: BLE001 - 关闭失败不应掩盖主结果
                    logger.warning("关闭清单失败: %s", exc)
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
        self.deps.feedback.notify_started(mount)

        logger.info("开始扫描 SD 卡照片...")
        photos = self.deps.scanner.scan_directory(mount)
        if not photos:
            logger.info("SD 卡中没有照片")
            return SyncResult(
                status=SyncStatus.NO_PHOTOS,
                message="SD 卡中没有照片",
                mount_point=self._detected_mount,
            )

        early_result = self._prepare_ledger()
        if early_result is not None:
            return early_result

        card = self._identify_card(mount)
        plan = self._build_plan(mount, card, photos)

        if request.dry_run:
            logger.info("dry-run: 不计算哈希、不上传、不写清单")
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
        new_photos, early_result = self._hash_candidates(
            mount,
            card,
            plan,
            photos,
            full_hash_effective,
        )
        if early_result is not None:
            return early_result

        return self._upload(new_photos)

    def _resolve_mount(self) -> tuple[Path | None, SyncResult | None]:
        """解析设备名、显式挂载点或候选卷，并识别相机卡"""
        assert self._request is not None
        request = self._request
        policy = request.policy or POLICY_BALANCED
        resolved_mount: Path | None = None
        already_detected = False

        if request.device_name:
            logger.info("设备名称: %s", request.device_name)
            found = _find_mount_point_with_retry(
                self.deps.detector,
                request.device_name,
                timeout=UDEV_MOUNT_RETRY_TIMEOUT if request.udev_mode else 0.0,
            )
            if found is None:
                logger.warning("无法找到设备 %s 的挂载点", request.device_name)
                if not request.udev_mode:
                    self.deps.feedback.play_failure()
                return None, SyncResult(
                    status=SyncStatus.MOUNT_NOT_FOUND,
                    message=f"无法找到设备 {request.device_name} 的挂载点",
                    benign=request.udev_mode,
                )
            resolved_mount = found
        elif request.mount_point is not None:
            resolved_mount = request.mount_point
            logger.info("使用显式挂载点: %s", resolved_mount)
        else:
            volume_candidates = list_candidate_mounts()
            if not volume_candidates:
                logger.error("未找到可用的候选挂载点")
                if not request.udev_mode:
                    self.deps.feedback.play_failure()
                return None, SyncResult(
                    status=SyncStatus.NOT_CAMERA_CARD,
                    message="未找到可用的候选挂载点",
                    benign=request.udev_mode,
                )

            if len(volume_candidates) > 1:
                logger.info(
                    "检测到多个候选卷，将按顺序识别第一张相机卡: %s",
                    ", ".join(str(item) for item in volume_candidates),
                )
            for candidate in volume_candidates:
                if self.deps.detector.detect_camera_sd_card(
                    candidate,
                    policy=policy,
                ):
                    resolved_mount = candidate
                    already_detected = True
                    break

            if resolved_mount is None:
                logger.info(
                    "未在候选卷中检测到相机 SD 卡: %s",
                    ", ".join(str(item) for item in volume_candidates),
                )
                if not request.udev_mode:
                    self.deps.feedback.play_failure()
                return None, SyncResult(
                    status=SyncStatus.NOT_CAMERA_CARD,
                    message="未检测到相机 SD 卡",
                    benign=request.udev_mode,
                )

        if not already_detected and not self.deps.detector.detect_camera_sd_card(
            resolved_mount,
            policy=policy,
        ):
            logger.info("未检测到相机 SD 卡，跳过: %s", resolved_mount)
            if not request.udev_mode:
                self.deps.feedback.play_failure()
            return None, SyncResult(
                status=SyncStatus.NOT_CAMERA_CARD,
                message="未检测到相机 SD 卡",
                mount_point=resolved_mount,
                benign=request.udev_mode,
            )

        return resolved_mount, None

    def _prepare_ledger(self) -> SyncResult | None:
        """检查 NAS 主机密钥、推送 outbox、拉取账本并读取已处理集合"""
        assert self._store is not None and self._ledger is not None
        assert self._request is not None

        ssh_config = self.deps.ssh_config
        if not ssh_config.check_known_host():
            logger.error(
                "known_hosts 中找不到 %s:%s 的主机密钥。请先确认并添加 NAS 主机密钥。",
                ssh_config.host,
                ssh_config.port,
            )
            self.deps.feedback.play_failure()
            return SyncResult(
                status=SyncStatus.HOST_KEY_MISSING,
                message="known_hosts 中缺少 NAS 主机密钥",
            )

        pushed = self._ledger.flush_outbox()
        if pushed:
            logger.info("已重试推送 %s 个 outbox 段", pushed)
        try:
            fetched = self._ledger.pull()
        except Exception as exc:
            logger.error("账本拉取失败: %s", exc)
            self.deps.feedback.play_failure()
            return SyncResult(
                status=SyncStatus.NAS_UNREACHABLE,
                message=f"账本拉取失败: {exc}",
            )
        if fetched:
            logger.info("账本同步完成: %s 个新段", fetched)

        self._processed = self._store.processed_hashes()
        self._processed_metadata = self._store.processed_metadata()
        logger.info("本地账本已处理 %s 个哈希", len(self._processed))
        return None

    def _identify_card(self, mount_point: Path) -> CardIdentity:
        """识别卡片并处理克隆卡/全量哈希提醒"""
        card = identify_card(mount_point)
        logger.info(
            "卡片标识: %s (%s)",
            card.card_id or "unknown",
            "reliable" if card.reliable else "unreliable",
        )

        if self._manifest is not None and card.card_id is not None:
            card_record = self._manifest.get_card(card.card_id)
            if card_record is not None and _card_capacity_mismatch(
                card_record,
                card,
            ):
                logger.error(
                    "卡片容量与历史记录不一致（%s -> %s），"
                    "视为克隆/异常卡，本次全量哈希",
                    card_record.total_bytes,
                    card.total_bytes,
                )
                card = CardIdentity(
                    card_id=None,
                    source="unknown",
                    reliable=False,
                    label=card.label,
                    total_bytes=card.total_bytes,
                )
            elif card_record is not None and _is_full_hash_overdue(
                card_record.last_full_hash_ts,
                self.deps.config.full_hash_interval_days,
            ):
                logger.warning(
                    "距离上次全量哈希已超过 %s 天，建议在空闲时运行 "
                    "`snapsync sync --full-hash`",
                    self.deps.config.full_hash_interval_days,
                )

        return card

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
        )
        if self._manifest is None:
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
            "快速跳过分类: trusted=%s (L0=%s, L1=%s), candidate=%s, "
            "总计 %.2f GiB，跳过内容读取约 %.2f GiB",
            len(plan.trusted),
            plan.reasons.get("l0", 0),
            plan.reasons.get("l1", 0),
            len(plan.candidates),
            total_bytes / (1024**3),
            trusted_bytes / (1024**3),
        )
        if any(reason != "ok" for reason in plan.degraded.values()):
            logger.info(
                "元数据健康: mtime=%s, exif=%s, size=%s",
                plan.degraded.get("mtime", "ok"),
                plan.degraded.get("exif", "ok"),
                plan.degraded.get("size", "ok"),
            )
        if plan.reasons:
            logger.debug("快速跳过原因统计: %s", plan.reasons)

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
        )

    def _upload(self, new_photos: list[PhotoFile]) -> SyncResult:
        """上传新照片并返回结构化结果"""
        assert self._store is not None and self._ledger is not None
        return upload_photos(
            new_photos,
            uploader=self.deps.uploader,
            renamer=self.deps.renamer,
            resolver=self.deps.resolver,
            store=self._store,
            ledger=self._ledger,
            host_id=self.deps.host_id,
            scanner=self.deps.scanner,
            feedback=self.deps.feedback,
            performance=self.deps.config.performance,
            detected_mount=self._detected_mount,
        )
