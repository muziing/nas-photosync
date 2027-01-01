"""
命令行入口测试
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from nas_photosync.app.config import Config
from nas_photosync.cli import build_parser, main
from nas_photosync.cli.output import _ensure_known_host, _print_status
from nas_photosync.core.filenames import InvalidHostIdError
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.platforms.locking import operation_lock


def _fake_runtime() -> MagicMock:
    """构造可作为上下文管理器使用的 runtime mock"""
    runtime = MagicMock()
    runtime.__enter__.return_value = runtime
    runtime.__exit__.return_value = False
    runtime.store.status_counts.return_value = {}
    runtime.store.list_segments.return_value = []
    runtime.store.get_recent_photos.return_value = []
    return runtime


class TestCLI:
    """CLI 解析测试"""

    def test_build_parser(self):
        """基础子命令解析"""
        parser = build_parser()
        args = parser.parse_args(["sync", "sda1"])
        assert args.command == "sync"
        assert args.device == "sda1"

    def test_version_flag_prints_package_version(self, capsys):
        """--version 输出稳定版本首行、版权与许可证声明并以 0 退出"""
        import nas_photosync

        with pytest.raises(SystemExit) as exc_info:
            build_parser().parse_args(["--version"])

        assert exc_info.value.code == 0
        text = capsys.readouterr().out
        assert text.startswith(f"nasphotosync {nas_photosync.__version__}\n")
        assert "Copyright" in text
        assert "License: GPL-3.0-or-later" in text
        assert "NO WARRANTY" in text

    def test_license_flag_prints_license_notice(self, capsys):
        """--license 输出 GPL 简短声明与完整许可证链接并以 0 退出"""
        with pytest.raises(SystemExit) as exc_info:
            build_parser().parse_args(["--license"])

        assert exc_info.value.code == 0
        text = capsys.readouterr().out
        assert "License: GPL-3.0-or-later" in text
        assert "GNU General Public License" in text
        assert "Full license text:" in text
        assert "https://github.com/muziing/nas-photosync/blob/master/LICENSE" in text

    def test_license_flag_exits_before_config_load(self, capsys):
        """--license 不加载配置、不触发默认 sync"""
        with patch("nas_photosync.cli.context.Config") as config_mock:
            with pytest.raises(SystemExit) as exc_info:
                main(["--license"])

        assert exc_info.value.code == 0
        config_mock.assert_not_called()
        assert "GPL-3.0-or-later" in capsys.readouterr().out

    def test_default_sync_with_config_before_command(self):
        """--config 在子命令之前"""
        with patch("nas_photosync.cli.parser.cmd_sync", return_value=7) as command:
            assert main(["--config", "/tmp/test.yaml", "sync"]) == 7
            parsed = command.call_args.args[0]
            assert parsed.config == "/tmp/test.yaml"

    def test_default_sync_without_command(self):
        """只有 --config 时默认执行 sync"""
        with patch("nas_photosync.cli.parser.cmd_sync", return_value=0) as command:
            assert main(["--config", "/tmp/test.yaml"]) == 0
            parsed = command.call_args.args[0]
            assert parsed.device is None
            assert parsed.config == "/tmp/test.yaml"

    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            ("ledger", "维护本地账本镜像"),
            ("config", "创建或迁移配置文件"),
            ("system", "管理 Linux udev 规则"),
        ],
    )
    def test_group_commands_without_subcommand_show_group_help(
        self, command, expected, capsys
    ):
        """带子命令的中间层级缺少子命令时返回 2 并显示该层级帮助"""
        assert main([command]) == 2
        err = capsys.readouterr().err
        assert expected in err
        assert f"用法: nasphotosync {command}" in err

    def test_invalid_host_id_prints_error_and_returns_2(self, capsys):
        """非法 host_id 配置作为用户错误返回 2，不输出 traceback"""
        with patch(
            "nas_photosync.cli.parser.cmd_sync",
            side_effect=InvalidHostIdError("invalid host_id '../evil'"),
        ):
            assert main(["--config", "/tmp/test.yaml", "sync"]) == 2
        err = capsys.readouterr().err
        assert "invalid host_id" in err
        assert "Traceback" not in err

    def _make_invalid_sftp_config(self, tmp_path) -> Config:
        """创建因显式关闭主机密钥校验而非法的 SFTP 配置"""
        config = self._make_config(tmp_path)
        config._config["destination"]["sftp"]["strict_host_key_checking"] = False
        config.save()
        return config

    @pytest.mark.parametrize(
        "command",
        [
            ["status"],
            ["ledger", "pull"],
            ["audit"],
            ["reconcile"],
        ],
    )
    def test_invalid_target_config_returns_two_without_traceback(
        self, tmp_path, capsys, command
    ):
        """非法目标后端配置在维护命令中返回 2 且不输出堆栈"""
        config = self._make_invalid_sftp_config(tmp_path)
        code = main(["--config", str(config.config_path), *command])
        captured = capsys.readouterr()
        assert code == 2
        assert "strict_host_key_checking" in captured.err
        assert "Traceback" not in captured.err + captured.out

    def test_sync_invalid_target_config_returns_two_without_traceback(
        self, tmp_path, capsys
    ):
        """同步遇到非法目标后端配置时返回 2 且不输出堆栈"""
        config = self._make_invalid_sftp_config(tmp_path)
        card = tmp_path / "card"
        card.mkdir()
        code = main(
            [
                "--config",
                str(config.config_path),
                "sync",
                "--mount-point",
                str(card),
            ]
        )
        captured = capsys.readouterr()
        assert code == 2
        assert "strict_host_key_checking" in captured.err
        assert "Traceback" not in captured.err + captured.out

    @pytest.mark.skipif(os.name != "posix", reason="需要 POSIX 符号链接语义")
    def test_symlink_lock_path_returns_one_without_traceback(self, tmp_path, capsys):
        """符号链接锁路径在维护命令中安全失败且不输出堆栈"""
        config = self._make_config(tmp_path)
        config.lock_path.parent.mkdir(mode=0o700, exist_ok=True)
        victim = tmp_path / "victim"
        victim.write_text("keep\n", encoding="utf-8")
        config.lock_path.symlink_to(victim)

        code = main(["--config", str(config.config_path), "status"])

        captured = capsys.readouterr()
        assert code == 1
        assert "Cannot use lock file" in captured.out
        assert "Traceback" not in captured.err + captured.out
        assert victim.read_text(encoding="utf-8") == "keep\n"

    @pytest.mark.skipif(os.name != "posix", reason="需要 POSIX 符号链接语义")
    @pytest.mark.parametrize("as_json", [False, True])
    def test_sync_symlink_lock_path_returns_one_without_traceback(
        self, tmp_path, capsys, as_json
    ):
        """同步遇到符号链接锁路径时返回 1，JSON 模式保持合法输出"""
        config = self._make_config(tmp_path)
        config.lock_path.parent.mkdir(mode=0o700, exist_ok=True)
        victim = tmp_path / "victim"
        victim.write_text("keep\n", encoding="utf-8")
        config.lock_path.symlink_to(victim)
        card = tmp_path / "card"
        card.mkdir()
        args = [
            "--config",
            str(config.config_path),
            "sync",
            "--mount-point",
            str(card),
        ]
        if as_json:
            args.append("--json")

        code = main(args)

        captured = capsys.readouterr()
        assert code == 1
        assert "Traceback" not in captured.err + captured.out
        if as_json:
            payload = json.loads(captured.out)
            assert payload["status"] == "error"
            assert payload["exit_code"] == 1
            assert "lock" in payload["detail"].lower()
        else:
            assert "Cannot use lock file" in captured.err
        assert victim.read_text(encoding="utf-8") == "keep\n"

    def test_sync_fails_fast_when_lock_busy(self, tmp_path):
        """已有操作持锁时，sync 非阻塞并返回错误"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
        config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
        config.save()

        with (
            operation_lock(config.lock_path, blocking=False),
            patch("nas_photosync.cli.commands.sync.run") as run_mock,
        ):
            result = main(["--config", str(config.config_path), "sync"])

        assert result == 1
        run_mock.assert_not_called()

    def test_sync_udev_lock_busy_is_benign(self, tmp_path):
        """udev 模式锁冲突返回 0，不执行同步"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
        config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
        config.save()

        with (
            operation_lock(config.lock_path, blocking=False),
            patch("nas_photosync.cli.commands.sync.run") as run_mock,
        ):
            result = main(
                [
                    "--config",
                    str(config.config_path),
                    "sync",
                    "--udev",
                    "sda1",
                ]
            )

        assert result == 0
        run_mock.assert_not_called()

    def test_udev_sync_uses_strict_policy(self, tmp_path):
        """udev 模式显式使用 strict 识别"""
        config = self._make_config(tmp_path)
        with patch(
            "nas_photosync.cli.commands.sync.run",
            return_value=SyncResult(status=SyncStatus.NOT_CAMERA_CARD, benign=True),
        ) as run_mock:
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "sync",
                        "--udev",
                        "sda1",
                    ]
                )
                == 0
            )

        assert run_mock.call_args.kwargs["policy"] == "strict"
        assert run_mock.call_args.kwargs["udev_mode"] is True

    def test_inspect_specific_path(self, tmp_path):
        """inspect 指定路径时只读输出判定"""
        dcim = tmp_path / "DCIM" / "100NZ502"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.JPG").write_bytes(b"x")

        assert main(["inspect", str(tmp_path)]) == 0

    def _make_config(self, tmp_path) -> Config:
        """创建带隔离数据目录的配置"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"]["photos_root"] = "/photos"
        config._config["destination"]["ledger_root"] = "/ledger"
        config._config["destination"]["sftp"]["host"] = "nas.local"
        config._config["destination"]["sftp"]["username"] = "user"
        config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
        config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
        config._config["logging"]["file"] = str(tmp_path / "logs" / "nasphotosync.log")
        config.save()
        return config

    def test_sync_success_returns_zero(self, tmp_path):
        """同步成功时 sync 子命令返回 0"""
        config = self._make_config(tmp_path)
        with patch(
            "nas_photosync.cli.commands.sync.run",
            return_value=SyncResult(status=SyncStatus.SUCCESS, uploaded=1),
        ):
            assert main(["--config", str(config.config_path), "sync"]) == 0

    def test_sync_failure_returns_one(self, tmp_path):
        """同步失败时 sync 子命令返回 1"""
        config = self._make_config(tmp_path)
        with patch(
            "nas_photosync.cli.commands.sync.run",
            return_value=SyncResult(
                status=SyncStatus.UPLOAD_FAILED,
                failed=1,
                message="上传失败 1 张照片",
            ),
        ):
            assert main(["--config", str(config.config_path), "sync"]) == 1

    def test_sync_fast_skip_options(self):
        """sync 解析快速跳过参数"""
        parser = build_parser()
        args = parser.parse_args(
            [
                "sync",
                "sda1",
                "--full-hash",
                "--verify-sample",
                "0",
                "--dry-run",
            ]
        )
        assert args.device == "sda1"
        assert args.full_hash is True
        assert args.no_fast_path is False
        assert args.verify_sample == 0
        assert args.dry_run is True

    def test_watch_fast_skip_options(self):
        """watch 解析快速跳过参数"""
        parser = build_parser()
        args = parser.parse_args(["watch", "--no-fast-path", "--verify-sample", "100"])
        assert args.no_fast_path is True
        assert args.verify_sample == 100

    def test_watch_parser_options(self):
        """watch 子命令解析全部参数"""
        parser = build_parser()
        args = parser.parse_args(
            [
                "watch",
                "--timeout",
                "5",
                "--interval",
                "0.5",
                "--mount-point",
                "/mnt/sd",
                "--no-eject",
            ]
        )
        assert args.command == "watch"
        assert args.timeout == 5.0
        assert args.interval == 0.5
        assert args.mount_point == "/mnt/sd"
        assert args.no_eject is True

    def test_watch_passes_options_to_watch_once(self, tmp_path):
        """cmd_watch 把 CLI 参数转换为 watch_once 参数"""
        config = self._make_config(tmp_path)
        mount_point = tmp_path / "sd"
        with patch(
            "nas_photosync.cli.commands.sync.watch_once", return_value=3
        ) as watch_mock:
            result = main(
                [
                    "--config",
                    str(config.config_path),
                    "watch",
                    "--timeout",
                    "5",
                    "--interval",
                    "0.5",
                    "--mount-point",
                    str(mount_point),
                    "--no-eject",
                ]
            )

        assert result == 3
        kwargs = watch_mock.call_args.kwargs
        assert kwargs["timeout"] == 5.0
        assert kwargs["interval"] == 0.5
        assert kwargs["mount_point"] == mount_point
        assert kwargs["eject"] is False

    def test_watch_config_after_subcommand(self, tmp_path):
        """--config 可以放在 watch 子命令之后"""
        config = self._make_config(tmp_path)
        with patch(
            "nas_photosync.cli.commands.sync.watch_once", return_value=0
        ) as watch_mock:
            assert main(["watch", "--config", str(config.config_path)]) == 0

        passed_config = watch_mock.call_args.args[0]
        assert passed_config.config_path == config.config_path
        assert watch_mock.call_args.kwargs["eject"] is None

    def test_watch_config_load_failure_returns_2(self):
        """watch 加载配置失败时返回 2"""
        with patch(
            "nas_photosync.cli.context.Config",
            side_effect=RuntimeError("bad config"),
        ):
            assert main(["watch"]) == 2

    def test_ensure_known_host_failure(self, capsys):
        """known_hosts 缺少主机密钥时打印提示"""
        runtime = MagicMock()
        runtime.backend.check_known_host.return_value = False
        runtime.ssh_config.host = "nas.local"
        runtime.ssh_config.port = 22
        runtime.ssh_config.known_hosts_path = "/tmp/known_hosts"

        assert _ensure_known_host(runtime) is False
        output = capsys.readouterr().out
        assert "known_hosts" in output
        assert "nas.local" in output

    def test_ensure_known_host_success(self):
        """主机密钥存在时直接通过"""
        runtime = MagicMock()
        runtime.backend.check_known_host.return_value = True
        assert _ensure_known_host(runtime) is True

    def test_print_status_outputs_counts_and_recent(self, capsys):
        """状态输出包含计数、段数量和最近记录"""
        runtime = MagicMock()
        runtime.store.status_counts.return_value = {
            "total": 10,
            "processed": 8,
            "forgotten": 0,
            "present": 7,
            "missing": 1,
            "unknown_presence": 2,
        }
        runtime.store.list_segments.return_value = [{"path": "a.jsonl"}]
        runtime.store.get_recent_photos.return_value = [
            {
                "last_event": "uploaded",
                "captured_at_utc": "2026-12-01T09:12:30Z",
                "event_ts": "2026-12-01T09:13:00Z",
                "utc_offset_minutes": 480,
                "name": "photo.jpg",
            }
        ]

        _print_status(runtime)

        output = capsys.readouterr().out
        assert "账本缓存状态" in output
        assert "total: 10" in output
        assert "段数量: 1" in output
        assert "最近记录" in output
        assert "photo.jpg" in output

    def test_status_command_returns_zero(self, tmp_path):
        """status 命令完成账本同步并输出状态"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = True

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            assert main(["--config", str(config.config_path), "status"]) == 0

        runtime.ledger.flush_outbox.assert_called_once()
        runtime.ledger.pull.assert_called_once()

    def test_ledger_pull_command_returns_zero(self, tmp_path):
        """ledger pull 命令输出推送与拉取段数"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = True
        runtime.ledger.flush_outbox.return_value = 1
        runtime.ledger.pull.return_value = 2

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "ledger",
                        "pull",
                    ]
                )
                == 0
            )

        runtime.ledger.pull.assert_called_once_with(force=False)

    def test_status_returns_1_when_host_key_missing(self, tmp_path):
        """status 在主机密钥缺失时返回 1"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = False

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            assert main(["--config", str(config.config_path), "status"]) == 1

    def test_ledger_pull_returns_1_when_host_key_missing(self, tmp_path):
        """ledger pull 在主机密钥缺失时返回 1"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = False

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            assert main(["--config", str(config.config_path), "ledger", "pull"]) == 1

    def test_ledger_import_requires_from_nas(self, tmp_path, capsys):
        """ledger import 未指定 --from-nas 时由参数解析报错并返回 2"""
        config = self._make_config(tmp_path)
        with pytest.raises(SystemExit) as exc_info:
            main(["--config", str(config.config_path), "ledger", "import"])
        assert exc_info.value.code == 2
        err = capsys.readouterr().err
        assert "用法: nasphotosync ledger import" in err
        assert "缺少必需的参数: --from-nas" in err

    def test_audit_adopt_requires_hash(self, tmp_path, capsys):
        """audit --adopt 未配合 --hash 时直接返回 2"""
        config = self._make_config(tmp_path)
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime"
        ) as build_mock:
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "audit",
                        "--adopt",
                    ]
                )
                == 2
            )
        build_mock.assert_not_called()
        err = capsys.readouterr().err
        assert "--adopt 需要与 --hash 一起使用" in err

    def test_restore_requires_hash_or_missing(self, tmp_path):
        """restore 未提供 hash 或 --missing 时返回 2"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime", return_value=runtime
        ):
            assert main(["--config", str(config.config_path), "restore"]) == 2

    def test_ignore_requires_hash_or_path(self, tmp_path):
        """ignore 未提供 hash 或 --path 时返回 2"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime", return_value=runtime
        ):
            assert main(["--config", str(config.config_path), "ignore"]) == 2

    def test_ledger_export_writes_jsonl(self, tmp_path):
        """ledger export 把本地段拼接输出"""
        config = self._make_config(tmp_path)
        local_root = tmp_path / "ledger"
        local_root.mkdir()
        (local_root / "a.jsonl").write_text("line-1\n", encoding="utf-8")
        (local_root / "b.jsonl").write_text("line-2", encoding="utf-8")

        runtime = _fake_runtime()
        runtime.paths.local_root = local_root
        output = tmp_path / "export.jsonl"

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "ledger",
                        "export",
                        "--out",
                        str(output),
                    ]
                )
                == 0
            )

        assert output.read_text(encoding="utf-8") == "line-1\nline-2\n"

    def test_ledger_import_from_nas(self, tmp_path):
        """ledger import --from-nas 调用迁移并输出统计"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = True
        runtime.host_id = "host-1"

        with (
            patch(
                "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
            ),
            patch(
                "nas_photosync.cli.commands.ledger.import_from_nas",
                return_value={"hashes": 1, "events": 2, "segments": 3},
            ) as import_mock,
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "ledger",
                        "import",
                        "--from-nas",
                    ]
                )
                == 0
            )

        import_mock.assert_called_once()
        runtime.store.status_counts.assert_called()

    def test_rebuild_replays_mirror_and_verifies_remote(self, tmp_path):
        """rebuild 回放本地镜像并做远端校验"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = True
        runtime.store.rebuild_from_mirror.return_value = 4
        runtime.ledger.pull.return_value = 2
        runtime.backend.list_files.return_value = [MagicMock(path="a.jpg")]

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            assert main(["--config", str(config.config_path), "rebuild"]) == 0

        runtime.store.rebuild_from_mirror.assert_called_once()
        runtime.ledger.pull.assert_called_once_with(force=True)
        runtime.store.mark_present.assert_called_once_with({"a.jpg"})

    def test_rebuild_without_host_key_only_replays_local(self, tmp_path):
        """rebuild 在主机密钥缺失时只回放本地镜像"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = False
        runtime.store.rebuild_from_mirror.return_value = 3

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            assert main(["--config", str(config.config_path), "rebuild"]) == 0

        runtime.ledger.pull.assert_not_called()

    def test_rebuild_handles_remote_failure(self, tmp_path):
        """rebuild 远端校验失败时仍返回 0"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = True
        runtime.store.rebuild_from_mirror.return_value = 2
        runtime.ledger.pull.side_effect = RuntimeError("remote down")

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            assert main(["--config", str(config.config_path), "rebuild"]) == 0

    def test_reconcile_updates_present_and_lists_missing(self, tmp_path):
        """reconcile 更新 present 并输出 missing 记录"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = True
        runtime.backend.list_files.return_value = [
            MagicMock(path="a.jpg"),
            MagicMock(path="b.jpg"),
        ]
        runtime.store.status_counts.return_value = {"present": 2, "missing": 21}
        runtime.store.get_missing.return_value = [
            {"name": f"m{i}.jpg", "src_name": None, "hash": f"h{i}"} for i in range(21)
        ]

        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime", return_value=runtime
        ):
            assert main(["--config", str(config.config_path), "reconcile"]) == 0

        runtime.store.mark_present.assert_called_once_with({"a.jpg", "b.jpg"})

    def test_audit_without_hash(self, tmp_path):
        """audit 默认只列出账本段和状态"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = True
        runtime.store.list_segments.return_value = [{"path": "a.jsonl", "size": 10}]

        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime", return_value=runtime
        ):
            assert main(["--config", str(config.config_path), "audit"]) == 0

        runtime.backend.hash_files.assert_not_called()

    def test_audit_with_hash_and_adopt(self, tmp_path):
        """audit --hash --adopt 汇总缺失/变化/未登记并采纳"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = True
        runtime.store.list_segments.return_value = []
        runtime.backend.hash_files.return_value = {
            "a.jpg": "hash-a",
            "b.jpg": "hash-b",
            "d.jpg": "hash-d",
        }
        runtime.store.all_locations.return_value = [
            {"name": "a.jpg", "hash": "hash-a"},
            {"name": "b.jpg", "hash": "old-hash"},
            {"name": "c.jpg", "hash": "hash-c"},
        ]
        runtime.host_id = "host-1"

        with (
            patch(
                "nas_photosync.cli.commands.maintenance.build_runtime",
                return_value=runtime,
            ),
            patch(
                "nas_photosync.cli.commands.maintenance.adopt_unknown_from_nas",
                return_value={"hashes": 3, "events": 1, "segments": 1},
            ) as adopt_mock,
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "audit",
                        "--hash",
                        "--adopt",
                    ]
                )
                == 0
            )

        adopt_mock.assert_called_once()
        kwargs = adopt_mock.call_args.kwargs
        assert kwargs["unknown_hashes"] == {"d.jpg": "hash-d"}
        assert kwargs["scanned_hashes"] == {
            "a.jpg": "hash-a",
            "b.jpg": "hash-b",
            "d.jpg": "hash-d",
        }

    def test_audit_with_hash_and_adopt_without_unknown_skips_adopt(self, tmp_path):
        """没有未登记文件时 --adopt 不调用采纳逻辑"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = True
        runtime.store.all_locations.return_value = [{"name": "a.jpg", "hash": "hash-a"}]
        runtime.backend.hash_files.return_value = {"a.jpg": "hash-a"}
        runtime.host_id = "host-1"

        with (
            patch(
                "nas_photosync.cli.commands.maintenance.build_runtime",
                return_value=runtime,
            ),
            patch(
                "nas_photosync.cli.commands.maintenance.adopt_unknown_from_nas"
            ) as adopt_mock,
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "audit",
                        "--hash",
                        "--adopt",
                    ]
                )
                == 0
            )

        adopt_mock.assert_not_called()

    def test_restore_by_hash(self, tmp_path):
        """restore <hash> 写入 forgotten 事件"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.host_id = "host-1"
        runtime.store.next_rev.return_value = 2

        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime", return_value=runtime
        ):
            assert main(["--config", str(config.config_path), "restore", "a" * 64]) == 0

        events = runtime.ledger.append.call_args.args[0]
        assert events[0].hash == "a" * 64

    def test_restore_missing_requires_yes(self, tmp_path):
        """restore --missing 未加 --yes 时返回 2"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()

        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime", return_value=runtime
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "restore",
                        "--missing",
                    ]
                )
                == 2
            )

    def test_restore_missing_with_yes(self, tmp_path):
        """restore --missing --yes 批量恢复"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.host_id = "host-1"
        runtime.store.next_rev.return_value = 1
        runtime.store.get_missing.return_value = [
            {"hash": "a" * 64},
            {"hash": "b" * 64},
        ]

        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime", return_value=runtime
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "restore",
                        "--missing",
                        "--yes",
                    ]
                )
                == 0
            )

        assert len(runtime.ledger.append.call_args.args[0]) == 2

    def test_restore_no_events_returns_zero(self, tmp_path):
        """restore --missing --yes 但无记录时返回 0"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.store.get_missing.return_value = []

        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime", return_value=runtime
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "restore",
                        "--missing",
                        "--yes",
                    ]
                )
                == 0
            )

        runtime.ledger.append.assert_not_called()

    def test_ignore_by_path_computes_hash(self, tmp_path):
        """ignore --path 计算文件哈希并写入 ignored 事件"""
        config = self._make_config(tmp_path)
        target = tmp_path / "photo.jpg"
        payload = b"photo-bytes"
        target.write_bytes(payload)
        expected = hashlib.sha256(payload).hexdigest()

        runtime = _fake_runtime()
        runtime.host_id = "host-1"
        runtime.store.next_rev.return_value = 1

        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime", return_value=runtime
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "ignore",
                        "--path",
                        str(target),
                    ]
                )
                == 0
            )

        event = runtime.ledger.append.call_args.args[0][0]
        assert event.hash == expected
        assert event.name == "photo.jpg"
        assert event.size == len(payload)

    def test_ignore_by_hash(self, tmp_path):
        """ignore <hash> 直接写入事件"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.host_id = "host-1"
        runtime.store.next_rev.return_value = 1

        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime", return_value=runtime
        ):
            assert main(["--config", str(config.config_path), "ignore", "a" * 64]) == 0

        event = runtime.ledger.append.call_args.args[0][0]
        assert event.hash == "a" * 64

    @pytest.mark.parametrize(
        "command",
        [
            ["ledger", "import", "--from-nas"],
            ["reconcile"],
            ["audit"],
        ],
    )
    def test_commands_return_1_when_host_key_missing(self, tmp_path, command):
        """需要 NAS 的命令在主机密钥缺失时返回 1"""
        config = self._make_config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = False

        with (
            patch(
                "nas_photosync.cli.commands.ledger.build_runtime",
                return_value=runtime,
            ),
            patch(
                "nas_photosync.cli.commands.maintenance.build_runtime",
                return_value=runtime,
            ),
        ):
            assert main(["--config", str(config.config_path), *command]) == 1

    def test_module_entrypoint_propagates_exit_code(self):
        """python -m nas_photosync 应透传 CLI 返回码"""
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "nas_photosync", "ledger"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        assert result.returncode == 2


class TestMaintenanceLedgerFailures:
    """维护命令遇到账本推送或远程命令失败时的行为"""

    def _config(self, tmp_path: Path):
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
        config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
        config.save()
        return config

    def test_restore_push_failure_is_reported_without_traceback(self, tmp_path, capsys):
        """restore 推送失败时返回 1 并提示事件已保留在 outbox"""
        from nas_photosync.ledger.client import LedgerPushError

        config = self._config(tmp_path)
        runtime = _fake_runtime()
        runtime.host_id = "host-1"
        runtime.store.next_rev.return_value = 1
        runtime.ledger.append.side_effect = LedgerPushError("offline")
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ):
            code = main(["--config", str(config.config_path), "restore", "a" * 64])
        assert code == 1
        output = capsys.readouterr().out
        assert "outbox" in output
        assert "Traceback" not in output

    def test_ignore_push_failure_is_reported_without_traceback(self, tmp_path, capsys):
        """ignore 推送失败时返回 1 并提示事件已保留在 outbox"""
        from nas_photosync.ledger.client import LedgerPushError

        config = self._config(tmp_path)
        runtime = _fake_runtime()
        runtime.host_id = "host-1"
        runtime.store.next_rev.return_value = 1
        runtime.ledger.append.side_effect = LedgerPushError("offline")
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ):
            code = main(["--config", str(config.config_path), "ignore", "a" * 64])
        assert code == 1
        output = capsys.readouterr().out
        assert "outbox" in output
        assert "Traceback" not in output

    def test_restore_revision_limit_is_reported_without_traceback(
        self, tmp_path, capsys
    ):
        """restore 达到 rev 上限时返回 1 且不输出堆栈"""
        from nas_photosync.core.events import RevisionLimitError

        config = self._config(tmp_path)
        runtime = _fake_runtime()
        runtime.host_id = "host-1"
        runtime.store.next_rev.side_effect = RevisionLimitError("limit")
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ):
            code = main(["--config", str(config.config_path), "restore", "a" * 64])
        assert code == 1
        output = capsys.readouterr().out
        assert ("revision limit" in output) or ("修订号" in output)
        assert "Traceback" not in output
        runtime.ledger.append.assert_not_called()

    def test_ignore_revision_limit_is_reported_without_traceback(
        self, tmp_path, capsys
    ):
        """ignore 达到 rev 上限时返回 1 且不输出堆栈"""
        from nas_photosync.core.events import RevisionLimitError

        config = self._config(tmp_path)
        runtime = _fake_runtime()
        runtime.host_id = "host-1"
        runtime.store.next_rev.side_effect = RevisionLimitError("limit")
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ):
            code = main(["--config", str(config.config_path), "ignore", "a" * 64])
        assert code == 1
        output = capsys.readouterr().out
        assert ("revision limit" in output) or ("修订号" in output)
        assert "Traceback" not in output
        runtime.ledger.append.assert_not_called()

    def test_import_remote_failure_returns_one(self, tmp_path, capsys):
        """ledger import 远程命令失败时返回 1，不抛出堆栈"""
        config = self._config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = True
        with (
            patch(
                "nas_photosync.cli.commands.ledger.build_runtime",
                return_value=runtime,
            ),
            patch(
                "nas_photosync.cli.commands.ledger.import_from_nas",
                side_effect=RuntimeError("Remote command failed"),
            ),
        ):
            code = main(
                ["--config", str(config.config_path), "ledger", "import", "--from-nas"]
            )
        assert code == 1
        output = capsys.readouterr().out
        assert ("Import failed" in output) or ("导入失败" in output)
        assert "Traceback" not in output

    def test_audit_adopt_failure_returns_one(self, tmp_path, capsys):
        """audit --adopt 远程失败时返回 1，不抛出堆栈"""
        config = self._config(tmp_path)
        runtime = _fake_runtime()
        runtime.backend.check_known_host.return_value = True
        runtime.ledger.pull.return_value = 0
        runtime.store.list_segments.return_value = []
        runtime.store.all_locations.return_value = []
        runtime.backend.hash_files.return_value = {"unknown.JPG": "b" * 64}
        with (
            patch(
                "nas_photosync.cli.commands.maintenance.build_runtime",
                return_value=runtime,
            ),
            patch(
                "nas_photosync.cli.commands.maintenance.adopt_unknown_from_nas",
                side_effect=RuntimeError("Remote command failed"),
            ),
        ):
            code = main(
                ["--config", str(config.config_path), "audit", "--hash", "--adopt"]
            )
        assert code == 1
        output = capsys.readouterr().out
        assert ("Adoption failed" in output) or ("采纳失败" in output)
        assert "Traceback" not in output


def test_audit_invalid_filters_return_two(tmp_path):
    """非法的 --since / --max-size 在访问 NAS 前失败"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    with patch("nas_photosync.cli.commands.maintenance.build_runtime") as build_mock:
        assert (
            main(
                [
                    "--config",
                    str(config.config_path),
                    "audit",
                    "--hash",
                    "--since",
                    "bad-date",
                ]
            )
            == 2
        )
        assert (
            main(
                [
                    "--config",
                    str(config.config_path),
                    "audit",
                    "--hash",
                    "--max-size",
                    "0",
                ]
            )
            == 2
        )
    build_mock.assert_not_called()


def test_audit_passes_filters_to_backend_and_adopt(tmp_path):
    """--media/--since/--max-size 传给哈希并限制 adopt"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    runtime = _fake_runtime()
    runtime.backend.check_known_host.return_value = True
    runtime.backend.hash_files.return_value = {
        "2026-12/a.JPG": "hash-a",
        "2026-12/b.JPG": "hash-b",
    }
    runtime.store.audit_locations.return_value = [
        {
            "hash": "hash-a",
            "name": "2026-12/a.JPG",
            "captured_at_utc": "2026-12-01T00:00:00Z",
            "size": 100,
        }
    ]
    runtime.host_id = "host-1"

    with (
        patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ),
        patch(
            "nas_photosync.cli.commands.maintenance.adopt_unknown_from_nas",
            return_value={"hashes": 2, "events": 1, "segments": 1},
        ) as adopt_mock,
    ):
        assert (
            main(
                [
                    "--config",
                    str(config.config_path),
                    "audit",
                    "--hash",
                    "--adopt",
                    "--media",
                    "photos",
                    "--since",
                    "2026-12-01",
                    "--max-size",
                    "1K",
                ]
            )
            == 0
        )

    kwargs = runtime.backend.hash_files.call_args.kwargs
    assert kwargs["extensions"] is not None
    assert kwargs["since"] is not None
    assert kwargs["max_size"] == 1024
    adopt_kwargs = adopt_mock.call_args.kwargs
    assert adopt_kwargs["unknown_hashes"] == {"2026-12/b.JPG": "hash-b"}
    assert adopt_kwargs["scanned_hashes"] == {
        "2026-12/a.JPG": "hash-a",
        "2026-12/b.JPG": "hash-b",
    }


def test_audit_reports_filtered_locations(tmp_path, capsys):
    """被 --media 过滤掉的账本位置会显示数量"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    runtime = _fake_runtime()
    runtime.backend.check_known_host.return_value = True
    runtime.backend.hash_files.return_value = {}
    runtime.store.audit_locations.return_value = [
        {
            "hash": "hash-v",
            "name": "2026-12/video.MP4",
            "captured_at_utc": "2026-12-01T00:00:00Z",
            "size": 100,
        }
    ]

    with patch(
        "nas_photosync.cli.commands.maintenance.build_runtime",
        return_value=runtime,
    ):
        assert (
            main(
                [
                    "--config",
                    str(config.config_path),
                    "--lang",
                    "zh-Hans",
                    "audit",
                    "--hash",
                    "--media",
                    "photos",
                ]
            )
            == 0
        )
    assert "被过滤的账本位置: 1" in capsys.readouterr().out


class TestCliNumericValidation:
    """CLI 数值参数对 NaN/Infinity/负数/超大值的拒绝"""

    @pytest.mark.parametrize(
        ("option", "value"),
        [
            ("--timeout", "nan"),
            ("--timeout", "inf"),
            ("--timeout", "-inf"),
            ("--timeout", "1e999"),
            ("--timeout", "-1"),
            ("--timeout", "abc"),
            ("--timeout", str(10**400)),
            ("--interval", "nan"),
            ("--interval", "inf"),
            ("--interval", "1e999"),
            ("--interval", "0"),
            ("--interval", "-1"),
            ("--interval", "abc"),
            ("--interval", str(10**400)),
        ],
    )
    def test_watch_numeric_options_reject_invalid(self, option, value, capsys):
        """watch 的 --timeout/--interval 拒绝非有限、负数、0 间隔与超大值"""
        parser = build_parser()
        with pytest.raises(SystemExit) as exc_info:
            parser.parse_args(["watch", option, value])
        assert exc_info.value.code == 2
        assert option in capsys.readouterr().err

    @pytest.mark.parametrize("value", ["abc", "-1", str(10**400), str(2**31)])
    @pytest.mark.parametrize("command", ["sync", "watch"])
    def test_verify_sample_rejects_invalid(self, command, value, capsys):
        """--verify-sample 拒绝负数和超大整数"""
        parser = build_parser()
        with pytest.raises(SystemExit) as exc_info:
            parser.parse_args([command, "--verify-sample", value])
        assert exc_info.value.code == 2
        assert "--verify-sample" in capsys.readouterr().err

    def test_watch_numeric_options_accept_boundaries(self):
        """合法边界值可正常解析"""
        parser = build_parser()
        args = parser.parse_args(
            ["watch", "--timeout", "0", "--interval", "0.001", "--verify-sample", "0"]
        )
        assert args.timeout == 0.0
        assert args.interval == 0.001
        assert args.verify_sample == 0


@pytest.mark.parametrize("bad_size", ["0", "-1", "9" * 400 + "G"])
def test_audit_invalid_max_size_returns_two_without_runtime(tmp_path, bad_size):
    """audit 的超大/非法 --max-size 在访问 NAS 前返回 2"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    with patch("nas_photosync.cli.commands.maintenance.build_runtime") as build_mock:
        assert (
            main(
                [
                    "--config",
                    str(config.config_path),
                    "audit",
                    "--hash",
                    "--max-size",
                    bad_size,
                ]
            )
            == 2
        )
    build_mock.assert_not_called()
