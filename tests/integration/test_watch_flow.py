"""
``watch`` 模式集成测试

本文件用真实临时目录模拟 SD 卡与 NAS：

- SD 卡：真实 ``DCIM`` 目录、真实照片文件，走真实的容量检测、扫描、哈希与
  EXIF 读取流程；
- NAS：把 :class:`nas_photosync.target.LocalBackend` 作为账本后端，并在上传边界
  把文件复制到临时“NAS 目录”，避免访问网络；
- 操作系统命令：只替换 OpenSSH 命令检查，测试不依赖真实 OpenSSH 与 NAS。

覆盖 ``--mount-point``、``--timeout``、``--no-eject``、等待期间 ``status``
不被阻塞以及主要退出码。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.app.runtime as runtime_module
import nas_photosync.app.watch as watch
import nas_photosync.cli as cli
import nas_photosync.source.mounts as mounts
from nas_photosync.app.config import Config
from nas_photosync.app.watch_loop import watch_loop
from nas_photosync.cli.commands.ledger import cmd_status
from nas_photosync.source.detector import SDCardDetector
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.target.local import LocalBackend
from nas_photosync.target.uploader import UploadItem, UploadOutcome


class FakeClock:
    """可手动推进的单调时钟，避免测试真实休眠"""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class _FakeStore:
    """``status`` 命令所需的缓存替身"""

    def status_counts(self) -> dict[str, int]:
        return {
            "total": 0,
            "processed": 0,
            "forgotten": 0,
            "present": 0,
            "missing": 0,
            "unknown_presence": 0,
        }

    def list_segments(self) -> list[dict[str, object]]:
        return []

    def get_recent_photos(self, limit: int) -> list[dict[str, object]]:
        return []


class _FakeLedger:
    """``status`` 命令所需的账本替身"""

    def flush_outbox(self) -> int:
        return 0

    def pull(self) -> int:
        return 0


class _FakeSSHConfig:
    """``status`` 命令所需的 SSH 配置替身"""

    host = "fake-nas"
    port = 22
    known_hosts_path = Path("/tmp/fake-known-hosts")

    def check_known_host(self) -> bool:
        return True


class _FakeRuntime:
    """``status`` 命令所需的运行时替身"""

    def __init__(self) -> None:
        self.store = _FakeStore()
        self.ledger = _FakeLedger()
        self.ssh_config = _FakeSSHConfig()
        self.backend = self.ssh_config

    def __enter__(self) -> _FakeRuntime:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False


@pytest.fixture
def integration_env(tmp_path, monkeypatch):
    """
    构建隔离的 watch 集成测试环境

    返回包含配置、模拟 NAS 目录和 SD 卡根目录的字典。所有网络边界都被
    替换为本地实现，测试不访问真实 NAS。
    """
    nas_root = tmp_path / "nas root"
    nas_root.mkdir()
    mount_root = tmp_path / "mounts"
    mount_root.mkdir()

    config = Config(str(tmp_path / "config.yaml"))
    config._config["destination"]["sftp"].update(
        {
            "host": "fake-nas",
            "port": 22,
            "username": "tester",
            "key_path": str(tmp_path / "id_ed25519"),
            "known_hosts": str(tmp_path / "known_hosts"),
            "strict_host_key_checking": True,
            "batch_mode": True,
        }
    )
    config._config["destination"]["photos_root"] = "/photos"
    config._config["photos"] = {"layout": "flat"}
    config._config["destination"]["ledger_root"] = "/ledger"
    config._config["state"].update(
        {
            "ledger_dir": str(tmp_path / "state" / "ledger"),
            "outbox_dir": str(tmp_path / "state" / "outbox"),
        }
    )
    config._config["ledger"].update(
        {
            "host_id": "integration-test",
            "verify_segments": True,
            "segment_max_events": 100,
        }
    )
    config._config["source"]["eject"] = "auto"
    config._config["state"]["database"] = str(tmp_path / "cache.db")
    config._config["logging"]["file"] = str(tmp_path / "logs" / "nasphotosync.log")
    config._config["logging"]["level"] = "INFO"
    config._config["feedback"]["sound"]["mode"] = "off"
    config._config["feedback"]["notifications"]["mode"] = "off"
    config._config["transfer"]["strategy"] = "direct"
    config._config["source"]["watch"].update(
        {
            "poll_interval_sec": 0.01,
            "settle_sec": 0,
            "timeout_sec": 0,
        }
    )
    config.save()

    (tmp_path / "id_ed25519").write_text("fake-key", encoding="utf-8")
    (tmp_path / "known_hosts").write_text("fake-host-key", encoding="utf-8")

    # 启动预检不依赖当前机器是否安装 OpenSSH
    monkeypatch.setattr(watch, "_check_openssh_commands", lambda: [])

    # Windows 实机上如果插着真实 SD 卡，盘符枚举会混入 E:\ 等真实卷；
    # 集成测试必须只扫描临时 mount_root，避免访问真实卡。
    monkeypatch.setattr(mounts, "IS_WINDOWS", False)
    monkeypatch.setattr(mounts, "_linux_volume_infos", lambda: [])
    monkeypatch.setattr(mounts, "_default_linux_roots", lambda: [mount_root.parent])

    # 账本走本地后端，避免真实 SSH
    monkeypatch.setattr(
        runtime_module,
        "SSHBackend",
        lambda _config: LocalBackend(nas_root),
    )
    monkeypatch.setattr(
        runtime_module.UploadEngine, "test_connection", lambda self: True
    )
    monkeypatch.setattr(
        runtime_module.UploadEngine,
        "check_target_writable",
        lambda self: "writable",
    )

    def fake_upload_batch(self, files: list[UploadItem]):
        """模拟 NAS 上传：把文件复制到临时 NAS 目录"""
        destination = nas_root / self.remote_path.lstrip("/")
        destination.mkdir(parents=True, exist_ok=True)
        results = []
        for item in files:
            target = destination / item.remote_name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item.local_path, target)
            results.append(
                UploadOutcome(
                    item=item,
                    remote_name=item.remote_name,
                    success=True,
                    verified=True,
                    verification="none",
                )
            )
        return results

    monkeypatch.setattr(
        runtime_module.UploadEngine,
        "upload_files_batch_detailed",
        fake_upload_batch,
    )

    return {
        "config": config,
        "config_path": str(config.config_path),
        "nas_root": nas_root,
        "mount_root": mount_root,
    }


def make_card(root: Path, name: str, filenames: list[str]) -> Path:
    """
    创建一个模拟相机 SD 卡目录

    Args:
        root: 挂载根目录
        name: 卡目录名称
        filenames: ``DCIM/100NIKON`` 下的照片文件名

    Returns:
        卡根目录
    """
    card = root / name
    dcim = card / "DCIM" / "100NIKON"
    dcim.mkdir(parents=True)
    for index, filename in enumerate(filenames, 1):
        (dcim / filename).write_bytes(f"fake-jpeg-{index}".encode())
    return card


def uploaded_names(env, config: Config) -> list[str]:
    """列出模拟 NAS 照片目录中的相对路径"""
    photo_dir = env["nas_root"] / config.photo_root.lstrip("/")
    if not photo_dir.exists():
        return []
    return sorted(
        path.relative_to(photo_dir).as_posix()
        for path in photo_dir.rglob("*")
        if path.is_file()
    )


def configure_lifecycle_hook(config: Config, tmp_path: Path) -> Path:
    """
    配置一个记录生命周期事件完整载荷的测试钩子脚本

    Args:
        config: 测试配置对象
        tmp_path: 临时目录

    Returns:
        写入 JSONL 事件记录的文件路径
    """
    script = tmp_path / "record_hook.py"
    event_log = tmp_path / "hook-events.jsonl"
    script.write_text(
        "import json, sys\n"
        "payload = json.load(sys.stdin)\n"
        "with open(sys.argv[1], 'a', encoding='utf-8') as handle:\n"
        "    handle.write(json.dumps(payload, ensure_ascii=False) + '\\n')\n",
        encoding="utf-8",
    )
    config._config["hooks"]["commands"] = [
        {
            "command": [sys.executable, str(script), str(event_log)],
            "events": [
                "started",
                "success",
                "no_photos",
                "partial",
                "failure",
                "dry_run",
                "ejected",
            ],
            "timeout_sec": 10,
        }
    ]
    return event_log


def read_hook_events(event_log: Path) -> list[dict[str, object]]:
    """读取钩子脚本记录的 JSONL 事件载荷"""
    if not event_log.exists():
        return []
    return [
        json.loads(line)
        for line in event_log.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


class TestWatchIntegration:
    """真实临时目录下的 watch 集成场景"""

    def test_mount_point_syncs_real_card_and_exits_zero(
        self, integration_env, monkeypatch
    ):
        """``--mount-point`` 指定真实目录时完成一次同步并退出 0"""
        monkeypatch.setattr(watch, "list_candidate_mounts", MagicMock())
        card = make_card(
            integration_env["mount_root"],
            "SD_CARD",
            ["DSC_0001.JPG", "DSC_0002.JPG"],
        )

        assert (
            watch.watch_once(
                integration_env["config"],
                mount_point=card,
                eject=False,
            )
            == 0
        )

        watch.list_candidate_mounts.assert_not_called()
        names = uploaded_names(integration_env, integration_env["config"])
        assert len(names) == 2
        assert any(name.endswith("DSC_0001.JPG") for name in names)
        assert any(name.endswith("DSC_0002.JPG") for name in names)

        store = LedgerStore(integration_env["config"].database["path"])
        try:
            counts = store.status_counts()
        finally:
            store.close()
        assert counts["processed"] == 2

    def test_monthly_layout_uploads_into_month_directory(self, integration_env):
        """monthly 布局把照片放入 YYYY-MM 目录并写入相对路径"""
        config = integration_env["config"]
        config._config["photos"]["layout"] = "monthly"
        card = make_card(
            integration_env["mount_root"],
            "SD_MONTHLY",
            ["DSC_0001.JPG"],
        )

        assert watch.watch_once(config, mount_point=card, eject=False) == 0

        names = uploaded_names(integration_env, config)
        assert len(names) == 1
        assert re.match(r"^\d{4}-\d{2}/", names[0])
        assert names[0].endswith("DSC_0001.JPG")

        store = LedgerStore(config.database["path"])
        try:
            locations = store.all_locations()
        finally:
            store.close()
        assert [item["name"] for item in locations] == names

    def test_mount_point_only_checks_given_path(self, integration_env):
        """``--mount-point`` 只处理指定卡，忽略同一根目录下的其他卡"""
        first = make_card(integration_env["mount_root"], "SD_A", ["DSC_0001.JPG"])
        second = make_card(integration_env["mount_root"], "SD_B", ["DSC_9001.JPG"])
        assert first != second

        assert (
            watch.watch_once(
                integration_env["config"],
                mount_point=second,
                eject=False,
            )
            == 0
        )

        names = uploaded_names(integration_env, integration_env["config"])
        assert any("DSC_9001" in name for name in names)
        assert not any("DSC_0001" in name for name in names)

    def test_no_eject_skips_platform_unmount(self, integration_env, monkeypatch):
        """``--no-eject`` 不调用任何卸载实现"""
        calls: list[tuple[Path, bool]] = []

        def fake_unmount(self, mount_point, *, allow_sudo=True):
            calls.append((mount_point, allow_sudo))
            return True

        monkeypatch.setattr(SDCardDetector, "unmount_sd_card", fake_unmount)
        card = make_card(integration_env["mount_root"], "SD_CARD", ["DSC_0001.JPG"])

        assert (
            watch.watch_once(
                integration_env["config"],
                mount_point=card,
                eject=False,
            )
            == 0
        )
        assert calls == []

    def test_auto_policy_calls_platform_unmount_without_sudo(
        self, integration_env, monkeypatch
    ):
        """默认 ``auto`` 策略调用平台卸载函数，且不允许 sudo 回退"""
        calls: list[tuple[Path, bool]] = []

        def fake_unmount(self, mount_point, *, allow_sudo=True):
            calls.append((mount_point, allow_sudo))
            return True

        monkeypatch.setattr(SDCardDetector, "unmount_sd_card", fake_unmount)
        card = make_card(integration_env["mount_root"], "SD_CARD", ["DSC_0001.JPG"])

        assert (
            watch.watch_once(
                integration_env["config"],
                mount_point=card,
            )
            == 0
        )
        assert calls == [(card, False)]

    def test_timeout_without_card_exits_three(self, integration_env, monkeypatch):
        """超时仍无有效卡时退出 3，且不调用同步"""
        clock = FakeClock()
        monkeypatch.setattr(watch, "_monotonic", clock.monotonic)
        monkeypatch.setattr(watch, "_sleep", clock.sleep)
        # 测试机可能插着真实 SD 卡；显式隔离候选挂载点，避免依赖宿主机状态
        monkeypatch.setattr(watch, "list_candidate_mounts", lambda *args, **kwargs: [])
        with patch("nas_photosync.app.watch.run") as run_mock:
            assert watch.watch_once(integration_env["config"], timeout=5) == 3
        run_mock.assert_not_called()
        assert clock.sleeps

    def test_sync_failure_exits_one(self, integration_env, monkeypatch):
        """上传失败时退出 1，且失败文件不进入模拟 NAS"""

        def failing_batch(self, files: list[UploadItem]):
            return [
                UploadOutcome(
                    item=item,
                    remote_name=item.remote_name,
                    success=False,
                    error="模拟上传失败",
                )
                for item in files
            ]

        monkeypatch.setattr(
            runtime_module.UploadEngine,
            "upload_files_batch_detailed",
            failing_batch,
        )
        card = make_card(integration_env["mount_root"], "SD_CARD", ["DSC_0001.JPG"])

        assert (
            watch.watch_once(
                integration_env["config"],
                mount_point=card,
                eject=False,
            )
            == 1
        )
        assert uploaded_names(integration_env, integration_env["config"]) == []

    def test_missing_openssh_exits_two(self, integration_env, monkeypatch):
        """缺少 OpenSSH 命令时启动预检失败，退出 2"""
        monkeypatch.setattr(watch, "_check_openssh_commands", lambda: ["ssh"])
        card = make_card(integration_env["mount_root"], "SD_CARD", ["DSC_0001.JPG"])

        assert (
            watch.watch_once(
                integration_env["config"],
                mount_point=card,
            )
            == 2
        )

    def test_watch_emits_started_result_then_ejected_hooks(
        self, integration_env, tmp_path, monkeypatch
    ):
        """watch 路径依次触发 started、结果事件与 ejected"""
        card = make_card(integration_env["mount_root"], "SD_HOOKS", ["DSC_0001.JPG"])
        event_log = configure_lifecycle_hook(integration_env["config"], tmp_path)
        monkeypatch.setattr(
            SDCardDetector,
            "unmount_sd_card",
            lambda self, mount_point, *, allow_sudo=True: True,
        )

        code = watch.watch_once(
            integration_env["config"],
            mount_point=card,
            eject=True,
        )

        assert code == 0
        payloads = read_hook_events(event_log)
        assert [item["event"] for item in payloads] == [
            "started",
            "success",
            "ejected",
        ]
        assert payloads[0]["mount_point"] == str(card)
        assert payloads[0]["device"] is None
        assert payloads[0]["status"] == "started"
        assert payloads[1]["status"] == "success"
        assert payloads[2]["mount_point"] == str(card)
        assert payloads[2]["status"] == "ejected"

    def test_watch_loop_emits_lifecycle_hooks(
        self, integration_env, tmp_path, monkeypatch
    ):
        """watch --loop 路径同样触发 started、结果事件与 ejected"""
        card = make_card(integration_env["mount_root"], "SD_LOOP", ["DSC_0001.JPG"])
        event_log = configure_lifecycle_hook(integration_env["config"], tmp_path)
        monkeypatch.setattr(
            SDCardDetector,
            "unmount_sd_card",
            lambda self, mount_point, *, allow_sudo=True: True,
        )

        code = watch_loop(
            integration_env["config"],
            mount_point=card,
            max_iterations=1,
        )

        assert code == 0
        events = [item["event"] for item in read_hook_events(event_log)]
        assert events == ["started", "success", "ejected"]

    def test_status_not_blocked_while_watch_waits(self, integration_env, monkeypatch):
        """watch 空闲等待时不持有操作锁，``status`` 可立即执行"""
        config = integration_env["config"]

        started = threading.Event()
        stop = threading.Event()

        def list_candidates_then_signal(*args, **kwargs):
            started.set()
            # 只返回空候选集，避免测试机真实 SD 卡进入同步流程
            return []

        def fake_sleep(seconds):
            # 等待主线程完成 status 后再中断 watch
            stop.wait(seconds)
            if stop.is_set():
                raise KeyboardInterrupt

        monkeypatch.setattr(watch, "list_candidate_mounts", list_candidates_then_signal)
        monkeypatch.setattr(watch, "_sleep", fake_sleep)

        result: dict[str, int] = {}

        def run_watch():
            result["code"] = watch.watch_once(
                config,
                timeout=10,
                interval=0.01,
            )

        thread = threading.Thread(target=run_watch, daemon=True)
        thread.start()
        assert started.wait(2.0), "watch 未进入等待状态"

        monkeypatch.setattr(
            "nas_photosync.cli.commands.ledger.build_runtime",
            lambda _config: _FakeRuntime(),
        )
        status_started = time.monotonic()
        status_code = cmd_status(
            argparse.Namespace(config=integration_env["config_path"])
        )
        status_elapsed = time.monotonic() - status_started

        stop.set()
        thread.join(2.0)
        assert not thread.is_alive(), "watch 线程未在中断后退出"

        assert status_code == 0
        assert status_elapsed < 1.0
        assert result["code"] == 130


class TestWatchCliIntegration:
    """通过 CLI 入口验证 watch 参数与退出码"""

    def test_cli_watch_mount_point_and_no_eject(self, integration_env):
        """CLI ``watch --mount-point ... --no-eject`` 完成同步并返回 0"""
        card = make_card(integration_env["mount_root"], "SD_CARD", ["DSC_0001.JPG"])

        code = cli.main(
            [
                "--config",
                integration_env["config_path"],
                "watch",
                "--mount-point",
                str(card),
                "--no-eject",
            ]
        )

        assert code == 0
        assert len(uploaded_names(integration_env, integration_env["config"])) == 1

    def test_cli_sync_udev_emits_lifecycle_hooks_with_device(
        self, integration_env, tmp_path, monkeypatch
    ):
        """sync --udev 路径触发生命周期钩子并携带显式设备名"""
        config = integration_env["config"]
        card = make_card(integration_env["mount_root"], "SD_UDEV", ["DSC_0001.JPG"])
        event_log = configure_lifecycle_hook(config, tmp_path)
        config.save()
        monkeypatch.setattr(
            SDCardDetector,
            "find_mount_point",
            lambda self, device: card,
        )
        monkeypatch.setattr(
            SDCardDetector,
            "detect_camera_sd_card",
            lambda self, mount_point, **kwargs: True,
        )
        monkeypatch.setattr(
            SDCardDetector,
            "unmount_sd_card",
            lambda self, mount_point, *, allow_sudo=True: True,
        )

        code = cli.main(
            [
                "--config",
                integration_env["config_path"],
                "sync",
                "--udev",
                "sda1",
            ]
        )

        assert code == 0
        payloads = read_hook_events(event_log)
        assert [item["event"] for item in payloads] == [
            "started",
            "success",
            "ejected",
        ]
        assert payloads[0]["device"] == "sda1"
        assert payloads[2]["device"] == "sda1"

    def test_cli_watch_timeout_returns_three(self, integration_env, monkeypatch):
        """CLI ``watch --timeout`` 无卡时返回 3"""
        clock = FakeClock()
        monkeypatch.setattr(watch, "_monotonic", clock.monotonic)
        monkeypatch.setattr(watch, "_sleep", clock.sleep)
        monkeypatch.setattr(watch, "list_candidate_mounts", lambda *args, **kwargs: [])

        code = cli.main(
            [
                "--config",
                integration_env["config_path"],
                "watch",
                "--timeout",
                "5",
                "--interval",
                "1",
            ]
        )

        assert code == 3
