"""
主程序模块

SnapSync 的主入口，协调账本同步、SD 卡扫描、照片上传和事件记录。
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from snapsync.audio import AudioNotifier
from snapsync.cache import LocalCache
from snapsync.config import Config
from snapsync.database import LedgerStore
from snapsync.detector import SDCardDetector
from snapsync.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso
from snapsync.ledger import (
    LedgerClient,
    LedgerPaths,
    LedgerPushError,
    load_or_create_host_id,
)
from snapsync.remote import SSHBackend, SSHConfig
from snapsync.renamer import PhotoRenamer
from snapsync.results import SyncResult, SyncStatus
from snapsync.scanner import PhotoFile, PhotoScanner
from snapsync.timezone_resolver import TimezoneResolver
from snapsync.uploader import NASUploader, UploadResult

logger = logging.getLogger(__name__)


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


def run(
    device_name: str | None = None,
    config_path: str | None = None,
    *,
    mount_point: Path | None = None,
    require_photos: bool = True,
    config: Config | None = None,
) -> SyncResult:
    """
    主程序入口

    Args:
        device_name: 设备名称（如 ``sda1``），与 ``mount_point`` 互斥
        config_path: 配置文件路径
        mount_point: 显式挂载点；传入时不再调用 :meth:`find_mount_point`
        require_photos: 是否要求卡内至少有一张匹配照片；``False`` 供
            ``watch`` 使用，空卡也会进入同步流程
        config: 已加载的配置对象；传入时不再读取 ``config_path``，便于
            ``watch`` 等调用方保留内存内的临时覆盖（如 ``--no-eject``）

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

    sd_config = config.sd_card
    nas_config = config.nas
    ledger_config = config.ledger
    perf_config = config.performance

    detector = SDCardDetector(
        min_size_gb=sd_config["min_size_gb"],
        max_size_gb=sd_config["max_size_gb"],
    )
    scanner = PhotoScanner(photo_pattern=sd_config["photo_pattern"])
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

    # 已成功识别为相机卡的挂载点，用于在统一出口按策略卸载
    detected_mount: Path | None = None

    try:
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
        logger.info("本地账本已处理 %s 个哈希", len(processed))

        # 确定挂载点：显式挂载点优先，其次按设备名查找，最后使用配置
        if device_name:
            logger.info("设备名称: %s", device_name)
            found = detector.find_mount_point(device_name)
            if found is None:
                logger.error("无法找到设备 %s 的挂载点", device_name)
                notifier.play_failure()
                return SyncResult(
                    status=SyncStatus.MOUNT_NOT_FOUND,
                    message=f"无法找到设备 {device_name} 的挂载点",
                )
            resolved_mount = found
        elif mount_point is not None:
            resolved_mount = mount_point
            logger.info("使用显式挂载点: %s", resolved_mount)
        else:
            resolved_mount = Path(sd_config["mount_point"])

        if not detector.detect_camera_sd_card(
            resolved_mount,
            require_photos=require_photos,
        ):
            logger.error("未检测到相机 SD 卡")
            notifier.play_failure()
            return SyncResult(
                status=SyncStatus.NOT_CAMERA_CARD,
                message="未检测到相机 SD 卡",
                mount_point=resolved_mount,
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

        logger.info("计算照片 SHA-256（在 SD 卡上）...")
        photos = scanner.calculate_hashes(photos)

        new_photos = _dedupe_by_hash(
            [
                photo
                for photo in photos
                if photo.content_hash and photo.content_hash not in processed
            ]
        )
        logger.info("发现 %s 张新照片（共 %s 张）", len(new_photos), len(photos))

        if not new_photos:
            logger.info("没有新照片需要上传")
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
        if detected_mount is not None:
            _maybe_eject_card(config, detector, detected_mount)
        store.close()


if __name__ == "__main__":
    from snapsync.cli import main as cli_main

    # 把 CLI 的返回码传给 systemd/udev，失败时不能伪装成成功
    raise SystemExit(cli_main())
