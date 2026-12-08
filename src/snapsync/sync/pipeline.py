"""
主程序模块

SnapSync 的主入口，协调账本同步、SD 卡扫描、照片上传和事件记录。
"""

from __future__ import annotations

import logging
import sys
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from snapsync.app.config import Config
from snapsync.core.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso
from snapsync.core.results import SyncResult, SyncStatus
from snapsync.device.cardcheck import POLICY_BALANCED
from snapsync.device.detector import SDCardDetector
from snapsync.ledger.client import (
    LedgerClient,
    LedgerPaths,
    LedgerPushError,
    load_or_create_host_id,
)
from snapsync.media.renamer import PhotoRenamer
from snapsync.media.scanner import PhotoFile, PhotoScanner
from snapsync.media.timezone import TimezoneResolver
from snapsync.platforms.audio import AudioNotifier
from snapsync.platforms.cardid import CardIdentity, identify_card
from snapsync.platforms.mounts import list_candidate_mounts
from snapsync.remote import SSHBackend, SSHConfig
from snapsync.remote.uploader import NASUploader, UploadResult
from snapsync.storage.ledger_store import LedgerStore
from snapsync.storage.manifest import CardRecord, ManifestEntry, ManifestStore
from snapsync.sync.cache import LocalCache
from snapsync.sync.fastskip import (
    FastSkipPlan,
    FastSkipSettings,
    TrustedMatch,
    classify_photos,
    normalize_relpath,
    photo_mtime_ns,
)

logger = logging.getLogger(__name__)

# udev 服务启动时等待挂载点就绪的最长时间
UDEV_MOUNT_RETRY_TIMEOUT = 10.0


def setup_logging(config: Config) -> None:
    """配置日志系统"""
    log_config = config.logging

    log_file = Path(log_config["file"]).expanduser()
    log_file.parent.mkdir(parents=True, exist_ok=True)

    level = getattr(logging, str(log_config["level"]).upper(), logging.INFO)

    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    root_logger.handlers.clear()

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    console_format = logging.Formatter(
        "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    console_handler.setFormatter(console_format)
    root_logger.addHandler(console_handler)

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=int(log_config["max_size_mb"]) * 1024 * 1024,
        backupCount=int(log_config["backup_count"]),
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(console_format)
    root_logger.addHandler(file_handler)


def _dedupe_by_hash(photos: list[PhotoFile]) -> list[PhotoFile]:
    """按内容哈希去重，保留第一次出现的照片"""
    result: list[PhotoFile] = []
    seen: set[str] = set()
    for photo in photos:
        if not photo.content_hash:
            continue
        if photo.content_hash in seen:
            logger.info("跳过内容重复的照片: %s", photo.filename)
            continue
        seen.add(photo.content_hash)
        result.append(photo)
    return result


def _compute_timezones(
    photos: list[PhotoFile],
    resolver: TimezoneResolver,
) -> dict[int, str]:
    """为一批照片解析时区

    使用批量解析：先处理有 GPS 的照片，再让同一天没有 GPS 的照片继承时区。
    """
    entries: list[dict[str, Any]] = []
    for index, photo in enumerate(photos):
        photo_date = (
            photo.exif_datetime
            if photo.exif_datetime
            else datetime.fromtimestamp(photo.modification_time)
        )
        entries.append(
            {
                "index": index,
                "date": photo_date,
                "latitude": photo.gps_latitude,
                "longitude": photo.gps_longitude,
            }
        )

    timezone_by_index = resolver.batch_resolve_timezones(entries)
    photo_timezones = {
        id(photo): timezone_by_index[index] for index, photo in enumerate(photos)
    }

    stats: dict[str, int] = {}
    for timezone in photo_timezones.values():
        stats[timezone] = stats.get(timezone, 0) + 1
    logger.info("时区分布: %s", stats)
    return photo_timezones


def _events_from_results(
    results: list[UploadResult],
    store: LedgerStore,
    host_id: str,
) -> list[LedgerEvent]:
    """把成功的上传结果转换成账本事件"""
    events: list[LedgerEvent] = []
    for result in results:
        if not result.success:
            continue

        photo = result.photo
        if not photo.content_hash:
            logger.error("照片缺少哈希，无法记录账本: %s", photo.filename)
            continue
        if not result.remote_name:
            logger.error("照片缺少远程文件名，无法记录账本: %s", photo.filename)
            continue
        if not result.tz or not result.taken_at:
            logger.error("照片缺少时区/拍摄时间，无法记录账本: %s", photo.filename)
            continue

        exif_datetime = photo.exif_datetime
        if exif_datetime is not None and exif_datetime.tzinfo is not None:
            exif_datetime = exif_datetime.replace(tzinfo=None)

        events.append(
            LedgerEvent(
                event=EVENT_UPLOADED,
                hash=photo.content_hash,
                rev=store.next_rev(photo.content_hash),
                host=host_id,
                ts=utc_now_iso(),
                name=result.remote_name,
                size=photo.size,
                src=photo.filename,
                exif_time=(exif_datetime.isoformat() if exif_datetime else None),
                tz=result.tz,
                taken_at=result.taken_at.isoformat(timespec="seconds").replace(
                    "+00:00", "Z"
                ),
                time_source=result.time_source,
            )
        )
    return events


def _process_batch(
    photos: list[PhotoFile],
    uploader: NASUploader,
    renamer: PhotoRenamer,
    resolver: TimezoneResolver,
    store: LedgerStore,
    ledger: LedgerClient,
    host_id: str,
    parallel_uploads: int,
) -> tuple[int, int]:
    """上传一批照片并记录账本事件"""
    photo_timezones = _compute_timezones(photos, resolver)

    results = uploader.upload_files_detailed(
        photos,
        renamer.rename_photo,
        photo_timezones=photo_timezones,
        parallel=parallel_uploads,
    )

    success = 0
    fail = 0
    for result in results:
        if result.success:
            success += 1
        else:
            fail += 1
            logger.error("上传失败: %s (%s)", result.photo.filename, result.error)

    events = _events_from_results(results, store, host_id)
    if events:
        try:
            ledger.append(events)
        except LedgerPushError as exc:
            logger.error("账本推送失败，事件已保留在本地 outbox: %s", exc)

    return success, fail


def _find_mount_point_with_retry(
    detector: SDCardDetector,
    device_name: str,
    *,
    timeout: float,
) -> Path | None:
    """
    查找设备挂载点，必要时重试

    udev 触发服务可能在 udisks2 完成挂载之前启动，因此 udev 模式需要
    等待一小段时间。非 udev 模式只查询一次。

    Args:
        detector: SD 卡检测器
        device_name: 设备名称，如 ``mmcblk0p1``
        timeout: 最长等待秒数；``0`` 表示只查询一次

    Returns:
        挂载点；超时仍未找到时返回 ``None``
    """
    deadline = time.monotonic() + timeout
    while True:
        found = detector.find_mount_point(device_name)
        if found is not None:
            return found
        if timeout <= 0 or time.monotonic() >= deadline:
            return None
        time.sleep(0.5)


def _maybe_eject_card(
    config: Config,
    detector: SDCardDetector,
    mount_point: Path,
) -> None:
    """
    按配置尝试卸载 SD 卡

    卸载失败只记录日志，不影响同步结果。策略语义：

    - ``never``：不执行任何卸载；
    - ``auto``：只尝试无需 root 的 udisksctl（Windows 不支持）；
    - ``always``：按平台能力尝试，POSIX 允许回退到 ``sudo umount``。

    Args:
        config: 配置对象
        detector: SD 卡检测器
        mount_point: 需要卸载的挂载点
    """
    policy = config.eject_after_sync
    if policy == "never":
        logger.info("配置禁止同步后卸载 SD 卡: %s", mount_point)
        return

    logger.info("按 %s 策略卸载 SD 卡: %s", policy, mount_point)
    if not detector.unmount_sd_card(mount_point, allow_sudo=policy == "always"):
        logger.warning("卸载 SD 卡失败（策略: %s）: %s", policy, mount_point)


def _open_manifest(
    config: Config,
    *,
    create: bool = True,
) -> ManifestStore | None:
    """
    打开本地卡片清单

    清单不可用时只记录错误并返回 ``None``，调用方自动退回全量哈希。

    Args:
        config: 配置对象
        create: 为 ``False`` 时，清单不存在则不创建（供 dry-run 使用）

    Returns:
        :class:`ManifestStore` 或 ``None``
    """
    if not create and not config.manifest_path.exists():
        logger.info("dry-run: 清单不存在，按未知卡分类")
        return None

    try:
        return ManifestStore(config.manifest_path)
    except Exception as exc:  # noqa: BLE001 - 清单损坏/权限问题不应阻塞同步
        logger.error("清单初始化失败，本次回退全量哈希: %s", exc)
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
    """一次扫描结束后统一更新清单"""
    if manifest is None or not card.reliable or card.card_id is None:
        return

    _ensure_card_record(manifest, card, now)
    _update_manifest_trusted(
        manifest,
        card=card,
        mount_point=mount_point,
        trusted=plan.trusted,
        now=now,
    )
    _update_manifest_hashed(
        manifest,
        card=card,
        mount_point=mount_point,
        photos=hashed_photos,
        now=now,
    )
    manifest.mark_initialized(card.card_id, now)
    if full_hash:
        manifest.mark_full_hash(card.card_id, now)


def run(
    device_name: str | None = None,
    config_path: str | None = None,
    *,
    mount_point: Path | None = None,
    config: Config | None = None,
    policy: str | None = None,
    udev_mode: bool = False,
    full_hash: bool = False,
    verify_sample: int | None = None,
    dry_run: bool = False,
) -> SyncResult:
    """
    主程序入口

    Args:
        device_name: 设备名称（如 ``sda1``），与 ``mount_point`` 互斥
        config_path: 配置文件路径
        mount_point: 显式挂载点；传入时不再调用 :meth:`find_mount_point`
        config: 已加载的配置对象；传入时不再读取 ``config_path``，便于
            ``watch`` 等调用方保留内存内的临时覆盖（如 ``--no-eject``）
        policy: 显式识别策略（strict/balanced/manual）
        udev_mode: udev 自动触发模式；非相机卡和挂载点消失按良性跳过，
            并抑制“无新照片”的成功提示音
        full_hash: 强制对所有照片计算完整 SHA-256
        verify_sample: 本次滚动校验数量；``None`` 使用配置值
        dry_run: 只扫描和分类，不哈希、不上传、不写清单

    Returns:
        :class:`SyncResult`：结构化同步结果，``exit_code`` 可直接作为进程
        退出码

    Raises:
        ValueError: 同时指定了 ``device_name`` 与 ``mount_point``，或同时
            指定了 ``config`` 与 ``config_path``
    """
    if device_name and mount_point is not None:
        raise ValueError("device_name 与 mount_point 不能同时指定")
    if config is not None and config_path is not None:
        raise ValueError("config 与 config_path 不能同时指定")

    if config is None:
        config = Config(config_path)
    setup_logging(config)

    logger.info("=" * 60)
    logger.info("SnapSync 启动")
    logger.info("=" * 60)

    nas_config = config.nas
    ledger_config = config.ledger
    perf_config = config.performance

    detector = SDCardDetector()
    scanner = PhotoScanner()
    renamer = PhotoRenamer(timezone=config.timezone)
    timezone_resolver = TimezoneResolver(default_timezone=config.timezone)

    local_dir = Path(ledger_config["local_dir"]).expanduser()
    outbox_dir = Path(ledger_config["outbox_dir"]).expanduser()
    host_id = load_or_create_host_id(
        local_dir,
        str(ledger_config.get("host_id", "")),
    )

    ssh_config = SSHConfig(
        host=str(nas_config["host"]),
        port=int(nas_config["port"]),
        username=str(nas_config["username"]),
        key_path=str(nas_config["key_path"]),
        known_hosts=str(nas_config.get("known_hosts", "~/.ssh/known_hosts")),
        strict_host_key_checking=bool(nas_config.get("strict_host_key_checking", True)),
        batch_mode=bool(nas_config.get("batch_mode", True)),
    )
    backend = SSHBackend(ssh_config)
    paths = LedgerPaths(
        remote_root=str(ledger_config["remote_path"]),
        local_root=local_dir,
        outbox_dir=outbox_dir,
        host_id=host_id,
        verify_segments=bool(ledger_config.get("verify_segments", True)),
        segment_max_events=int(ledger_config.get("segment_max_events", 500)),
    )
    store = LedgerStore(config.database["path"])
    ledger = LedgerClient(backend, paths, store)

    uploader = NASUploader(
        host=ssh_config.host,
        port=ssh_config.port,
        username=ssh_config.username,
        key_path=ssh_config.key_path,
        remote_path=str(nas_config["remote_path"]),
        known_hosts=ssh_config.known_hosts,
        strict_host_key_checking=ssh_config.strict_host_key_checking,
        batch_mode=ssh_config.batch_mode,
    )

    audio_config = config.audio
    notifier = AudioNotifier(use_pc_speaker=bool(audio_config["use_pc_speaker"]))

    manifest: ManifestStore | None = None
    if config.fast_skip_known == "auto" or full_hash:
        manifest = _open_manifest(config, create=not dry_run)

    # 已成功识别为相机卡的挂载点，用于在统一出口按策略卸载
    detected_mount: Path | None = None

    try:
        # 直接调用 run() 时按手动/平衡语义处理；udev 与无参数 sync 由
        # CLI 显式传入 strict。
        effective_policy = policy or POLICY_BALANCED
        resolved_mount: Path | None = None
        already_detected = False

        if device_name:
            logger.info("设备名称: %s", device_name)
            found = _find_mount_point_with_retry(
                detector,
                device_name,
                timeout=UDEV_MOUNT_RETRY_TIMEOUT if udev_mode else 0.0,
            )
            if found is None:
                logger.warning("无法找到设备 %s 的挂载点", device_name)
                if not udev_mode:
                    notifier.play_failure()
                return SyncResult(
                    status=SyncStatus.MOUNT_NOT_FOUND,
                    message=f"无法找到设备 {device_name} 的挂载点",
                    benign=udev_mode,
                )
            resolved_mount = found
        elif mount_point is not None:
            resolved_mount = mount_point
            logger.info("使用显式挂载点: %s", resolved_mount)
        else:
            volume_candidates = list_candidate_mounts(config)
            if not volume_candidates:
                logger.error("未找到可用的候选挂载点")
                if not udev_mode:
                    notifier.play_failure()
                return SyncResult(
                    status=SyncStatus.NOT_CAMERA_CARD,
                    message="未找到可用的候选挂载点",
                    benign=udev_mode,
                )

            if len(volume_candidates) > 1:
                logger.info(
                    "检测到多个候选卷，将按顺序识别第一张相机卡: %s",
                    ", ".join(str(item) for item in volume_candidates),
                )
            for candidate in volume_candidates:
                if detector.detect_camera_sd_card(
                    candidate,
                    policy=effective_policy,
                ):
                    resolved_mount = candidate
                    already_detected = True
                    break

            if resolved_mount is None:
                logger.info(
                    "未在候选卷中检测到相机 SD 卡: %s",
                    ", ".join(str(item) for item in volume_candidates),
                )
                if not udev_mode:
                    notifier.play_failure()
                return SyncResult(
                    status=SyncStatus.NOT_CAMERA_CARD,
                    message="未检测到相机 SD 卡",
                    benign=udev_mode,
                )

        if resolved_mount is None:
            return SyncResult(
                status=SyncStatus.NOT_CAMERA_CARD,
                message="未检测到相机 SD 卡",
                benign=udev_mode,
            )

        if not already_detected and not detector.detect_camera_sd_card(
            resolved_mount,
            policy=effective_policy,
        ):
            logger.info("未检测到相机 SD 卡，跳过: %s", resolved_mount)
            if not udev_mode:
                notifier.play_failure()
            return SyncResult(
                status=SyncStatus.NOT_CAMERA_CARD,
                message="未检测到相机 SD 卡",
                mount_point=resolved_mount,
                benign=udev_mode,
            )

        # 从这里开始视为已识别到相机卡，退出时统一按策略卸载
        detected_mount = resolved_mount

        logger.info("开始扫描 SD 卡照片...")
        photos = scanner.scan_directory(resolved_mount)
        if not photos:
            logger.info("SD 卡中没有照片")
            return SyncResult(
                status=SyncStatus.NO_PHOTOS,
                message="SD 卡中没有照片",
                mount_point=detected_mount,
            )

        # 先检查主机密钥，避免使用不安全的 StrictHostKeyChecking=no
        if not ssh_config.check_known_host():
            logger.error(
                "known_hosts 中找不到 %s:%s 的主机密钥。请先确认并添加 NAS 主机密钥。",
                ssh_config.host,
                ssh_config.port,
            )
            notifier.play_failure()
            return SyncResult(
                status=SyncStatus.HOST_KEY_MISSING,
                message="known_hosts 中缺少 NAS 主机密钥",
            )

        # 先重试上次遗留的 outbox，再拉取远端账本
        pushed = ledger.flush_outbox()
        if pushed:
            logger.info("已重试推送 %s 个 outbox 段", pushed)
        try:
            fetched = ledger.pull()
        except Exception as exc:
            logger.error("账本拉取失败: %s", exc)
            notifier.play_failure()
            return SyncResult(
                status=SyncStatus.NAS_UNREACHABLE,
                message=f"账本拉取失败: {exc}",
            )
        if fetched:
            logger.info("账本同步完成: %s 个新段", fetched)

        processed = store.processed_hashes()
        processed_metadata = store.processed_metadata()
        logger.info("本地账本已处理 %s 个哈希", len(processed))

        card = identify_card(resolved_mount)
        logger.info(
            "卡片标识: %s (%s)",
            card.card_id or "unknown",
            "reliable" if card.reliable else "unreliable",
        )

        if manifest is not None and card.card_id is not None:
            card_record = manifest.get_card(card.card_id)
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
                card_record = None
            elif card_record is not None and _is_full_hash_overdue(
                card_record.last_full_hash_ts,
                config.full_hash_interval_days,
            ):
                logger.warning(
                    "距离上次全量哈希已超过 %s 天，建议在空闲时运行 "
                    "`snapsync sync --full-hash`",
                    config.full_hash_interval_days,
                )

        effective_verify_sample = (
            config.verify_sample if verify_sample is None else max(0, verify_sample)
        )
        settings = FastSkipSettings(
            enabled=config.fast_skip_known == "auto",
            full_hash=full_hash,
            verify_sample=effective_verify_sample,
        )
        if manifest is None:
            plan = FastSkipPlan.candidates_only(
                photos,
                reason="manifest_unavailable",
                card=card,
            )
        else:
            plan = classify_photos(
                photos,
                mount_point=resolved_mount,
                card=card,
                manifest=manifest,
                processed_metadata=processed_metadata,
                processed_hashes=processed,
                settings=settings,
                exif_reader=scanner.read_exif_datetime,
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

        if dry_run:
            logger.info("dry-run: 不计算哈希、不上传、不写清单")
            if not udev_mode:
                notifier.play_success()
            return SyncResult(
                status=SyncStatus.SUCCESS,
                message=(
                    f"dry-run: trusted={len(plan.trusted)}, "
                    f"candidate={len(plan.candidates)}"
                ),
                mount_point=detected_mount,
            )

        full_hash_effective = full_hash or not plan.trusted
        if plan.verification:
            logger.info("滚动校验 %s 张照片...", len(plan.verification))
            verification_photos = [match.photo for match in plan.verification]
            scanner.calculate_hashes(verification_photos)
            mismatches = [
                match
                for match in plan.verification
                if match.photo.content_hash != match.expected_hash
            ]
            if mismatches:
                logger.error(
                    "滚动校验发现 %s 个不一致，整卡回退全量哈希",
                    len(mismatches),
                )
                for match in mismatches[:5]:
                    logger.error(
                        "  不一致: %s 期望 %s 实际 %s",
                        match.relpath,
                        match.expected_hash,
                        match.photo.content_hash,
                    )
                if manifest is not None and card.card_id is not None:
                    try:
                        manifest.mark_card_unverified(card.card_id)
                    except Exception as exc:  # noqa: BLE001 - 清单失败不应阻塞同步
                        logger.warning("清单标记未验证失败: %s", exc)
                plan = FastSkipPlan.candidates_only(
                    photos,
                    reason="verification_mismatch",
                    card=card,
                )
                full_hash_effective = True
            else:
                logger.info("滚动校验全部一致")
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
                            logger.warning("清单写入验证状态失败: %s", exc)

        logger.info("计算候选照片 SHA-256（在 SD 卡上）...")
        candidate_bytes = sum(photo.size for photo in plan.candidates)
        logger.info(
            "候选照片读取约 %.2f GiB",
            candidate_bytes / (1024**3),
        )
        candidates = scanner.calculate_hashes(plan.candidates)

        new_photos = _dedupe_by_hash(
            [
                photo
                for photo in candidates
                if photo.content_hash and photo.content_hash not in processed
            ]
        )
        logger.info(
            "发现 %s 张新照片（候选 %s 张，共扫描 %s 张）",
            len(new_photos),
            len(candidates),
            len(photos),
        )

        now = utc_now_iso()
        try:
            _update_manifest_after_scan(
                manifest,
                card=card,
                mount_point=resolved_mount,
                plan=plan,
                hashed_photos=candidates,
                now=now,
                full_hash=full_hash_effective,
            )
        except Exception as exc:  # noqa: BLE001 - 清单是缓存，不能阻塞同步
            logger.warning("更新清单失败，下次将回退全量哈希: %s", exc)
        if not new_photos:
            logger.info("没有新照片需要上传")
            if not udev_mode:
                notifier.play_success()
            return SyncResult(
                status=SyncStatus.SUCCESS,
                message="没有新照片需要上传",
                mount_point=detected_mount,
            )

        use_local_cache = bool(perf_config.get("use_local_cache", True))
        parallel_uploads = int(perf_config.get("parallel_uploads", 4))
        cleanup_on_success = bool(perf_config.get("cleanup_on_success", True))
        max_cache_size_gb = float(perf_config.get("max_cache_size_gb", 20.0))

        success_count = 0
        fail_count = 0
        cache: LocalCache | None = None

        # 账本拉取已经验证了 SSH 连接，这里再测一次以便尽早失败
        if not uploader.test_connection():
            logger.error("无法连接到 NAS")
            notifier.play_failure()
            return SyncResult(
                status=SyncStatus.NAS_UNREACHABLE,
                message="无法连接到 NAS",
                mount_point=detected_mount,
            )

        try:
            if use_local_cache:
                cache_dir = perf_config.get("cache_dir", "~/.cache/snapsync")
                cache = LocalCache(
                    cache_dir=cache_dir,
                    max_cache_size_gb=max_cache_size_gb,
                    check_ssd=True,
                )
                storage_info = cache.check_storage()
                logger.info(
                    "缓存目录: %s, 可用空间: %.1fGB, 设备类型: %s",
                    cache_dir,
                    storage_info.available_gb,
                    "SSD" if storage_info.is_ssd else "HDD",
                )

                batches = cache.calculate_batches(new_photos)
                for batch_idx, batch_photos in enumerate(batches, 1):
                    logger.info(
                        "处理第 %s/%s 批，共 %s 张新照片",
                        batch_idx,
                        len(batches),
                        len(batch_photos),
                    )

                    session_id = datetime.now().strftime("%Y%m%d_%H%M%S")
                    cache.create_session(session_id)

                    logger.info("复制新照片到本地缓存（同时计算 SHA-256）...")
                    cached_photos = cache.cache_photos(batch_photos)

                    local_photos = [
                        PhotoFile(
                            path=cached.cached_path,
                            filename=cached.filename,
                            size=cached.size,
                            modification_time=cached.modification_time,
                            content_hash=cached.content_hash,
                            modification_time_ns=cached.modification_time_ns,
                            source_path=cached.original_path,
                        )
                        for cached in cached_photos
                    ]

                    logger.info("在本地 SSD 上读取 EXIF 信息...")
                    local_photos = scanner.read_exif_from_photos(local_photos)

                    batch_success, batch_fail = _process_batch(
                        local_photos,
                        uploader,
                        renamer,
                        timezone_resolver,
                        store,
                        ledger,
                        host_id,
                        parallel_uploads,
                    )
                    success_count += batch_success
                    fail_count += batch_fail

                    if cleanup_on_success and batch_fail == 0:
                        cache.cleanup()
                    elif cache.session_dir is not None:
                        logger.info("保留缓存目录: %s", cache.session_dir)
            else:
                logger.info("直接上传模式（不使用本地缓存）")
                logger.info("读取照片 EXIF 信息（在 SD 卡上）...")
                new_photos = scanner.read_exif_from_photos(new_photos)
                success_count, fail_count = _process_batch(
                    new_photos,
                    uploader,
                    renamer,
                    timezone_resolver,
                    store,
                    ledger,
                    host_id,
                    parallel_uploads,
                )
        finally:
            if (
                cache is not None
                and cache.session_dir is not None
                and cleanup_on_success
                and fail_count == 0
            ):
                cache.cleanup()

        logger.info("=" * 60)
        logger.info("上传完成: 成功 %s, 失败 %s", success_count, fail_count)
        logger.info("=" * 60)

        if fail_count == 0:
            notifier.play_success()
            return SyncResult(
                status=SyncStatus.SUCCESS,
                uploaded=success_count,
                message="同步完成",
                mount_point=detected_mount,
            )

        notifier.play_failure()
        return SyncResult(
            status=SyncStatus.UPLOAD_FAILED,
            uploaded=success_count,
            failed=fail_count,
            message=f"上传失败 {fail_count} 张照片",
            mount_point=detected_mount,
        )
    except Exception as exc:
        # 未预期异常必须转成结构化结果，避免调用方拿到不明确的退出码
        logger.exception("同步过程中发生未预期异常")
        notifier.play_failure()
        return SyncResult(
            status=SyncStatus.ERROR,
            message=str(exc),
            mount_point=detected_mount,
        )
    finally:
        # 无论从哪个分支退出，只要已识别到相机卡就按策略卸载
        if detected_mount is not None and not dry_run:
            _maybe_eject_card(config, detector, detected_mount)
        if manifest is not None:
            try:
                manifest.close()
            except Exception as exc:  # noqa: BLE001 - 关闭失败不应掩盖主结果
                logger.warning("关闭清单失败: %s", exc)
        store.close()


if __name__ == "__main__":
    from snapsync.cli import main as cli_main

    # 把 CLI 的返回码传给 systemd/udev，失败时不能伪装成成功
    raise SystemExit(cli_main())
