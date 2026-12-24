"""
运行时组件构建测试
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from nas_photosync.app.config import Config
from nas_photosync.app.doctor import DOCTOR_ERROR, DOCTOR_OK, run_doctor
from nas_photosync.app.runtime import (
    CardVerifySession,
    Runtime,
    build_ledger_paths,
    build_notifier,
    build_runtime,
)
from nas_photosync.core.filenames import InvalidHostIdError
from nas_photosync.ledger.client import LedgerClient
from nas_photosync.platforms.feedback import Feedback
from nas_photosync.platforms.notify import DesktopNotifier
from nas_photosync.source.detector import SDCardDetector
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.target.sftp import SSHBackend
from nas_photosync.target.uploader import UploadEngine


def make_config(tmp_path: Path) -> Config:
    """创建使用临时数据目录的配置"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["state"]["database"] = str(tmp_path / "state" / "cache.db")
    config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
    config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
    config._config["destination"]["photos_root"] = "/photos"
    config._config["destination"]["ledger_root"] = "/ledger"
    config._config["destination"]["sftp"]["host"] = "nas.local"
    config._config["destination"]["sftp"]["username"] = "user"
    config._config["destination"]["sftp"]["key_path"] = str(tmp_path / "key")
    config._config["transfer"]["verify"]["mode"] = "hash"
    config._config["transfer"]["verify"]["sample_percent"] = 25
    config._config["transfer"]["remote_fsync"] = "off"
    config._config["transfer"]["timeout"] = {
        "mode": "fixed",
        "base_sec": 900,
        "min_speed_mib_s": 1.5,
        "max_sec": 7200,
    }
    config._config["transfer"]["temp"] = {"max_age_hours": 24}
    config._config["transfer"]["rename"] = {
        "timeout_sec": 45,
        "retries": 2,
        "retry_backoff_sec": 0.5,
    }
    return config


class TestBuildRuntime:
    """build_runtime 装配测试"""

    def test_invalid_host_id_config_is_rejected(self, tmp_path):
        """配置中的非法 host_id 在构建账本路径时直接报错"""
        config = make_config(tmp_path)
        config._config["ledger"]["host_id"] = "../evil"
        with pytest.raises(InvalidHostIdError):
            build_ledger_paths(config)

    def test_null_or_non_string_host_id_config(self, tmp_path):
        """YAML null 等价于未配置自动生成；非字符串类型显式拒绝"""
        config = make_config(tmp_path)
        config._config["ledger"]["host_id"] = None
        assert config.ledger_host_id == ""
        paths, host_id = build_ledger_paths(config)
        assert host_id != "None"
        assert paths.host_id == host_id

        config._config["ledger"]["host_id"] = 123
        with pytest.raises(InvalidHostIdError, match="must be a string or null"):
            build_ledger_paths(config)

    def test_host_id_property_trims_configured_value(self, tmp_path):
        """字符串 host_id 去除首尾空白后返回"""
        config = make_config(tmp_path)
        config._config["ledger"]["host_id"] = "  host-1  "
        assert config.ledger_host_id == "host-1"

    def test_doctor_checks_configured_host_id(self, tmp_path):
        """doctor 报告合法/非法/非字符串 host_id 配置"""
        config = make_config(tmp_path)
        config._config["state"]["dir"] = str(tmp_path / "state")
        config._config["cache"]["dir"] = str(tmp_path / "cache")
        config._config["source"]["scan_roots"] = [str(tmp_path)]
        config._config["ledger"]["host_id"] = "good-host"
        report = run_doctor(config, online=False)
        host_check = next(
            check for check in report["checks"] if check["name"] == "host_id"
        )
        assert host_check["status"] == DOCTOR_OK
        assert host_check["detail"] == "good-host"

        config._config["ledger"]["host_id"] = "bad host"
        report = run_doctor(config, online=False)
        host_check = next(
            check for check in report["checks"] if check["name"] == "host_id"
        )
        assert host_check["status"] == DOCTOR_ERROR
        assert "host_id" in host_check["detail"]

        config._config["ledger"]["host_id"] = 123
        report = run_doctor(config, online=False)
        host_check = next(
            check for check in report["checks"] if check["name"] == "host_id"
        )
        assert host_check["status"] == DOCTOR_ERROR
        assert "must be a string or null" in host_check["detail"]

    def test_builds_and_releases_components(self, tmp_path):
        """构建运行时并可通过上下文管理器释放"""
        config = make_config(tmp_path)

        runtime = build_runtime(config)

        assert isinstance(runtime, Runtime)
        assert isinstance(runtime.store, LedgerStore)
        assert isinstance(runtime.backend, SSHBackend)
        assert isinstance(runtime.ledger, LedgerClient)
        assert isinstance(runtime.uploader, UploadEngine)
        assert runtime.uploader.verify_mode == "hash"
        assert runtime.uploader.verify_sample_percent == 25
        assert runtime.uploader.remote_fsync == "off"
        assert runtime.uploader.timeouts.mode == "fixed"
        assert runtime.uploader.timeouts.base_sec == 900
        assert runtime.uploader.timeouts.min_speed_mib_s == 1.5
        assert runtime.uploader.timeouts.max_sec == 7200
        assert runtime.uploader.rename_policy.timeout_sec == 45.0
        assert runtime.uploader.rename_policy.retries == 2
        assert runtime.uploader.rename_policy.retry_backoff_sec == 0.5
        assert runtime.uploader.require_atomic_rename is True
        assert runtime.host_id
        assert runtime.uploader.temp_name("a.JPG").startswith(runtime.host_id + "-")
        assert runtime.paths.local_root == tmp_path / "state" / "ledger"

        with runtime as entered:
            assert entered is runtime

    def test_detector_is_available_to_sync_deps(self, tmp_path):
        """同步依赖使用真实 SDCardDetector 装配"""
        from nas_photosync.app.runtime import build_sync_deps

        deps = build_sync_deps(make_config(tmp_path))

        assert isinstance(deps.detector, SDCardDetector)
        assert isinstance(deps.feedback, Feedback)
        assert deps.host_id
        assert deps.journal_dir == tmp_path / "state" / "journal"
        deps.store_factory().close()

    def test_sync_deps_injects_lifecycle_hook_dispatcher(self, tmp_path):
        """配置了钩子时注入携带已解析 host_id 的生命周期调度器"""
        from nas_photosync.app.hooks import HookDispatcher
        from nas_photosync.app.runtime import build_sync_deps

        config = make_config(tmp_path)
        config._config["hooks"]["commands"] = [
            {"command": ["hook"], "events": ["started", "ejected"]}
        ]

        deps = build_sync_deps(config)

        assert isinstance(deps.lifecycle_hooks, HookDispatcher)
        assert deps.lifecycle_hooks.host_id == deps.host_id
        assert deps.lifecycle_hooks.hooks[0].events == ("started", "ejected")
        deps.store_factory().close()

    def test_sync_deps_empty_lifecycle_dispatcher_without_hooks(self, tmp_path):
        """未配置钩子时注入空调度器，不执行子进程"""
        from nas_photosync.app.hooks import HookDispatcher
        from nas_photosync.app.runtime import build_sync_deps

        deps = build_sync_deps(make_config(tmp_path))

        assert isinstance(deps.lifecycle_hooks, HookDispatcher)
        assert deps.lifecycle_hooks.hooks == ()
        deps.store_factory().close()

    def test_uploader_receives_require_atomic_rename(self, tmp_path):
        """上传器装配时透传 transfer.require_atomic_rename 配置"""
        from nas_photosync.app.runtime import build_backend, build_uploader

        config = make_config(tmp_path)
        config._config["transfer"]["require_atomic_rename"] = False

        uploader = build_uploader(config, build_backend(config))

        assert uploader.require_atomic_rename is False

    def test_build_notifier_uses_notification_settings(self, tmp_path):
        """build_notifier 按通知配置构建"""
        config = make_config(tmp_path)
        config._config["feedback"]["notifications"]["mode"] = "off"
        config._config["feedback"]["notifications"]["timeout_sec"] = 3

        notifier = build_notifier(config)

        assert isinstance(notifier, DesktopNotifier)
        assert notifier.mode == "off"
        assert notifier.default_timeout_sec == 3.0


class TestCardVerifySession:
    """verify-card 运行时会话测试"""

    def test_session_closes_manifest_and_store(self) -> None:
        """有清单时关闭清单和缓存"""
        manifest = MagicMock()
        store = MagicMock()
        with CardVerifySession(
            verifier=MagicMock(), store=store, manifest=manifest
        ) as verifier:
            assert verifier is not None
        manifest.close.assert_called_once()
        store.close.assert_called_once()

    def test_session_without_manifest(self) -> None:
        """full 模式没有清单时只关闭缓存"""
        store = MagicMock()
        with CardVerifySession(verifier=MagicMock(), store=store, manifest=None):
            pass
        store.close.assert_called_once()
