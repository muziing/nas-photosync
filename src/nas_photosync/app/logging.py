"""
日志配置

负责根据配置初始化控制台与滚动文件日志。
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from nas_photosync.app.config import Config


def _close_handlers(logger: logging.Logger) -> None:
    """
    移除并关闭 logger 现有的全部 handler

    仅调用 ``handlers.clear()`` 会丢失 handler 引用，文件句柄要等到 GC
    才释放，可能触发 ``ResourceWarning``。这里先关闭再移除。

    Args:
        logger: 需要清理 handler 的 logger
    """
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


class ExifGpsFilter(logging.Filter):
    """过滤 exifread 输出中的 GPS 字段日志，避免泄露拍摄位置。"""

    def filter(self, record: logging.LogRecord) -> bool:
        """
        判断一条日志记录是否允许输出

        exifread 在 DEBUG 级别会逐项转储 EXIF 标签，其中包含 GPS 坐标；
        这里丢弃 exifread 日志中带 ``GPS`` 的记录，其余日志保持不变。

        Args:
            record: 待过滤的日志记录

        Returns:
            ``True`` 表示保留该记录，``False`` 表示丢弃
        """
        if record.name == "exifread" or record.name.startswith("exifread."):
            if "GPS" in record.getMessage():
                return False
        return True


def setup_logging(config: Config) -> None:
    """配置日志系统"""
    log_config = config.logging

    raw_log_file = str(log_config.get("file", "") or "").strip()
    log_file = Path(raw_log_file).expanduser() if raw_log_file else None
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)

    level = getattr(logging, str(log_config["level"]).upper(), logging.INFO)

    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    _close_handlers(root_logger)

    # 控制台与文件 handler 都挂载 GPS 过滤器，防止 exifread 的调试输出
    # 把拍摄位置写入终端或排障日志。
    gps_filter = ExifGpsFilter()
    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(level)
    console_format = logging.Formatter(
        "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    console_handler.setFormatter(console_format)
    console_handler.addFilter(gps_filter)
    root_logger.addHandler(console_handler)

    if log_file is not None:
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=int(log_config["max_size_mb"]) * 1024 * 1024,
            backupCount=int(log_config["backup_count"]),
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(console_format)
        file_handler.addFilter(gps_filter)
        root_logger.addHandler(file_handler)
