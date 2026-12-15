"""
日志初始化测试
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from nas_photosync.app.config import Config
from nas_photosync.app.logging import ExifGpsFilter, setup_logging


class TestSetupLogging:
    """日志设置测试"""

    def test_setup_logging_creates_log_file(self, tmp_path):
        """测试日志设置创建日志文件"""
        config_path = tmp_path / "config.yaml"
        log_file = tmp_path / "logs" / "test.log"

        config = Config(config_path=str(config_path))
        config._config["logging"]["file"] = str(log_file)
        config._config["logging"]["level"] = "DEBUG"
        config._config["logging"]["max_size_mb"] = 1
        config._config["logging"]["backup_count"] = 1

        setup_logging(config)

        assert log_file.parent.exists()

    def test_empty_log_file_disables_file_handler(self, tmp_path):
        """空字符串表示只写控制台，适合容器"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["logging"]["file"] = ""

        setup_logging(config)

        assert not any(
            isinstance(handler, RotatingFileHandler)
            for handler in logging.getLogger().handlers
        )

    def test_setup_logging_with_different_levels(self, tmp_path):
        """测试不同日志级别"""
        config_path = tmp_path / "config.yaml"
        log_file = tmp_path / "logs" / "test.log"

        config = Config(config_path=str(config_path))
        config._config["logging"]["file"] = str(log_file)
        config._config["logging"]["level"] = "INFO"

        setup_logging(config)
        assert logging.getLogger().level == logging.INFO

        config._config["logging"]["level"] = "WARNING"
        setup_logging(config)
        assert logging.getLogger().level == logging.WARNING

    def test_setup_logging_closes_previous_file_handler(self, tmp_path):
        """重复初始化时关闭旧的日志文件句柄"""
        config_path = tmp_path / "config.yaml"
        log_file = tmp_path / "logs" / "test.log"

        config = Config(config_path=str(config_path))
        config._config["logging"]["file"] = str(log_file)

        setup_logging(config)
        logger = logging.getLogger()
        old_handlers = list(logger.handlers)

        setup_logging(config)

        for handler in old_handlers:
            assert handler not in logger.handlers
            if isinstance(handler, RotatingFileHandler):
                assert handler.stream is None


class TestExifGpsFilter:
    """exifread GPS 日志过滤测试"""

    @staticmethod
    def _record(name: str, message: str) -> logging.LogRecord:
        """构造一条 DEBUG 级别日志记录"""
        return logging.LogRecord(name, logging.DEBUG, __file__, 1, message, (), None)

    def test_drops_exifread_gps_records(self):
        """exifread 及其子 logger 的 GPS 字段记录被丢弃"""
        log_filter = ExifGpsFilter()
        assert not log_filter.filter(
            self._record("exifread", "GPSLatitude: (0x0002) Ratio=[39, 1, 0]")
        )
        assert not log_filter.filter(
            self._record("exifread.tags", "GPS SubIFD at offset 250352:")
        )

    def test_keeps_non_gps_and_other_loggers(self):
        """非 GPS 的 exifread 记录与其他 logger 的文本保留"""
        log_filter = ExifGpsFilter()
        assert log_filter.filter(
            self._record("exifread", "Make: (0x010F) ASCII=NIKON CORPORATION")
        )
        assert log_filter.filter(
            self._record("nas_photosync.sync", "GPS coordinates are never logged")
        )

    def test_setup_logging_filters_gps_from_file(self, tmp_path):
        """setup_logging 后 DEBUG 日志文件不含 exifread GPS 记录"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        log_file = tmp_path / "logs" / "gps.log"
        config._config["logging"]["file"] = str(log_file)
        config._config["logging"]["level"] = "DEBUG"
        setup_logging(config)

        logging.getLogger("exifread").debug("GPSLatitude: (0x0002) Ratio=[39, 1, 0]")
        logging.getLogger("exifread").debug("Model: (0x0110) ASCII=NIKON Z50_2")
        for handler in logging.getLogger().handlers:
            handler.flush()

        content = log_file.read_text(encoding="utf-8")
        assert "GPSLatitude" not in content
        assert "NIKON Z50_2" in content


class TestConsoleStream:
    """控制台日志流向"""

    def test_console_handler_uses_stderr(self, tmp_path):
        """控制台日志写 stderr，stdout 留给命令输出"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["logging"]["file"] = str(tmp_path / "logs" / "test.log")

        setup_logging(config)

        streams = [
            handler.stream
            for handler in logging.getLogger().handlers
            if isinstance(handler, logging.StreamHandler)
            and not isinstance(handler, RotatingFileHandler)
        ]
        assert streams == [sys.stderr]
