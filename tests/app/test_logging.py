"""
日志初始化测试
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from nas_photosync.app.config import Config
from nas_photosync.app.logging import ExifGpsFilter, SafeFormatter, setup_logging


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

    def test_log_file_uses_lf_newlines(self, tmp_path):
        """日志文件使用 LF 行尾，Windows 下不写入 CRLF"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        log_file = tmp_path / "logs" / "lf.log"
        config._config["logging"]["file"] = str(log_file)
        config._config["logging"]["level"] = "INFO"
        setup_logging(config)

        logging.getLogger("nas_photosync.test.line").info("line")
        for handler in logging.getLogger().handlers:
            handler.flush()

        raw = log_file.read_bytes()
        assert b"\n" in raw
        assert b"\r\n" not in raw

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
    """exifread GPS 与敏感 EXIF 日志过滤测试"""

    @staticmethod
    def _record(
        name: str,
        message: str,
        args: tuple[object, ...] = (),
    ) -> logging.LogRecord:
        """构造一条 DEBUG 级别日志记录"""
        return logging.LogRecord(name, logging.DEBUG, __file__, 1, message, args, None)

    def test_drops_exifread_gps_records(self):
        """exifread 及其子 logger 的 GPS 字段记录被丢弃"""
        log_filter = ExifGpsFilter()
        assert not log_filter.filter(
            self._record("exifread", "GPSLatitude: (0x0002) Ratio=[39, 1, 0]")
        )
        assert not log_filter.filter(
            self._record("exifread.tags", "GPS SubIFD at offset 250352:")
        )

    def test_drops_mixed_case_and_arg_gps_records(self):
        """大小写不敏感并检查参数插值后的 GPS 文本"""
        log_filter = ExifGpsFilter()
        assert not log_filter.filter(self._record("EXIFREAD", "gpslatitude: 39.9042"))
        assert not log_filter.filter(
            self._record("exifread.tags", "%s at %s", ("GpsPosition", "x"))
        )

    def test_drops_sensitive_exif_metadata_records(self):
        """序列号、所有者、作者、版权与唯一标识日志被丢弃"""
        log_filter = ExifGpsFilter()
        for message in (
            "SerialNumber: 1234567",
            "Image OwnerName: Alice",
            "Image Artist: Bob",
            "Image Copyright: ACME",
            "ImageUniqueID: 00112233",
        ):
            assert not log_filter.filter(self._record("exifread", message))

    def test_keeps_non_sensitive_and_other_loggers(self):
        """非敏感 exifread 记录与其他 logger 的文本保留"""
        log_filter = ExifGpsFilter()
        assert log_filter.filter(
            self._record("exifread", "Make: (0x010F) ASCII=NIKON CORPORATION")
        )
        assert log_filter.filter(
            self._record("exifread", "Model: (0x0110) ASCII=NIKON Z50_2")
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


class TestSafeFormatter:
    """日志控制字符转义测试"""

    def test_escapes_message_and_arguments(self):
        """消息与参数中的控制字符转义，正常文本保持可读"""
        formatter = SafeFormatter("%(levelname)s %(message)s")
        record = logging.LogRecord(
            "nas_photosync.test",
            logging.INFO,
            __file__,
            1,
            "path=%s",
            ("evil\x1b[31m\r\nname\t.JPG",),
            None,
        )
        output = formatter.format(record)
        assert output == ("INFO path=evil\\x1b[31m\\r\\nname\\t.JPG")
        assert "\x1b" not in output
        assert "\r" not in output
        assert "\t" not in output

    def test_escapes_exception_and_stack_control_characters(self):
        """异常与堆栈文本中的控制字符转义，不产生伪造日志行"""
        formatter = SafeFormatter("%(levelname)s %(message)s")
        try:
            raise RuntimeError("bad\n\x1b[0m")
        except RuntimeError:
            exc_info = sys.exc_info()
        record = logging.LogRecord(
            "nas_photosync.test",
            logging.ERROR,
            __file__,
            1,
            "failed %s",
            ("a\rb",),
            exc_info,
        )
        record.stack_info = "stack line\n\x1b[0m"

        output = formatter.format(record)
        assert "\x1b" not in output
        assert "\r" not in output
        # 只保留 logging 自身拼接消息/异常/堆栈的结构换行，不保留文本内换行
        assert output.count("\n") == 2
        assert "failed a\\rb" in output
        assert "RuntimeError: bad\\n\\x1b[0m" in output
        assert "stack line\\n\\x1b[0m" in output

    def test_setup_logging_escapes_file_and_console_output(self, tmp_path, capsys):
        """setup_logging 的 handler 输出不含原始控制字符"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        log_file = tmp_path / "logs" / "escape.log"
        config._config["logging"]["file"] = str(log_file)
        config._config["logging"]["level"] = "DEBUG"
        setup_logging(config)

        logger = logging.getLogger("nas_photosync.test.escape")
        logger.warning("dish %s", "evil\n\x1b[31mname")
        try:
            raise ValueError("secret\r\n\x1b[0m")
        except ValueError:
            logger.exception("boom %s", "a\tb")
        for handler in logging.getLogger().handlers:
            handler.flush()

        content = log_file.read_text(encoding="utf-8")
        assert "\x1b" not in content
        assert "\r" not in content
        assert "\t" not in content
        assert "dish evil\\n\\x1b[31mname" in content
        assert "boom a\\tb" in content
        assert "ValueError: secret\\r\\n\\x1b[0m" in content
        stderr = capsys.readouterr().err
        assert "\x1b" not in stderr
        assert "\r" not in stderr
        assert "dish evil\\n\\x1b[31mname" in stderr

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
