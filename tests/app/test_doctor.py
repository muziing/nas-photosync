"""
SSH 配置安全校验测试

覆盖 SEC-07 的 SSH 配置边界：
- `strict_host_key_checking` / `batch_mode` 的类型校验、非法值回退与
  显式 ``false`` 的 fail-closed 拒绝；
- 主机/用户名以 ``-`` 开头、空白/控制字符与分隔符的拒绝；
- `doctor` 与 `watch` 预检对非法 SFTP 配置的拒绝。
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from nas_photosync.app import watch
from nas_photosync.app.config import Config
from nas_photosync.app.doctor import (
    DOCTOR_ERROR,
    DOCTOR_OK,
    _check_timezone_extra,
    run_doctor,
)
from nas_photosync.app.runtime import build_ssh_config


@pytest.fixture(autouse=True)
def secure_runtime_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """为 ControlPath 提供临时 0700 XDG_RUNTIME_DIR，避免污染真实运行目录"""
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    return runtime


def _make_sftp_config(tmp_path: Path) -> Config:
    """构造指向临时目录的 SFTP 配置"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    key_path = tmp_path / "id_ed25519"
    known_hosts = tmp_path / "known_hosts"
    key_path.write_text("fake-key", encoding="utf-8")
    known_hosts.write_text("fake-host", encoding="utf-8")
    config._config["destination"]["backend"] = "sftp"
    config._config["destination"]["photos_root"] = "/photos"
    config._config["destination"]["ledger_root"] = "/ledger"
    config._config["destination"]["sftp"].update(
        {
            "host": "nas.local",
            "port": 22,
            "username": "user",
            "key_path": str(key_path),
            "known_hosts": str(known_hosts),
            "strict_host_key_checking": True,
            "batch_mode": True,
        }
    )
    for name in ("state", "cache"):
        (tmp_path / name).mkdir(exist_ok=True)
    config._config["state"]["dir"] = str(tmp_path / "state")
    config._config["cache"]["dir"] = str(tmp_path / "cache")
    config._config["source"]["scan_roots"] = [str(tmp_path)]
    return config


class TestBuildSSHConfig:
    """`build_ssh_config` 布尔开关与字段校验"""

    def test_valid_values_build_config(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """合法配置成功构建且不产生布尔类型告警"""
        config = _make_sftp_config(tmp_path)
        with caplog.at_level(logging.WARNING):
            ssh_config = build_ssh_config(config)
        assert ssh_config.host == "nas.local"
        assert ssh_config.username == "user"
        assert ssh_config.strict_host_key_checking is True
        assert ssh_config.batch_mode is True
        assert "must be a boolean" not in caplog.text

    @pytest.mark.parametrize("field", ["strict_host_key_checking", "batch_mode"])
    def test_explicit_false_is_rejected(
        self,
        tmp_path: Path,
        field: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """显式关闭主机密钥校验或批量模式按 fail-closed 拒绝"""
        config = _make_sftp_config(tmp_path)
        config._config["destination"]["sftp"][field] = False
        with caplog.at_level(logging.WARNING):
            with pytest.raises(ValueError, match=field):
                build_ssh_config(config)
        assert "is not allowed" in caplog.text

    @pytest.mark.parametrize("field", ["strict_host_key_checking", "batch_mode"])
    @pytest.mark.parametrize("value", [None, "false", "true", 0, 1, [], {}])
    def test_invalid_bool_values_fall_back_true_with_warning(
        self,
        tmp_path: Path,
        field: str,
        value: object,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """YAML null、字符串或非布尔值回退安全默认 True 并告警"""
        config = _make_sftp_config(tmp_path)
        config._config["destination"]["sftp"][field] = value
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            ssh_config = build_ssh_config(config)
        assert getattr(ssh_config, field) is True
        assert field in caplog.text
        assert "must be a boolean" in caplog.text

    @pytest.mark.parametrize(
        ("field", "value", "match"),
        [
            ("host", "-oProxyCommand=evil", "must not start with"),
            ("username", "-oProxyCommand=evil", "must not start with"),
            ("host", "", "must not be empty"),
            ("username", "", "must not be empty"),
            ("host", "nas local", "whitespace or control"),
            ("host", "nas\nlocal", "whitespace or control"),
            ("host", "nas\x1b[31m", "whitespace or control"),
            ("username", "user name", "whitespace or control"),
            ("username", "user\rname", "whitespace or control"),
            ("username", "user\x7fname", "whitespace or control"),
            ("host", "user@nas", "forbidden character"),
            ("username", "user@host", "forbidden character"),
            ("host", "nas/path", "forbidden character"),
            ("username", r"domain\user", "forbidden character"),
            ("username", "user:pass", "forbidden character"),
        ],
    )
    def test_rejects_unsafe_host_and_username(
        self,
        tmp_path: Path,
        field: str,
        value: str,
        match: str,
    ) -> None:
        """主机/用户名包含选项注入或控制字符时拒绝"""
        config = _make_sftp_config(tmp_path)
        config._config["destination"]["sftp"][field] = value
        with pytest.raises(ValueError, match=match):
            build_ssh_config(config)

    @pytest.mark.parametrize("field", ["host", "username"])
    @pytest.mark.parametrize("value", [None, 123, ["nas"]])
    def test_rejects_non_string_host_and_username(
        self,
        tmp_path: Path,
        field: str,
        value: object,
    ) -> None:
        """非字符串主机/用户名为配置错误"""
        config = _make_sftp_config(tmp_path)
        config._config["destination"]["sftp"][field] = value
        with pytest.raises(ValueError, match=f"{field} must be a string"):
            build_ssh_config(config)

    @pytest.mark.parametrize("port", [1, 22, 2222, 65535])
    def test_accepts_valid_port_range(self, tmp_path: Path, port: int) -> None:
        """1..65535 的整数端口合法"""
        config = _make_sftp_config(tmp_path)
        config._config["destination"]["sftp"]["port"] = port
        assert build_ssh_config(config).port == port

    @pytest.mark.parametrize(
        "port",
        [None, "22", "bad", 22.0, 22.5, True, False, 0, -1, 65536],
    )
    def test_rejects_invalid_ports(self, tmp_path: Path, port: object) -> None:
        """bool、浮点、字符串、None 与越界端口均拒绝"""
        config = _make_sftp_config(tmp_path)
        config._config["destination"]["sftp"]["port"] = port
        with pytest.raises(ValueError, match="port must be"):
            build_ssh_config(config)

    def test_build_backend_reuses_prevalidated_ssh_config(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """传入已校验 SSH 配置时不再重复解析配置"""
        from nas_photosync.app.runtime import build_backend
        from nas_photosync.target.sftp import SSHBackend

        config = _make_sftp_config(tmp_path)
        validated = build_ssh_config(config)

        def fail_build(_config: Config) -> object:
            """重复构建配置应直接失败"""
            raise AssertionError("build_ssh_config should not be called again")

        monkeypatch.setattr(
            "nas_photosync.app.runtime.build_ssh_config",
            fail_build,
        )
        backend = build_backend(config, ssh_config=validated)
        assert isinstance(backend, SSHBackend)
        assert backend.config is validated


class TestDoctorAndWatchPreflight:
    """doctor 与 watch 预检的 SFTP 配置检查"""

    def test_doctor_valid_sftp_config(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """合法 SFTP 配置在 doctor 中通过"""
        config = _make_sftp_config(tmp_path)
        report = run_doctor(config, online=False)
        checks = {check["name"]: check for check in report["checks"]}
        assert checks["sftp_config"]["status"] == DOCTOR_OK

        config._config["destination"]["sftp"]["strict_host_key_checking"] = None
        with caplog.at_level(logging.WARNING):
            report = run_doctor(config, online=False)
        checks = {check["name"]: check for check in report["checks"]}
        assert checks["sftp_config"]["status"] == DOCTOR_OK
        assert "must be a boolean" in caplog.text

    @pytest.mark.parametrize(
        ("field", "value", "detail"),
        [
            ("strict_host_key_checking", False, "strict_host_key_checking"),
            ("batch_mode", False, "batch_mode"),
            ("host", "-oProxyCommand=evil", "SSH host"),
            ("username", "-oProxyCommand=evil", "SSH username"),
            ("host", 123, "host must be a string"),
            ("port", None, "port must be an integer"),
            ("port", "bad", "port must be an integer"),
        ],
    )
    def test_doctor_reports_invalid_sftp_config(
        self,
        tmp_path: Path,
        field: str,
        value: object,
        detail: str,
    ) -> None:
        """非法 SFTP 配置在 doctor 中报错并使整体状态为 error"""
        config = _make_sftp_config(tmp_path)
        config._config["destination"]["sftp"][field] = value
        report = run_doctor(config, online=False)
        checks = {check["name"]: check for check in report["checks"]}
        assert checks["sftp_config"]["status"] == DOCTOR_ERROR
        assert detail in checks["sftp_config"]["detail"]
        assert report["status"] == DOCTOR_ERROR

    def test_doctor_online_invalid_sftp_config_does_not_repeat_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """在线 doctor 复用首次校验结果，不重复构建后端或重复告警"""
        config = _make_sftp_config(tmp_path)
        config._config["destination"]["sftp"]["strict_host_key_checking"] = False
        with caplog.at_level(logging.WARNING):
            report = run_doctor(config, online=True)
        checks = {check["name"]: check for check in report["checks"]}
        assert checks["sftp_config"]["status"] == DOCTOR_ERROR
        assert checks["destination_connection"]["status"] == DOCTOR_ERROR
        assert (
            checks["destination_connection"]["detail"]
            == checks["sftp_config"]["detail"]
        )
        assert caplog.text.count("strict_host_key_checking: false is not allowed") == 1

    def test_doctor_online_builds_backend_through_runtime(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """合法配置的在线检查统一通过 runtime.build_backend 构造后端"""
        config = _make_sftp_config(tmp_path)
        calls: list[Config] = []

        class _FakeBackend:
            """记录连接检查是否被调用的假后端"""

            def __init__(self) -> None:
                """初始化关闭标记"""
                self.closed = False

            def test_connection(self) -> bool:
                """返回可达"""
                return True

            def close(self) -> None:
                """记录资源已释放"""
                self.closed = True

        backend = _FakeBackend()

        received_kwargs: list[dict[str, object]] = []

        def fake_build_backend(cfg: Config, **kwargs: object) -> _FakeBackend:
            """记录传入配置与预校验结果并返回假后端"""
            calls.append(cfg)
            received_kwargs.append(kwargs)
            return backend

        monkeypatch.setattr(
            "nas_photosync.app.runtime.build_backend",
            fake_build_backend,
        )
        report = run_doctor(config, online=True)
        checks = {check["name"]: check for check in report["checks"]}
        assert calls == [config]
        assert "ssh_config" in received_kwargs[0]
        assert received_kwargs[0]["ssh_config"] is not None
        assert checks["destination_connection"]["status"] == DOCTOR_OK
        assert checks["destination_connection"]["detail"] == "reachable"
        assert backend.closed is True

    def test_doctor_online_invalid_bool_fallback_warns_once(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """在线 doctor 复用预校验配置，非法布尔值回退只告警一次"""
        from nas_photosync.target.sftp import SSHBackend

        config = _make_sftp_config(tmp_path)
        config._config["destination"]["sftp"]["strict_host_key_checking"] = None
        monkeypatch.setattr(SSHBackend, "test_connection", lambda self: True)
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            report = run_doctor(config, online=True)
        checks = {check["name"]: check for check in report["checks"]}
        assert checks["sftp_config"]["status"] == DOCTOR_OK
        assert checks["destination_connection"]["status"] == DOCTOR_OK
        assert caplog.text.count("strict_host_key_checking must be a boolean") == 1

    def test_doctor_online_unreachable_without_reason(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """在线连接失败且无原因时回退通用不可达说明"""

        class _UnreachableBackend:
            """不提供 last_connection_error 的不可达后端"""

            def test_connection(self) -> bool:
                """返回不可达"""
                return False

        config = _make_sftp_config(tmp_path)
        monkeypatch.setattr(
            "nas_photosync.app.runtime.build_backend",
            lambda *args, **kwargs: _UnreachableBackend(),
        )
        report = run_doctor(config, online=True)
        checks = {check["name"]: check for check in report["checks"]}
        check = checks["destination_connection"]
        assert check["detail"] == "unreachable"
        assert check["human_detail"] == "不可达"

    def test_timezone_extra_human_messages(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """timezonefinder 可用与缺失分支都生成本地化说明"""
        from nas_photosync.media import timezone as tz_module

        monkeypatch.setattr(tz_module, "timezonefinder_available", lambda: True)
        available = _check_timezone_extra()
        assert available.human_detail == "timezonefinder 可用于基于 GPS 的偏移查询"

        monkeypatch.setattr(tz_module, "timezonefinder_available", lambda: False)
        missing = _check_timezone_extra()
        assert missing.human_detail is not None
        assert "未安装 timezonefinder" in missing.human_detail

    def test_watch_preflight_accepts_valid_sftp_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """合法 SFTP 配置通过 watch 预检"""
        config = _make_sftp_config(tmp_path)
        monkeypatch.setattr(watch, "_check_openssh_commands", lambda: [])
        assert watch._preflight(config) is True

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("strict_host_key_checking", False),
            ("batch_mode", False),
            ("host", "-oProxyCommand=evil"),
            ("username", "-oProxyCommand=evil"),
        ],
    )
    def test_watch_preflight_rejects_invalid_sftp_config(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        field: str,
        value: object,
    ) -> None:
        """非法 SFTP 配置在 watch 预检阶段拒绝启动"""
        config = _make_sftp_config(tmp_path)
        config._config["destination"]["sftp"][field] = value
        monkeypatch.setattr(watch, "_check_openssh_commands", lambda: [])
        with caplog.at_level(logging.ERROR):
            assert watch._preflight(config) is False
        assert "Invalid SFTP configuration" in caplog.text
