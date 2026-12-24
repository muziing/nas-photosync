"""运行时组件构建测试"""

from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from nas_photosync.app.config import Config
from nas_photosync.app.config_defaults import default_config
from nas_photosync.app.doctor import DOCTOR_ERROR, DOCTOR_OK, DOCTOR_WARNING, run_doctor
from nas_photosync.app.runtime import (
    CardVerifySession,
    Runtime,
    TargetConfigError,
    build_backend,
    build_ledger_paths,
    build_notifier,
    build_runtime,
    build_webdav_config,
)
from nas_photosync.cli import main
from nas_photosync.cli.commands.config import PROFILE_CLIENT_WEBDAV, cmd_config_init
from nas_photosync.cli.parser import build_parser
from nas_photosync.core.filenames import InvalidHostIdError
from nas_photosync.ledger.client import LedgerClient
from nas_photosync.platforms.feedback import Feedback
from nas_photosync.platforms.notify import DesktopNotifier
from nas_photosync.source.detector import SDCardDetector
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.target.sftp import SSHBackend
from nas_photosync.target.uploader import UploadEngine
from nas_photosync.target.webdav import WebDAVBackend, WebDAVExtraMissingError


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


def _write_password(
    tmp_path: Path,
    *,
    content: str = "secret-pass\n",
    mode: int = 0o600,
) -> Path:
    """创建测试密码文件并设置权限"""
    path = tmp_path / "webdav.pass"
    path.write_text(content, encoding="utf-8")
    if os.name != "nt":
        path.chmod(mode)
    return path


def _make_webdav_config(
    tmp_path: Path,
    *,
    password_file: Path | None = None,
    webdav_overrides: dict[str, object] | None = None,
) -> Config:
    """构造 WebDAV 测试配置，所有本地状态路径位于 tmp_path 下"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    password_file = password_file or _write_password(tmp_path)
    webdav: dict[str, object] = {
        "url": "https://nas.example.test:5006",
        "username": "tester",
        "password_file": str(password_file),
        "verify_tls": True,
        "ca_file": "",
        "tls_server_name": "",
        "allow_insecure_http": False,
        "auth": "auto",
        "case_sensitive": True,
        "use_env_proxy": False,
    }
    if webdav_overrides:
        webdav.update(webdav_overrides)
    config._config["destination"].update(
        {
            "backend": "webdav",
            "photos_root": "/Photos",
            "ledger_root": "/.nas-photosync/ledger",
            "webdav": webdav,
        }
    )
    for name in ("state", "cache"):
        (tmp_path / name).mkdir(exist_ok=True)
    config._config["state"]["dir"] = str(tmp_path / "state")
    config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
    config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
    config._config["cache"]["dir"] = str(tmp_path / "cache")
    config._config["source"]["scan_roots"] = [str(tmp_path)]
    config._config["logging"]["file"] = str(tmp_path / "app.log")
    config.save()
    return config


def _args(path: Path, **kwargs: object) -> argparse.Namespace:
    """构造命令参数命名空间"""
    return argparse.Namespace(config=str(path), lang="en", **kwargs)


class TestWebDAVConfigDefaults:
    """配置默认值、属性解析与非法值回退"""

    def test_default_config_contains_webdav_fields(self, tmp_path: Path) -> None:
        """默认配置包含完整 WebDAV 字段"""
        defaults = default_config()["destination"]["webdav"]
        assert defaults == {
            "url": "",
            "username": "",
            "password_file": "",
            "verify_tls": True,
            "ca_file": "",
            "tls_server_name": "",
            "allow_insecure_http": False,
            "auth": "auto",
            "case_sensitive": True,
            "use_env_proxy": False,
        }
        config = Config(config_path=str(tmp_path / "config.yaml"))
        assert config.webdav_url == ""
        assert config.webdav_username == ""
        assert config.webdav_password_file == ""
        assert config.webdav_ca_file == ""
        assert config.webdav_tls_server_name == ""
        assert config.webdav_verify_tls is True
        assert config.webdav_allow_insecure_http is False
        assert config.webdav_auth == "auto"
        assert config.webdav_case_sensitive is True
        assert config.webdav_use_env_proxy is False
        assert config.webdav == default_config()["destination"]["webdav"]

    def test_invalid_values_fall_back_with_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """非法认证/布尔值回退默认并记录 warning"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"]["webdav"].update(
            {
                "auth": "ntlm",
                "verify_tls": "yes",
                "allow_insecure_http": 1,
                "use_env_proxy": "no",
                "case_sensitive": "maybe",
                "url": " https://nas.example.test:5006/ ",
                "username": " tester ",
                "ca_file": " ~/ca.pem ",
                "tls_server_name": " nas-host ",
            }
        )
        with caplog.at_level(logging.WARNING):
            assert config.webdav_auth == "auto"
            assert config.webdav_verify_tls is True
            assert config.webdav_allow_insecure_http is False
            assert config.webdav_use_env_proxy is False
            assert config.webdav_case_sensitive is True
        assert "destination.webdav.auth" in caplog.text
        assert "destination.webdav.verify_tls" in caplog.text
        assert config.webdav_url == "https://nas.example.test:5006/"
        assert config.webdav_username == "tester"
        assert config.webdav_ca_file == "~/ca.pem"
        assert config.webdav_tls_server_name == "nas-host"

    def test_valid_values(self, tmp_path: Path) -> None:
        """合法配置值正确解析"""
        config = _make_webdav_config(
            tmp_path,
            webdav_overrides={
                "verify_tls": False,
                "allow_insecure_http": True,
                "auth": "digest",
                "case_sensitive": False,
                "use_env_proxy": True,
            },
        )
        assert config.webdav_verify_tls is False
        assert config.webdav_allow_insecure_http is True
        assert config.webdav_auth == "digest"
        assert config.webdav_case_sensitive is False
        assert config.webdav_use_env_proxy is True


class TestBuildWebDAVConfig:
    """运行时 WebDAV 配置构建与校验"""

    def test_valid_config_with_ca_file(self, tmp_path: Path) -> None:
        """有效配置读取密码、展开 CA 路径并保留字段"""
        password_file = _write_password(tmp_path)
        ca_file = tmp_path / "nas.crt"
        ca_file.write_text("CERT\n", encoding="utf-8")
        config = _make_webdav_config(
            tmp_path,
            password_file=password_file,
            webdav_overrides={
                "url": "https://nas.example.test:5006/",
                "ca_file": str(ca_file),
                "tls_server_name": "nas-host",
                "auth": "basic",
                "case_sensitive": False,
                "use_env_proxy": True,
            },
        )
        result = build_webdav_config(config)
        assert result.url == "https://nas.example.test:5006"
        assert result.username == "tester"
        assert result.password == "secret-pass"
        assert result.ca_file == str(ca_file)
        assert result.tls_server_name == "nas-host"
        assert result.verify_tls is True
        assert result.auth == "basic"
        assert result.case_sensitive is False
        assert result.use_env_proxy is True

    def test_required_fields(self, tmp_path: Path) -> None:
        """缺少 URL、用户名或密码文件时给出明确错误"""
        config = _make_webdav_config(tmp_path, webdav_overrides={"url": ""})
        with pytest.raises(ValueError, match="url is required"):
            build_webdav_config(config)
        config = _make_webdav_config(tmp_path, webdav_overrides={"username": ""})
        with pytest.raises(ValueError, match="username is required"):
            build_webdav_config(config)
        config = _make_webdav_config(tmp_path, webdav_overrides={"password_file": ""})
        with pytest.raises(ValueError, match="password_file is required"):
            build_webdav_config(config)

    def test_http_rejected_by_default(self, tmp_path: Path) -> None:
        """明文 HTTP 未显式允许时拒绝"""
        config = _make_webdav_config(
            tmp_path, webdav_overrides={"url": "http://nas.example.test:5005"}
        )
        with pytest.raises(ValueError, match="allow_insecure_http"):
            build_webdav_config(config)

    def test_tls_server_name_requires_verify_tls(self, tmp_path: Path) -> None:
        """tls_server_name 与 verify_tls: false 组合非法"""
        config = _make_webdav_config(
            tmp_path,
            webdav_overrides={"verify_tls": False, "tls_server_name": "nas-host"},
        )
        with pytest.raises(ValueError, match="tls_server_name requires"):
            build_webdav_config(config)

    def test_insecure_warnings(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """verify_tls false 与明文 HTTP 显式开启会记录 warning"""
        config = _make_webdav_config(
            tmp_path,
            webdav_overrides={
                "url": "http://nas.example.test:5005",
                "allow_insecure_http": True,
                "verify_tls": False,
            },
        )
        with caplog.at_level(logging.WARNING):
            result = build_webdav_config(config)
        assert result.verify_tls is False
        assert "verify_tls is false" in caplog.text
        assert "allow_insecure_http is true" in caplog.text


class TestRuntimeBackend:
    """build_backend 装配分支"""

    def test_builds_webdav_backend(self, tmp_path: Path) -> None:
        """webdav 配置装配出 WebDAVBackend"""
        config = _make_webdav_config(tmp_path)
        backend = build_backend(config)
        assert isinstance(backend, WebDAVBackend)
        assert backend.config.url == "https://nas.example.test:5006"
        assert backend.capabilities.atomic_no_overwrite is True

    def test_build_runtime_with_webdav_backend(self, tmp_path: Path) -> None:
        """build_runtime 装配 WebDAVBackend 且 ssh_config 返回 None"""
        from nas_photosync.app.runtime import build_runtime

        config = _make_webdav_config(tmp_path)
        runtime = build_runtime(config)
        try:
            assert isinstance(runtime.backend, WebDAVBackend)
            assert runtime.ssh_config is None
        finally:
            runtime.close()

    def test_missing_extra_propagates_clear_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """未安装 webdav extra 时 build_backend 抛出清晰错误"""
        config = _make_webdav_config(tmp_path)

        def missing() -> object:
            raise WebDAVExtraMissingError("install nas-photosync[webdav]")

        monkeypatch.setattr("nas_photosync.target.webdav.load_httpx", missing)
        with pytest.raises(WebDAVExtraMissingError):
            build_backend(config)

    def test_unsupported_backend_mentions_webdav(self, tmp_path: Path) -> None:
        """smb/ftp 不支持，错误提示列出可用后端"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"]["backend"] = "smb"
        with pytest.raises(ValueError, match="sftp.*local.*webdav"):
            build_backend(config)

    def test_build_backend_wraps_config_errors_without_secret_leak(
        self, tmp_path: Path
    ) -> None:
        """后端配置校验失败包装为 TargetConfigError，脱敏且不保留异常链"""
        config = _make_webdav_config(
            tmp_path,
            webdav_overrides={
                "url": "https://tester:top-secret@nas.example.test:bad-port"
            },
        )
        with pytest.raises(
            TargetConfigError, match="invalid destination.webdav.url"
        ) as exc_info:
            build_backend(config)
        assert isinstance(exc_info.value, ValueError)
        assert exc_info.value.__cause__ is None
        assert "top-secret" not in str(exc_info.value)

    def test_build_backend_wraps_sftp_config_error(self, tmp_path: Path) -> None:
        """SFTP 安全开关校验失败同样包装为 TargetConfigError"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"]["photos_root"] = "/photos"
        config._config["destination"]["ledger_root"] = "/ledger"
        config._config["destination"]["sftp"].update(
            {"host": "nas.local", "username": "user"}
        )
        config._config["destination"]["sftp"]["strict_host_key_checking"] = False
        with pytest.raises(TargetConfigError, match="strict_host_key_checking"):
            build_backend(config)

    def test_build_backend_reuses_prevalidated_webdav_config(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """传入已校验 WebDAV 配置时不再重复解析配置"""
        config = _make_webdav_config(tmp_path)
        validated = build_webdav_config(config)

        def fail_build(_config: Config) -> object:
            """重复构建配置应直接失败"""
            raise AssertionError("build_webdav_config should not be called again")

        monkeypatch.setattr(
            "nas_photosync.app.runtime.build_webdav_config",
            fail_build,
        )
        backend = build_backend(config, webdav_config=validated)
        try:
            assert isinstance(backend, WebDAVBackend)
            assert backend.config is validated
        finally:
            backend.close()


class TestDoctorWebDAV:
    """doctor WebDAV 离线预检"""

    def test_valid_config_checks(self, tmp_path: Path) -> None:
        """完整配置的离线检查项通过"""
        config = _make_webdav_config(tmp_path)
        report = run_doctor(config, online=False)
        checks = {check["name"]: check for check in report["checks"]}
        assert checks["destination_backend"]["status"] == DOCTOR_OK
        assert checks["webdav_config"]["status"] == DOCTOR_OK
        assert checks["webdav_extra"]["status"] == DOCTOR_OK
        assert checks["webdav_tls"]["status"] == DOCTOR_OK

    def test_missing_extra_is_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """缺少 httpx 时 doctor 报 error 并给安装提示"""
        config = _make_webdav_config(tmp_path)

        def missing() -> object:
            raise WebDAVExtraMissingError("missing")

        monkeypatch.setattr("nas_photosync.target.webdav.load_httpx", missing)
        report = run_doctor(config, online=False)
        checks = {check["name"]: check for check in report["checks"]}
        assert checks["webdav_extra"]["status"] == DOCTOR_ERROR
        assert "nas-photosync[webdav]" in checks["webdav_extra"]["detail"]
        assert report["status"] == DOCTOR_ERROR

    def test_invalid_config_is_error(self, tmp_path: Path) -> None:
        """密码文件缺失时 webdav_config 报 error"""
        config = _make_webdav_config(
            tmp_path, webdav_overrides={"password_file": str(tmp_path / "missing")}
        )
        report = run_doctor(config, online=False)
        checks = {check["name"]: check for check in report["checks"]}
        assert checks["webdav_config"]["status"] == DOCTOR_ERROR
        assert "does not exist" in checks["webdav_config"]["detail"]
        assert report["status"] == DOCTOR_ERROR

    def test_tls_disabled_warning(self, tmp_path: Path) -> None:
        """verify_tls: false 产生 warning"""
        config = _make_webdav_config(tmp_path, webdav_overrides={"verify_tls": False})
        report = run_doctor(config, online=False)
        checks = {check["name"]: check for check in report["checks"]}
        assert checks["webdav_tls"]["status"] == DOCTOR_WARNING
        assert "verify_tls is false" in checks["webdav_tls"]["detail"]

    def test_plaintext_http_warning(self, tmp_path: Path) -> None:
        """显式开启明文 HTTP 产生 warning"""
        config = _make_webdav_config(
            tmp_path,
            webdav_overrides={
                "url": "http://nas.example.test:5005",
                "allow_insecure_http": True,
            },
        )
        report = run_doctor(config, online=False)
        checks = {check["name"]: check for check in report["checks"]}
        assert checks["webdav_tls"]["status"] == DOCTOR_WARNING
        assert "plaintext HTTP" in checks["webdav_tls"]["detail"]

    def test_http_without_opt_in_reports_config_error_not_warning(
        self, tmp_path: Path
    ) -> None:
        """未显式允许的 http 只报配置错误，不误报明文已开启"""
        config = _make_webdav_config(
            tmp_path,
            webdav_overrides={"url": "http://nas.example.test:5005"},
        )
        report = run_doctor(config, online=False)
        checks = {check["name"]: check for check in report["checks"]}
        assert checks["webdav_config"]["status"] == DOCTOR_ERROR
        assert checks["webdav_tls"]["status"] == DOCTOR_OK

    def test_online_reuses_validated_config_and_warns_once(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """在线 doctor 复用 WebDAV 预校验配置，TLS 告警只出现一次"""
        config = _make_webdav_config(tmp_path, webdav_overrides={"verify_tls": False})
        monkeypatch.setattr(WebDAVBackend, "test_connection", lambda self: True)
        monkeypatch.setattr(WebDAVBackend, "close", lambda self: None)
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            report = run_doctor(config, online=True)
        checks = {check["name"]: check for check in report["checks"]}
        assert checks["webdav_config"]["status"] == DOCTOR_OK
        assert checks["webdav_tls"]["status"] == DOCTOR_WARNING
        assert checks["destination_connection"]["status"] == DOCTOR_OK
        assert caplog.text.count("verify_tls is false") == 1


class TestConfigProfileAndCLI:
    """client-webdav 模板与 CLI 缺失依赖处理"""

    def test_config_init_client_webdav(self, tmp_path: Path) -> None:
        """client-webdav 模板生成 WebDAV 默认配置"""
        path = tmp_path / "config.yaml"
        assert (
            cmd_config_init(_args(path, profile=PROFILE_CLIENT_WEBDAV, force=False))
            == 0
        )
        config = Config(str(path))
        assert config.destination_backend == "webdav"
        assert config.photo_root == ""
        assert config.ledger_root == ""
        assert config.webdav_url == ""
        assert config.webdav_username == ""
        assert config.webdav_password_file == ""
        assert config.webdav_verify_tls is True
        assert config.webdav_allow_insecure_http is False
        assert config.webdav_auth == "auto"
        assert config.webdav_case_sensitive is True
        assert config.webdav_use_env_proxy is False

    def test_profile_works_without_extra(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """缺失 httpx 时配置模板仍可生成"""

        def missing() -> object:
            raise WebDAVExtraMissingError("missing")

        monkeypatch.setattr("nas_photosync.target.webdav.load_httpx", missing)
        path = tmp_path / "config.yaml"
        assert (
            cmd_config_init(_args(path, profile=PROFILE_CLIENT_WEBDAV, force=False))
            == 0
        )

    def test_parser_accepts_client_webdav_profile(self) -> None:
        """CLI 参数解析接受 client-webdav"""
        args = build_parser().parse_args(
            ["config", "init", "--profile", "client-webdav"]
        )
        assert args.profile == "client-webdav"

    def test_cli_reports_missing_extra_without_traceback(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """缺失 httpx 时命令返回 2 并输出安装提示"""
        config = _make_webdav_config(tmp_path)

        def missing() -> object:
            raise WebDAVExtraMissingError(
                "WebDAV backend requires the optional dependency httpx; "
                "install it with: pip install 'nas-photosync[webdav]'"
            )

        monkeypatch.setattr("nas_photosync.target.webdav.load_httpx", missing)
        code = main(["--config", str(config.config_path), "status"])
        captured = capsys.readouterr()
        assert code == 2
        assert "nas-photosync[webdav]" in captured.err
        assert "Traceback" not in captured.err + captured.out

    def test_json_output_unaffected_by_successful_doctor(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """webdav doctor --json 输出合法 JSON"""
        config = _make_webdav_config(tmp_path)
        from nas_photosync.cli.commands.doctor import cmd_doctor

        code = cmd_doctor(_args(config.config_path, json=True, offline=True))
        payload = json.loads(capsys.readouterr().out)
        assert code in {0, 1}
        assert payload["backend"] == "webdav"
