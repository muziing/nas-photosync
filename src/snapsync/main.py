"""
主程序模块

SnapSync的主入口，协调整个上传流程
"""

import logging
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from snapsync.audio import AudioNotifier
from snapsync.cache import LocalCache
from snapsync.config import Config
from snapsync.database import PhotoDatabase
from snapsync.detector import SDCardDetector
from snapsync.renamer import PhotoRenamer
from snapsync.scanner import PhotoFile, PhotoScanner
from snapsync.timezone_resolver import TimezoneResolver
from snapsync.uploader import NASUploader

logger = logging.getLogger(__name__)


def setup_logging(config: Config) -> None:
    """
    配置日志系统

    Args:
        config: 配置对象
    """
    log_config = config.logging

    # 日志文件路径
    log_file = Path(log_config["file"]).expanduser()
    log_file.parent.mkdir(parents=True, exist_ok=True)

    # 日志级别
    level = getattr(logging, log_config["level"].upper(), logging.INFO)

    # 根日志配置
    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    # 清除现有处理器
    root_logger.handlers.clear()

    # 控制台处理器
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    console_format = logging.Formatter(
        "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    console_handler.setFormatter(console_format)
    root_logger.addHandler(console_handler)

    # 文件处理器（轮转）
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=log_config["max_size_mb"] * 1024 * 1024,
        backupCount=log_config["backup_count"],
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_format = logging.Formatter(
        "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    file_handler.setFormatter(file_format)
    root_logger.addHandler(file_handler)


def run(device_name: str | None = None) -> None:
    """
    主程序入口

    Args:
        device_name: 设备名称（如 sda1），如果提供则自动查找挂载点
    """
    # 加载配置
    config = Config()

    # 配置日志
    setup_logging(config)

    logger.info("=" * 60)
    logger.info("SnapSync 启动")
    logger.info("=" * 60)

    # 初始化组件
    sd_config = config.sd_card
    detector = SDCardDetector(
        min_size_gb=sd_config["min_size_gb"], max_size_gb=sd_config["max_size_gb"]
    )

    scanner = PhotoScanner(photo_pattern=sd_config["photo_pattern"])

    db_config = config.database
    db = PhotoDatabase(db_config["path"])

    # 初始化时区解析器（用于GPS推断时区）
    timezone_resolver = TimezoneResolver(default_timezone=config.timezone)

    # 注意：renamer 现在不再需要固定时区，因为每张照片会单独解析时区
    # 但为了向后兼容，我们仍然传入默认时区
    renamer = PhotoRenamer(timezone=config.timezone)

    nas_config = config.nas
    uploader = NASUploader(
        host=nas_config["host"],
        port=nas_config["port"],
        username=nas_config["username"],
        key_path=nas_config["key_path"],
        remote_path=nas_config["remote_path"],
    )

    audio_config = config.audio
    notifier = AudioNotifier(use_pc_speaker=audio_config["use_pc_speaker"])

    # 确定挂载点
    if device_name:
        # 从命令行参数获取设备名称，自动查找挂载点
        logger.info(f"设备名称: {device_name}")
        mount_point = detector.find_mount_point(device_name)
        if mount_point is None:
            logger.error(f"无法找到设备 {device_name} 的挂载点")
            notifier.play_failure()
            return
    else:
        # 使用配置文件中的挂载点
        mount_point = Path(sd_config["mount_point"])

    # 检查SD卡
    if not detector.detect_camera_sd_card(mount_point):
        logger.error("未检测到相机SD卡")
        notifier.play_failure()
        return

    # 扫描照片（仅读取元数据，不读取文件内容）
    logger.info("开始扫描SD卡照片...")
    photos = scanner.scan_directory(mount_point)

    if not photos:
        logger.info("SD卡中没有照片")
        return

    # 在 SD 卡上计算 MD5 哈希（第一次读取 SD 卡）
    logger.info("计算照片哈希值（在 SD 卡上）...")
    photos = scanner.calculate_hashes(photos)

    # 筛选新照片（检查数据库）
    new_photos = []
    for photo in photos:
        if photo.md5_hash is not None and not db.is_photo_exists(photo.md5_hash):
            new_photos.append(photo)

    logger.info(f"发现 {len(new_photos)} 张新照片（共 {len(photos)} 张）")

    if not new_photos:
        logger.info("没有新照片需要上传")
        notifier.play_success()
        return

    # 读取性能配置
    perf_config = config.performance
    use_local_cache = perf_config.get("use_local_cache", True)
    parallel_uploads = perf_config.get("parallel_uploads", 4)
    cleanup_on_success = perf_config.get("cleanup_on_success", True)
    max_cache_size_gb = perf_config.get("max_cache_size_gb", 20.0)

    cache: LocalCache | None = None
    success_count = 0
    fail_count = 0

    try:
        if use_local_cache:
            # 使用本地缓存模式：先筛选，再仅缓存新照片到 SSD
            cache_dir = perf_config.get("cache_dir", "~/.cache/snapsync")
            cache = LocalCache(
                cache_dir=cache_dir,
                max_cache_size_gb=max_cache_size_gb,
                check_ssd=True,
            )

            # 检查存储设备
            storage_info = cache.check_storage()
            logger.info(
                f"缓存目录: {cache_dir}, "
                f"可用空间: {storage_info.available_gb:.1f}GB, "
                f"设备类型: {'SSD' if storage_info.is_ssd else 'HDD'}"
            )

            # 计算分批策略（仅针对新照片）
            batches = cache.calculate_batches(new_photos)

            # 逐批处理
            for batch_idx, batch_photos in enumerate(batches, 1):
                logger.info(
                    f"处理第 {batch_idx}/{len(batches)} 批，"
                    f"共 {len(batch_photos)} 张新照片"
                )

                # 创建会话目录
                session_id = datetime.now().strftime("%Y%m%d_%H%M%S")
                cache.create_session(session_id)

                # 仅复制新照片到本地缓存（从 SD 卡读取，同时计算 MD5）
                logger.info("复制新照片到本地缓存（同时计算 MD5）...")
                cached_photos = cache.cache_photos(batch_photos)

                # 将 CachedPhoto 转换为 PhotoFile（包含 MD5）
                local_photos = [
                    PhotoFile(
                        path=cached.cached_path,
                        filename=cached.filename,
                        size=cached.size,
                        modification_time=cached.modification_time,
                        md5_hash=cached.md5_hash,  # 复制时已计算
                        exif_datetime=None,  # 稍后在 SSD 上读取
                        gps_latitude=None,
                        gps_longitude=None,
                        gps_datetime=None,
                    )
                    for cached in cached_photos
                ]

                # 在本地 SSD 上读取 EXIF 信息（快速）
                logger.info("在本地 SSD 上读取 EXIF 信息...")
                local_photos = scanner.read_exif_from_photos(local_photos)

                # 测试NAS连接（只在第一批时测试）
                if batch_idx == 1:
                    if not uploader.test_connection():
                        logger.error("无法连接到NAS")
                        notifier.play_failure()
                        return

                # 为每张照片解析时区（使用GPS信息和同一天推断规则）
                logger.info("解析照片时区...")
                photo_timezones = {}
                for photo in local_photos:
                    # 确定照片日期（优先使用EXIF时间）
                    photo_date = (
                        photo.exif_datetime
                        if photo.exif_datetime
                        else datetime.fromtimestamp(photo.modification_time)
                    )

                    # 解析时区
                    timezone = timezone_resolver.resolve_timezone_for_photo(
                        photo_date=photo_date,
                        gps_latitude=photo.gps_latitude,
                        gps_longitude=photo.gps_longitude,
                    )
                    photo_timezones[id(photo)] = timezone

                # 统计时区分布
                timezone_stats: dict[str, int] = {}
                for tz in photo_timezones.values():
                    timezone_stats[tz] = timezone_stats.get(tz, 0) + 1
                logger.info(f"时区分布: {timezone_stats}")

                logger.info("开始上传（SFTP 批量传输）...")

                # 上传照片
                batch_success, batch_fail = uploader.upload_files(
                    local_photos,
                    renamer.rename_photo,
                    photo_timezones,
                    parallel_uploads,
                )

                success_count += batch_success
                fail_count += batch_fail

                # 记录到数据库
                for _i, photo in enumerate(local_photos[:batch_success]):
                    # 优先使用EXIF拍摄时间，如果没有则使用文件修改时间
                    photo_time = (
                        photo.exif_datetime
                        if photo.exif_datetime
                        else photo.modification_time
                    )
                    new_filename = renamer.generate_new_filename(
                        photo.filename, photo_time
                    )

                    if photo.md5_hash is not None:
                        db.add_photo(
                            original_path=str(photo.path),
                            renamed_filename=new_filename,
                            file_size=photo.size,
                            md5_hash=photo.md5_hash,
                            modification_time=photo.modification_time,
                        )

                # 清理当前批次缓存
                if cleanup_on_success and batch_fail == 0:
                    cache.cleanup()
                elif cache.session_dir is not None:
                    logger.info(f"保留缓存目录: {cache.session_dir}")

        else:
            # 不使用缓存，直接在 SD 卡上读取 EXIF
            logger.info("直接上传模式（不使用本地缓存）")

            # 在 SD 卡上读取 EXIF 信息（第二次读取 SD 卡）
            logger.info("读取照片 EXIF 信息（在 SD 卡上）...")
            new_photos = scanner.read_exif_from_photos(new_photos)

            # 测试NAS连接
            if not uploader.test_connection():
                logger.error("无法连接到NAS")
                notifier.play_failure()
                return

            # 为每张照片解析时区（使用GPS信息和同一天推断规则）
            logger.info("解析照片时区...")
            photo_timezones = {}
            for photo in new_photos:
                # 确定照片日期（优先使用EXIF时间）
                photo_date = (
                    photo.exif_datetime
                    if photo.exif_datetime
                    else datetime.fromtimestamp(photo.modification_time)
                )

                # 解析时区
                timezone = timezone_resolver.resolve_timezone_for_photo(
                    photo_date=photo_date,
                    gps_latitude=photo.gps_latitude,
                    gps_longitude=photo.gps_longitude,
                )
                photo_timezones[id(photo)] = timezone

            # 统计时区分布
            timezone_stats = {}
            for tz in photo_timezones.values():
                timezone_stats[tz] = timezone_stats.get(tz, 0) + 1
            logger.info(f"时区分布: {timezone_stats}")

            # 上传照片
            success_count, fail_count = uploader.upload_files(
                new_photos, renamer.rename_photo, photo_timezones, parallel_uploads
            )

            # 记录到数据库
            for _i, photo in enumerate(new_photos[:success_count]):
                # 优先使用EXIF拍摄时间，如果没有则使用文件修改时间
                photo_time = (
                    photo.exif_datetime
                    if photo.exif_datetime
                    else photo.modification_time
                )
                new_filename = renamer.generate_new_filename(photo.filename, photo_time)

                if photo.md5_hash is not None:
                    db.add_photo(
                        original_path=str(photo.path),
                        renamed_filename=new_filename,
                        file_size=photo.size,
                        md5_hash=photo.md5_hash,
                        modification_time=photo.modification_time,
                    )

    finally:
        # 确保缓存被清理（如果还有未清理的）
        if cache is not None and cache.session_dir is not None:
            if cleanup_on_success and fail_count == 0:
                cache.cleanup()
            else:
                logger.info(f"保留缓存目录: {cache.session_dir}")

    # 结果统计
    logger.info("=" * 60)
    logger.info(f"上传完成: 成功 {success_count}, 失败 {fail_count}")
    logger.info("=" * 60)

    # 播放提示音
    if fail_count == 0:
        notifier.play_success()
    else:
        notifier.play_failure()

    # 卸载SD卡
    detector.unmount_sd_card(mount_point)


if __name__ == "__main__":
    # 支持命令行参数传递设备名称
    # 用法: python -m snapsync.main [device_name]
    # 例如: python -m snapsync.main sda1
    device = sys.argv[1] if len(sys.argv) > 1 else None
    run(device_name=device)
