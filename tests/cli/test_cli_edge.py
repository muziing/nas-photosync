"""
CLI 边缘分支测试
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import nas_photosync.cli.commands.sync as sync_module
from nas_photosync.app.config import Config
from nas_photosync.cli import main
from nas_photosync.cli.commands.maintenance import cmd_reconcile
from nas_photosync.cli.decorators import _locked
from nas_photosync.cli.output import _verdict_payload
from nas_photosync.media.exif import ExifInfo
from nas_photosync.platforms.locking import operation_lock
from nas_photosync.source.cardcheck import CardVerdict
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.source.mounts import VolumeInfo


def make_config(tmp_path: Path) -> Config:
    """创建带隔离账本目录的配置"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
    config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
    config.save()
    return config


class TestSyncCommandBranches:
    """sync 参数组合分支测试"""

    def test_device_and_mount_point_are_mutually_exclusive(self, tmp_path):
        """device 与 --mount-point 同时指定时返回 2"""
        config = make_config(tmp_path)
        with patch("nas_photosync.cli.commands.sync.run") as run:
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "sync",
                        "sda1",
                        "--mount-point",
                        str(tmp_path / "card"),
                    ]
                )
                == 2
            )
        run.assert_not_called()

    def test_manual_mount_point_policy(self, tmp_path):
        """--mount-point 使用 manual 策略"""
        config = make_config(tmp_path)
        with patch("nas_photosync.cli.commands.sync.run") as run:
            run.return_value.exit_code = 0
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "sync",
                        "--mount-point",
                        "~/card",
                    ]
                )
                == 0
            )

        kwargs = run.call_args.kwargs
        assert kwargs["policy"] == "manual"
        assert kwargs["mount_point"] == Path("~/card").expanduser()

    def test_device_only_uses_balanced_policy(self, tmp_path):
        """指定设备名时使用 balanced 策略"""
        config = make_config(tmp_path)
        with patch("nas_photosync.cli.commands.sync.run") as run:
            run.return_value.exit_code = 0
            assert main(["--config", str(config.config_path), "sync", "sda1"]) == 0

        kwargs = run.call_args.kwargs
        assert kwargs["policy"] == "balanced"
        assert kwargs["mount_point"] is None


class TestInspectBranches:
    """inspect 命令分支测试"""

    def test_missing_path_returns_two(self, tmp_path):
        config = make_config(tmp_path)
        assert (
            main(
                ["--config", str(config.config_path), "inspect", str(tmp_path / "缺失")]
            )
            == 2
        )

    def test_no_candidate_mounts_returns_one(self, tmp_path):
        config = make_config(tmp_path)
        with patch(
            "nas_photosync.cli.commands.sync.list_candidate_volumes",
            return_value=[],
        ):
            assert main(["--config", str(config.config_path), "inspect"]) == 1

    def test_config_failure_returns_two(self, tmp_path):
        with patch.object(
            sync_module, "get_config", side_effect=RuntimeError("bad config")
        ):
            assert main(["inspect", str(tmp_path)]) == 2

    def test_json_output(self, tmp_path):
        dcim = tmp_path / "DCIM" / "100NZ502"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.JPG").write_bytes(b"data")

        config = make_config(tmp_path)
        with patch("builtins.print") as output:
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "inspect",
                        str(tmp_path),
                        "--json",
                    ]
                )
                == 0
            )

        payload = json.loads(output.call_args.args[0])
        assert payload["volumes"][0]["balanced"]["is_camera"] is True

    def test_verbose_text_output(self, tmp_path, capsys):
        dcim = tmp_path / "DCIM" / "100NZ502"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.JPG").write_bytes(b"data")

        config = make_config(tmp_path)
        assert (
            main(
                [
                    "--config",
                    str(config.config_path),
                    "inspect",
                    str(tmp_path),
                    "--verbose",
                ]
            )
            == 0
        )

        assert "卡片标识" in capsys.readouterr().out


class TestVerdictPayload:
    """inspect JSON 片段构造测试"""

    def test_disk_usage_failure_returns_none(self, tmp_path):
        verdict = CardVerdict(
            is_camera=True,
            policy="balanced",
            reason="dcf_media",
            mount_point=tmp_path,
            exif=ExifInfo(
                make="NIKON",
                model="Z50",
                datetime_original=datetime(2026, 12, 1, 17, 12, 30),
            ),
        )
        card = CardIdentity(
            card_id="linux-uuid:test",
            source="linux_uuid",
            reliable=True,
        )

        with (
            patch("nas_photosync.cli.output.inspect_card", return_value=verdict),
            patch("nas_photosync.cli.output.identify_card", return_value=card),
            patch(
                "nas_photosync.cli.output.shutil.disk_usage",
                side_effect=OSError("denied"),
            ),
        ):
            payload = _verdict_payload(tmp_path, "balanced")

        assert payload["total_bytes"] is None
        assert payload["free_bytes"] is None
        assert payload["exif"]["datetime_original"] == "2026-12-01T17:12:30"


class TestLockedDecorator:
    """命令锁装饰器测试"""

    def test_lock_busy_returns_one(self, tmp_path, caplog):
        """锁被占用时记录错误并返回 1"""
        import logging

        config = make_config(tmp_path)
        calls: list[str] = []

        @_locked(blocking=False)
        def command(_args):
            calls.append("called")
            return 0

        args = argparse.Namespace(config=str(config.config_path))
        with operation_lock(config.lock_path, blocking=False):
            with caplog.at_level(logging.ERROR):
                assert command(args) == 1

        assert calls == []
        assert "Another NAS PhotoSync operation is running" in caplog.text

    def test_decorated_command_runs_normally(self, tmp_path):
        """无锁冲突时执行原命令"""
        config = make_config(tmp_path)

        @_locked(blocking=False)
        def command(_args):
            return 9

        assert command(argparse.Namespace(config=str(config.config_path))) == 9

    def test_reconcile_uses_decorator(self, tmp_path):
        """真实维护命令仍受锁装饰器保护"""
        config = make_config(tmp_path)
        args = argparse.Namespace(config=str(config.config_path))
        with (
            patch(
                "nas_photosync.cli.commands.maintenance.get_config",
                return_value=config,
            ),
            patch("nas_photosync.cli.commands.maintenance.setup_logging"),
            patch("nas_photosync.cli.commands.maintenance.build_runtime") as runtime,
        ):
            runtime.return_value.__enter__.return_value = MagicMock()
            runtime.return_value.__exit__.return_value = False
            entered = runtime.return_value.__enter__.return_value
            entered.backend.check_known_host.return_value = False
            assert cmd_reconcile(args) == 1


class TestMaintenanceBranches:
    """维护命令条件分支测试"""

    def test_reconcile_without_missing_files(self, tmp_path):
        """没有缺失文件时不输出省略行"""
        config = make_config(tmp_path)
        runtime = MagicMock()
        runtime.__enter__.return_value = runtime
        runtime.__exit__.return_value = False
        runtime.backend.check_known_host.return_value = True
        runtime.backend.list_files.return_value = []
        runtime.store.status_counts.return_value = {}
        runtime.store.get_missing.return_value = []

        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ):
            assert main(["--config", str(config.config_path), "reconcile"]) == 0

    def test_audit_hash_without_adopt(self, tmp_path):
        """audit --hash 未加 --adopt 时不迁移"""
        config = make_config(tmp_path)
        runtime = MagicMock()
        runtime.__enter__.return_value = runtime
        runtime.__exit__.return_value = False
        runtime.backend.check_known_host.return_value = True
        runtime.store.list_segments.return_value = []
        runtime.backend.hash_files.return_value = {"a.jpg": "hash-a"}
        runtime.store.all_locations.return_value = [{"name": "a.jpg", "hash": "hash-a"}]

        with (
            patch(
                "nas_photosync.cli.commands.maintenance.build_runtime",
                return_value=runtime,
            ),
            patch(
                "nas_photosync.cli.commands.maintenance.adopt_unknown_from_nas"
            ) as adopt_mock,
        ):
            assert main(["--config", str(config.config_path), "audit", "--hash"]) == 0

        adopt_mock.assert_not_called()

    def test_inspect_scans_candidate_mounts(self, tmp_path):
        """未指定路径时扫描候选挂载点"""
        dcim = tmp_path / "DCIM" / "100NZ502"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.JPG").write_bytes(b"data")
        config = make_config(tmp_path)

        with patch.object(
            sync_module,
            "list_candidate_volumes",
            return_value=[VolumeInfo(tmp_path, discovery="fs")],
        ):
            assert main(["--config", str(config.config_path), "inspect"]) == 0
