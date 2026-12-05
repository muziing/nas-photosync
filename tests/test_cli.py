"""
命令行入口测试
"""

from __future__ import annotations

import subprocess
import sys
from unittest.mock import patch

from snapsync.cli import build_parser, main
from snapsync.config import Config
from snapsync.locking import operation_lock


class TestCLI:
    """CLI 解析测试"""

    def test_build_parser(self):
        """基础子命令解析"""
        parser = build_parser()
        args = parser.parse_args(["sync", "sda1"])
        assert args.command == "sync"
        assert args.device == "sda1"

    def test_legacy_device_argument(self):
        """旧用法 snapsync sda1 仍然可用"""
        with patch("snapsync.cli.cmd_sync", return_value=42) as command:
            assert main(["sda1"]) == 42
            parsed = command.call_args.args[0]
            assert parsed.device == "sda1"

    def test_default_sync_with_config_before_command(self):
        """--config 在子命令之前"""
        with patch("snapsync.cli.cmd_sync", return_value=7) as command:
            assert main(["--config", "/tmp/test.yaml", "sync"]) == 7
            parsed = command.call_args.args[0]
            assert parsed.config == "/tmp/test.yaml"

    def test_default_sync_without_command(self):
        """只有 --config 时默认执行 sync"""
        with patch("snapsync.cli.cmd_sync", return_value=0) as command:
            assert main(["--config", "/tmp/test.yaml"]) == 0
            parsed = command.call_args.args[0]
            assert parsed.device is None
            assert parsed.config == "/tmp/test.yaml"

    def test_ledger_requires_subcommand(self):
        """ledger 没有子命令时返回错误码"""
        assert main(["ledger"]) == 2

    def test_sync_fails_fast_when_lock_busy(self, tmp_path):
        """已有操作持锁时，sync 非阻塞并返回错误"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["ledger"]["local_dir"] = str(tmp_path / "state" / "ledger")
        config._config["ledger"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
        config.save()

        with (
            operation_lock(config, blocking=False),
            patch("snapsync.cli.run") as run_mock,
        ):
            result = main(["--config", str(config.config_path), "sync"])

        assert result == 1
        run_mock.assert_not_called()

    def test_module_entrypoint_propagates_exit_code(self):
        """python -m snapsync.main 应透传 CLI 返回码"""
        result = subprocess.run(
            [sys.executable, "-m", "snapsync.main", "ledger"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 2
