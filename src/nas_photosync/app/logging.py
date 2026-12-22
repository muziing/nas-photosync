"""
日志配置

负责根据配置初始化控制台与滚动文件日志。
"""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from nas_photosync.app.config import Config
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.fsutil import ensure_private_dir, open_regular_file

# exifread 调试日志会逐项转储 EXIF 标签；除 GPS 外，镜头/机身序列号、
# 所有者、作者与版权信息也不应进入排障日志。
_SENSITIVE_EXIF_LOG_KEYWORDS = (
    "gps",
    "serial",
    "owner",
    "artist",
    "copyright",
    "uniqueid",
)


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


class PrivateRotatingFileHandler(RotatingFileHandler):
    """以私有权限（``0o600``）打开日志文件的滚动文件处理器"""

    def _open(self) -> Any:
        """
        以 ``O_NOFOLLOW`` 与 ``0o600`` 打开日志文件

        已有日志文件会被收紧到 ``0o600``；路径为符号链接时拒绝写入，
        避免日志被写穿到其他文件。滚动后新文件同样通过本方法打开。

        Returns:
            文件流对象

        Raises:
            OSError: 日志文件无法打开或不是真实普通文件
        """
        fd = open_regular_file(
            Path(self.baseFilename),
            os.O_WRONLY | os.O_CREAT | os.O_APPEND,
            create_mode=0o600,
            enforce_mode=0o600,
            purpose="log file",
        )
        try:
            return os.fdopen(
                fd,
                self.mode,
                encoding=self.encoding,
                errors=self.errors,
                newline="\n",
            )
        except BaseException:
            os.close(fd)
            raise


class SafeFormatter(logging.Formatter):
    """转义日志消息、异常与堆栈中控制字符的格式化器"""

    def formatMessage(self, record: logging.LogRecord) -> str:  # noqa: N802
        """
        格式化并转义日志消息

        对格式化后的消息（含参数插值结果）中的控制字符、行分隔符与格式控制
        字符进行转义，避免文件名、路径或第三方异常文本伪造日志行或污染终端；
        正常路径与英文文本保持原样。

        Args:
            record: 日志记录

        Returns:
            已转义控制字符的日志消息
        """
        return escape_control_characters(super().formatMessage(record))

    def formatException(self, ei: Any) -> str:  # noqa: N802
        """
        格式化并转义异常堆栈文本

        异常文本可能包含不可信的路径、文件名或第三方错误信息；整体转义控制
        字符（包括其中的换行），避免伪造日志记录。堆栈结构仍可通过 ``\\n``
        转义序列辨认。

        Args:
            ei: ``sys.exc_info()`` 风格的异常信息元组

        Returns:
            已转义控制字符的异常文本
        """
        return escape_control_characters(super().formatException(ei))

    def formatStack(self, stack_info: str) -> str:  # noqa: N802
        """
        格式化并转义显式堆栈信息

        Args:
            stack_info: 通过 ``stack_info=True`` 传入的堆栈文本

        Returns:
            已转义控制字符的堆栈文本
        """
        return escape_control_characters(super().formatStack(stack_info))


class ExifGpsFilter(logging.Filter):
    """过滤 exifread 日志中的 GPS 与敏感 EXIF 字段，避免泄露隐私。"""

    def filter(self, record: logging.LogRecord) -> bool:
        """
        判断一条日志记录是否允许输出

        exifread 在 DEBUG 级别会逐项转储 EXIF 标签字典，其中包含 GPS 坐标、
        序列号、所有者与版权等敏感信息；这里丢弃 exifread 及其子 logger 中
        消息（含参数插值结果）命中敏感关键词（大小写不敏感）的记录，其余
        日志保持不变。

        Args:
            record: 待过滤的日志记录

        Returns:
            ``True`` 表示保留该记录，``False`` 表示丢弃
        """
        name = record.name.casefold()
        if name == "exifread" or name.startswith("exifread."):
            message = record.getMessage().casefold()
            if any(keyword in message for keyword in _SENSITIVE_EXIF_LOG_KEYWORDS):
                return False
        return True


def setup_logging(config: Config) -> None:
    """配置日志系统"""
    log_config = config.logging

    raw_log_file = str(log_config.get("file", "") or "").strip()
    log_file = Path(raw_log_file).expanduser() if raw_log_file else None
    if log_file is not None:
        state_dir = Path(
            str(config.state.get("dir", "~/.local/share/nas-photosync"))
        ).expanduser()
        if log_file.parent != state_dir and log_file.is_relative_to(state_dir):
            # 默认日志位于状态目录下；先确保状态根同样为私有目录
            ensure_private_dir(state_dir, mode=0o700, purpose="state")
        ensure_private_dir(log_file.parent, mode=0o700, purpose="log")

    level = getattr(logging, str(log_config["level"]).upper(), logging.INFO)

    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    _close_handlers(root_logger)

    # 控制台与文件 handler 都挂载 GPS 过滤器，防止 exifread 的调试输出
    # 把拍摄位置写入终端或排障日志。
    gps_filter = ExifGpsFilter()
    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(level)
    console_format = SafeFormatter(
        "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    console_handler.setFormatter(console_format)
    console_handler.addFilter(gps_filter)
    root_logger.addHandler(console_handler)

    if log_file is not None:
        file_handler = PrivateRotatingFileHandler(
            log_file,
            maxBytes=int(log_config["max_size_mb"]) * 1024 * 1024,
            backupCount=int(log_config["backup_count"]),
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(console_format)
        file_handler.addFilter(gps_filter)
        root_logger.addHandler(file_handler)
