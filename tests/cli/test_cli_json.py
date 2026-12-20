"""
CLI 机器可读输出测试

覆盖 ``sync --json`` 与 ``status --json`` 的固定 schema、退出码、锁冲突，
以及日志不污染 stdout 的约束。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from nas_photosync.app.config import Config
from nas_photosync.cli import build_parser, main
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.platforms.locking import operation_lock

SYNC_KEYS = {
    "status",
    "uploaded",
    "failed",
    "verified",
    "size_only",
    "mount_point",
    "detail",
    "exit_code",
}

STATUS_KEYS = {"status", "counts", "segments", "recent", "detail"}

COUNT_KEYS = {
    "total",
    "processed",
    "forgotten",
    "present",
    "missing",
    "unknown_presence",
}


def make_config(tmp_path: Path) -> Config:
    """创建带隔离状态目录的配置"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
    config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
    config._config["logging"]["file"] = str(tmp_path / "logs" / "nasphotosync.log")
    config.save()
    return config


def read_json(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """读取 stdout 并解析为 JSON 对象"""
    captured = capsys.readouterr()
    return json.loads(captured.out)


def make_runtime() -> MagicMock:
    """构造可作为上下文管理器使用的 runtime mock"""
    runtime = MagicMock()
    runtime.__enter__.return_value = runtime
    runtime.__exit__.return_value = False
    runtime.backend.check_known_host.return_value = True
    runtime.store.status_counts.return_value = {
        "total": 10,
        "processed": 8,
        "forgotten": 1,
        "present": 7,
        "missing": 2,
        "unknown_presence": 1,
    }
    runtime.store.list_segments.return_value = [{"path": "a"}, {"path": "b"}]
    runtime.store.get_recent_photos.return_value = [
        {
            "last_event": "uploaded",
            "taken_at": "2026-12-01T09:12:30Z",
            "event_ts": "2026-12-01T09:13:00Z",
            "tz": "Asia/Shanghai",
            "name": "photo.jpg",
        }
    ]
    return runtime


class TestSyncJson:
    """``sync --json`` 输出"""

    def test_parser_accepts_json_flag(self):
        """sync 与 status 都注册了 --json"""
        parser = build_parser()
        assert parser.parse_args(["sync", "--json"]).json is True
        assert parser.parse_args(["status", "--json"]).json is True

    def test_success_schema_and_exit_code(self, tmp_path, capsys):
        """成功时输出固定 schema，退出码保持 0"""
        config = make_config(tmp_path)
        result = SyncResult(
            status=SyncStatus.SUCCESS,
            uploaded=2,
            verified=1,
            size_only=1,
            mount_point=tmp_path / "card",
        )

        with patch("nas_photosync.cli.commands.sync.run", return_value=result):
            code = main(["--config", str(config.config_path), "sync", "--json"])

        payload = read_json(capsys)
        assert code == 0
        assert set(payload) == SYNC_KEYS
        assert payload["status"] == "success"
        assert payload["uploaded"] == 2
        assert payload["failed"] == 0
        assert payload["verified"] == 1
        assert payload["size_only"] == 1
        assert payload["mount_point"] == str(tmp_path / "card")
        assert payload["detail"] == ""
        assert payload["exit_code"] == 0

    def test_ejected_is_internal_and_not_in_json_schema(self, tmp_path, capsys):
        """ejected 是内部字段，不加入 sync --json 输出 schema"""
        config = make_config(tmp_path)
        result = SyncResult(
            status=SyncStatus.SUCCESS,
            uploaded=1,
            mount_point=tmp_path / "card",
            ejected=True,
        )

        with patch("nas_photosync.cli.commands.sync.run", return_value=result):
            code = main(["--config", str(config.config_path), "sync", "--json"])

        payload = read_json(capsys)
        assert code == 0
        assert set(payload) == SYNC_KEYS
        assert "ejected" not in payload

    def test_failure_keeps_exit_code_and_detail(self, tmp_path, capsys):
        """上传失败时输出失败状态与 detail，退出码仍为 1"""
        config = make_config(tmp_path)
        result = SyncResult(
            status=SyncStatus.UPLOAD_FAILED,
            uploaded=1,
            failed=2,
            message="Upload failed for 2 photos",
            detail="1 source file(s) changed during sync",
        )

        with patch("nas_photosync.cli.commands.sync.run", return_value=result):
            code = main(["--config", str(config.config_path), "sync", "--json"])

        payload = read_json(capsys)
        assert code == 1
        assert payload["status"] == "upload_failed"
        assert payload["failed"] == 2
        assert payload["detail"] == "1 source file(s) changed during sync"
        assert payload["exit_code"] == 1

    @pytest.mark.parametrize(
        ("status", "exit_code"),
        [
            (SyncStatus.NO_PHOTOS, 0),
            (SyncStatus.NOT_CAMERA_CARD, 1),
            (SyncStatus.TARGET_UNWRITABLE, 1),
            (SyncStatus.TARGET_UNSUPPORTED, 1),
            (SyncStatus.SOURCE_CHANGED, 1),
            (SyncStatus.LOCAL_CACHE_FULL, 1),
        ],
    )
    def test_status_values_are_stable(self, tmp_path, capsys, status, exit_code):
        """关键状态都使用枚举值，退出码与进程一致"""
        config = make_config(tmp_path)

        with patch(
            "nas_photosync.cli.commands.sync.run",
            return_value=SyncResult(status=status),
        ):
            code = main(["--config", str(config.config_path), "sync", "--json"])

        payload = read_json(capsys)
        assert code == exit_code
        assert payload["status"] == status.value
        assert payload["exit_code"] == exit_code

    def test_lock_busy_manual_returns_json(self, tmp_path, capsys):
        """手动模式锁冲突输出 lock_busy 并返回 1"""
        config = make_config(tmp_path)

        with (
            operation_lock(config.lock_path, blocking=False),
            patch("nas_photosync.cli.commands.sync.run") as run_mock,
        ):
            code = main(["--config", str(config.config_path), "sync", "--json"])

        payload = read_json(capsys)
        assert code == 1
        assert payload["status"] == "lock_busy"
        assert payload["exit_code"] == 1
        assert payload["mount_point"] is None
        assert payload["detail"]
        run_mock.assert_not_called()

    def test_lock_busy_udev_is_benign(self, tmp_path, capsys):
        """udev 模式锁冲突输出 lock_busy 但退出码为 0"""
        config = make_config(tmp_path)

        with (
            operation_lock(config.lock_path, blocking=False),
            patch("nas_photosync.cli.commands.sync.run") as run_mock,
        ):
            code = main(
                [
                    "--config",
                    str(config.config_path),
                    "sync",
                    "--udev",
                    "--json",
                    "sda1",
                ]
            )

        payload = read_json(capsys)
        assert code == 0
        assert payload["status"] == "lock_busy"
        assert payload["exit_code"] == 0
        run_mock.assert_not_called()

    def test_explicit_mount_point_is_echoed(self, tmp_path, capsys):
        """显式挂载点写入 mount_point 字段"""
        config = make_config(tmp_path)
        card = tmp_path / "card"
        card.mkdir()

        with patch(
            "nas_photosync.cli.commands.sync.run",
            return_value=SyncResult(status=SyncStatus.SUCCESS, mount_point=card),
        ):
            main(
                [
                    "--config",
                    str(config.config_path),
                    "sync",
                    "--mount-point",
                    str(card),
                    "--json",
                ]
            )

        payload = read_json(capsys)
        assert payload["mount_point"] == str(card)

    def test_stdout_contains_only_json(self, tmp_path, capsys, caplog):
        """日志走 stderr/日志文件，stdout 只有单个 JSON 对象"""
        config = make_config(tmp_path)

        with (
            caplog.at_level("ERROR"),
            patch(
                "nas_photosync.cli.commands.sync.run",
                return_value=SyncResult(
                    status=SyncStatus.UPLOAD_FAILED, failed=1, message="failed"
                ),
            ),
        ):
            main(["--config", str(config.config_path), "sync", "--json"])

        # 直接按 JSON 解析成功即证明 stdout 没有混入日志
        payload = read_json(capsys)
        assert payload["status"] == "upload_failed"
        assert any("Sync failed" in record.message for record in caplog.records)


class TestStatusJson:
    """``status --json`` 输出"""

    def test_success_schema(self, tmp_path, capsys):
        """输出计数、段数量和最近记录"""
        config = make_config(tmp_path)
        runtime = make_runtime()

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            code = main(["--config", str(config.config_path), "status", "--json"])

        payload = read_json(capsys)
        assert code == 0
        assert set(payload) == STATUS_KEYS
        assert payload["status"] == "ok"
        assert set(payload["counts"]) == COUNT_KEYS
        assert payload["counts"]["total"] == 10
        assert payload["counts"]["processed"] == 8
        assert payload["segments"] == 2
        assert payload["recent"] == [
            {
                "event": "uploaded",
                "time": "2026-12-01T09:12:30Z",
                "tz": "Asia/Shanghai",
                "name": "photo.jpg",
            }
        ]
        assert payload["detail"] == ""

    def test_recent_record_fallbacks(self, tmp_path, capsys):
        """最近记录缺少时区或名称时输出 null"""
        config = make_config(tmp_path)
        runtime = make_runtime()
        runtime.store.get_recent_photos.return_value = [
            {
                "last_event": "forgotten",
                "taken_at": None,
                "event_ts": "2026-12-01T09:13:00Z",
                "tz": None,
                "name": None,
            }
        ]

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            main(["--config", str(config.config_path), "status", "--json"])

        payload = read_json(capsys)
        assert payload["recent"][0] == {
            "event": "forgotten",
            "time": "2026-12-01T09:13:00Z",
            "tz": None,
            "name": None,
        }

    def test_host_key_missing_outputs_error_json(self, tmp_path, capsys):
        """主机密钥缺失时仍输出 JSON，并从退出码体现失败"""
        config = make_config(tmp_path)
        runtime = make_runtime()
        runtime.backend.check_known_host.return_value = False
        runtime.ssh_config.host = "nas.local"
        runtime.ssh_config.port = 22
        runtime.ssh_config.known_hosts_path = "/tmp/known_hosts"

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            code = main(["--config", str(config.config_path), "status", "--json"])

        payload = read_json(capsys)
        assert code == 1
        assert payload["status"] == "error"
        assert "nas.local:22" in payload["detail"]
        assert payload["counts"]["total"] == 10
        runtime.ledger.pull.assert_not_called()

    def test_human_status_output_unchanged(self, tmp_path, capsys):
        """不带 --json 时仍是人类可读输出"""
        config = make_config(tmp_path)
        runtime = make_runtime()

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            main(["--config", str(config.config_path), "status"])

        out = capsys.readouterr().out
        assert "total: 10" in out
        assert not out.lstrip().startswith("{")


class TestJsonLanguageIndependence:
    """JSON 输出与界面语言无关"""

    def test_sync_json_is_not_translated(self, tmp_path, capsys):
        """中英文界面的 JSON 输出逐字节一致"""
        config = make_config(tmp_path)
        result = SyncResult(
            status=SyncStatus.SOURCE_CHANGED,
            detail="The source card changed during sync",
        )
        outputs: list[str] = []

        for lang in ("en", "zh-Hans"):
            with patch("nas_photosync.cli.commands.sync.run", return_value=result):
                main(
                    [
                        "--lang",
                        lang,
                        "--config",
                        str(config.config_path),
                        "sync",
                        "--json",
                    ]
                )
            outputs.append(capsys.readouterr().out)

        assert outputs[0] == outputs[1]
        assert json.loads(outputs[0])["status"] == "source_changed"


class TestStatusJsonFailures:
    """``status --json`` 的失败路径"""

    def test_ledger_pull_failure_outputs_error_json(self, tmp_path, capsys, caplog):
        """账本拉取失败时仍输出 JSON 并返回 1"""
        config = make_config(tmp_path)
        runtime = make_runtime()
        runtime.ledger.pull.side_effect = RuntimeError("ssh: connection refused")

        with (
            caplog.at_level("ERROR"),
            # setup_logging 会重置根 logger handler，先替换掉以保留 caplog
            patch("nas_photosync.cli.commands.ledger.setup_logging"),
            patch(
                "nas_photosync.cli.commands.ledger.build_runtime",
                return_value=runtime,
            ),
        ):
            code = main(["--config", str(config.config_path), "status", "--json"])

        payload = read_json(capsys)
        assert code == 1
        assert payload["status"] == "error"
        assert "connection refused" in payload["detail"]
        assert any("Ledger pull failed" in record.message for record in caplog.records)


def test_host_key_helpers_without_ssh_config():
    """非 SSH 后端的主机认证诊断与提示"""
    from nas_photosync.cli.output import _ensure_known_host, _host_key_error

    runtime = MagicMock()
    runtime.ssh_config = None
    assert _host_key_error(runtime) == "target authentication failed"
    runtime.backend.check_known_host.return_value = False
    assert _ensure_known_host(runtime) is False
