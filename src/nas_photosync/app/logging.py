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

    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(level)
    console_format = logging.Formatter(
        "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    console_handler.setFormatter(console_format)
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
        root_logger.addHandler(file_handler)
