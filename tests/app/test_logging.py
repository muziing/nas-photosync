"""
日志初始化测试
"""

from __future__ import annotations

import logging

from snapsync.app.config import Config
from snapsync.app.logging import setup_logging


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
