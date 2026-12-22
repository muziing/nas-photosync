"""
配置必填校验、交互式配置向导与本机时区检测测试
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
import yaml

from nas_photosync.app import config_validation, config_wizard
from nas_photosync.app.config import Config
from nas_photosync.platforms.timezone import (
    _timezone_from_env,
    _timezone_from_windows,
    _valid_zone,
    detect_local_timezone,
)


@pytest.fixture(autouse=True)
def _english_catalog():
    """测试期间固定英文目录，避免其他测试切换语言影响文案断言"""
    from nas_photosync.core import i18n as core_i18n

    core_i18n.set_catalog("en", {})


def _write_key(tmp_path: Path) -> Path:
    """创建权限受限的假 SSH 私钥文件"""
    key = tmp_path / "id_ed25519"
    key.write_text("fake-key", encoding="utf-8")
    if os.name != "nt":
        key.chmod(0o600)
    return key


def _write_pass(tmp_path: Path, name: str = "webdav.pass") -> Path:
    """创建权限受限的假 WebDAV 密码文件"""
    path = tmp_path / name
    path.write_text("secret-pass\n", encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o600)
    return path


def _run_wizard(
    tmp_path: Path,
    inputs: list[str],
    *,
    profile: str | None = None,
    probe: tuple[bool, str] = (True, ""),
    monkeypatch: pytest.MonkeyPatch,
    detected_timezone: str | None = "Asia/Shanghai",
    path: Path | None = None,
) -> tuple[int, list[str], Path]:
    """以脚本输入运行向导并返回退出码、输出与配置路径"""
    config_path = path or (tmp_path / "config.yaml")
    outputs: list[str] = []
    iterator = iter(inputs)

    def fake_input(_prompt: str) -> str:
        """返回下一个脚本输入，耗尽时抛出 EOFError"""
        try:
            return next(iterator)
        except StopIteration as exc:
            raise EOFError from exc

    monkeypatch.setattr(
        config_wizard, "detect_local_timezone", lambda: detected_timezone
    )
    monkeypatch.setattr(config_wizard, "_probe_target", lambda _config: probe)
    code = config_wizard.run_config_wizard(
        config_path,
        profile=profile,
        input_fn=fake_input,
        output_fn=outputs.append,
    )
    return code, outputs, config_path


class TestConfigValidation:
    """必填项与字段校验函数"""

    @pytest.mark.parametrize("backend", ["sftp", "local", "webdav"])
    def test_missing_required_fields_on_defaults(self, tmp_path, backend):
        """默认空白配置在每个后端都报告缺失必填字段"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"]["backend"] = backend
        missing = config_validation.missing_required_fields(config)
        assert missing
        assert all("config init --interactive" in item.message for item in missing)

    def test_missing_fields_configured(self, tmp_path):
        """必填字段齐全时不再报告缺失"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"].update(
            {
                "photos_root": "/photos",
                "ledger_root": "/ledger",
                "sftp": {
                    "host": "nas.local",
                    "username": "user",
                    "key_path": "~/.ssh/id_ed25519",
                },
            }
        )
        assert config_validation.missing_required_fields(config) == []

    def test_missing_fields_placeholders_and_types(self, tmp_path):
        """旧占位符视为未配置，非字符串不当作缺失"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"]["sftp"]["host"] = "YOUR_NAS_HOST"
        config._config["destination"]["sftp"]["username"] = 123
        keys = [item.key for item in config_validation.missing_required_fields(config)]
        assert "destination.sftp.host" in keys
        assert "destination.sftp.username" not in keys

    def test_local_fallback_to_destination_roots(self, tmp_path):
        """local 后端目录为空但全局根目录已配置时不报缺失"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"].update(
            {"backend": "local", "photos_root": "/p", "ledger_root": "/l"}
        )
        assert config_validation.missing_required_fields(config) == []

    def test_sftp_field_validators(self):
        """SFTP 主机与用户名校验拒绝非法字符和占位符"""
        assert config_validation.validate_sftp_host(" 192.168.1.10 ") == "192.168.1.10"
        assert config_validation.validate_sftp_username("photos") == "photos"
        for bad in ("", "YOUR_NAS_HOST", "-oProxy", "nas local", "nas/path"):
            with pytest.raises(ValueError):
                config_validation.validate_sftp_host(bad)
        for bad in (
            "",
            "YOUR_NAS_USER",
            "-oProxy",
            "user name",
            "user@host",
            "a:b",
            r"a\b",
        ):
            with pytest.raises(ValueError):
                config_validation.validate_sftp_username(bad)

    def test_remote_path_validator(self):
        """远端路径必须是绝对 POSIX 路径且无控制字符"""
        assert config_validation.validate_remote_path("/Photos", "p") == "/Photos"
        for bad in ("", "Photos", "-x", "/bad\npath"):
            with pytest.raises(ValueError):
                config_validation.validate_remote_path(bad, "p")

    def test_local_directory_validator(self, tmp_path, monkeypatch):
        """本地目录校验绝对路径、控制字符与可写性"""
        target = tmp_path / "photos"
        assert config_validation.validate_local_directory(str(target), "p") == str(
            target
        )
        with pytest.raises(ValueError, match="required"):
            config_validation.validate_local_directory(" ", "p")
        with pytest.raises(ValueError, match="control"):
            config_validation.validate_local_directory(str(tmp_path / "bad\npath"), "p")
        with pytest.raises(ValueError, match="absolute"):
            config_validation.validate_local_directory("relative/path", "p")
        monkeypatch.setattr(os, "access", lambda *_args: False)
        with pytest.raises(ValueError, match="not writable"):
            config_validation.validate_local_directory(str(target), "p")

    def test_timezone_validator(self):
        """时区必须是合法 IANA 名称"""
        assert config_validation.validate_timezone(" Asia/Tokyo ") == "Asia/Tokyo"
        for bad in ("", "Not/AZone"):
            with pytest.raises(ValueError, match="timezone"):
                config_validation.validate_timezone(bad)

    def test_key_path_validator(self, tmp_path, monkeypatch):
        """SSH 私钥必须存在、为普通文件、可读且权限受限"""
        key = _write_key(tmp_path)
        assert config_validation.validate_sftp_key_path(str(key)) == str(key)
        with pytest.raises(ValueError, match="required"):
            config_validation.validate_sftp_key_path(" ")
        with pytest.raises(ValueError, match="control"):
            config_validation.validate_sftp_key_path("bad\nkey")
        with pytest.raises(ValueError, match="does not exist"):
            config_validation.validate_sftp_key_path(str(tmp_path / "missing"))
        with pytest.raises(ValueError, match="regular file"):
            config_validation.validate_sftp_key_path(str(tmp_path))
        if os.name != "nt":
            key.chmod(0o644)
            with pytest.raises(ValueError, match="chmod 600"):
                config_validation.validate_sftp_key_path(str(key))
            key.chmod(0o600)
        monkeypatch.setattr(os, "access", lambda *_args: False)
        with pytest.raises(ValueError, match="not readable"):
            config_validation.validate_sftp_key_path(str(key))

    def test_webdav_validators(self, tmp_path):
        """WebDAV URL、用户名与密码文件校验"""
        assert (
            config_validation.validate_webdav_url(
                " https://nas.example.test:5006/ ", allow_insecure_http=False
            )
            == "https://nas.example.test:5006"
        )
        with pytest.raises(ValueError, match="plaintext"):
            config_validation.validate_webdav_url(
                "http://nas.example.test", allow_insecure_http=False
            )
        assert config_validation.validate_webdav_username(" user ") == "user"
        with pytest.raises(ValueError, match="required"):
            config_validation.validate_webdav_username(" ")
        with pytest.raises(ValueError, match="control"):
            config_validation.validate_webdav_username("bad\nuser")
        password_file = _write_pass(tmp_path)
        assert config_validation.validate_webdav_password_file(
            str(password_file)
        ) == str(password_file)
        with pytest.raises(ValueError, match="required"):
            config_validation.validate_webdav_password_file(" ")
        with pytest.raises(ValueError):
            config_validation.validate_webdav_password_file(str(tmp_path / "missing"))


class TestTimezoneDetection:
    """本机 IANA 时区检测"""

    def test_valid_zone(self):
        """合法时区可通过校验，非法返回 None"""
        assert _valid_zone("Asia/Shanghai") == "Asia/Shanghai"
        assert _valid_zone("Not/AZone") is None
        assert _valid_zone(" ") is None

    def test_from_env(self, monkeypatch):
        """TZ 环境变量支持可选的冒号前缀"""
        monkeypatch.setenv("TZ", ":Asia/Tokyo")
        assert _timezone_from_env() == "Asia/Tokyo"
        monkeypatch.setenv("TZ", "Not/AZone")
        assert _timezone_from_env() is None
        monkeypatch.delenv("TZ", raising=False)
        assert _timezone_from_env() is None

    def test_from_windows(self, monkeypatch):
        """Windows tzutil 输出映射到 IANA 时区"""

        class Result:
            """假 subprocess 结果"""

            returncode = 0
            stdout = "China Standard Time\n"

        monkeypatch.setattr("subprocess.run", lambda *a, **k: Result())
        assert _timezone_from_windows() == "Asia/Shanghai"

        class BadResult:
            """失败结果"""

            returncode = 1
            stdout = ""

        monkeypatch.setattr("subprocess.run", lambda *a, **k: BadResult())
        assert _timezone_from_windows() is None

        class UnknownResult:
            """未知 Windows 时区 ID"""

            returncode = 0
            stdout = "Unknown Zone\n"

        monkeypatch.setattr("subprocess.run", lambda *a, **k: UnknownResult())
        assert _timezone_from_windows() is None

        def fail(*_a, **_k):
            """模拟 tzutil 不存在"""
            raise OSError("no tzutil")

        monkeypatch.setattr("subprocess.run", fail)
        assert _timezone_from_windows() is None

    def test_detect_prefers_env_then_platform(self, monkeypatch):
        """检测顺序：环境变量优先，其次按平台分支"""
        monkeypatch.setattr(
            "nas_photosync.platforms.timezone._timezone_from_env",
            lambda: "Asia/Tokyo",
        )
        monkeypatch.setattr(
            "nas_photosync.platforms.timezone._timezone_from_localtime",
            lambda: "Asia/Shanghai",
        )
        assert detect_local_timezone() == "Asia/Tokyo"
        monkeypatch.setattr(
            "nas_photosync.platforms.timezone._timezone_from_env", lambda: None
        )
        monkeypatch.setattr(sys, "platform", "linux")
        assert detect_local_timezone() == "Asia/Shanghai"
        monkeypatch.setattr(
            "nas_photosync.platforms.timezone._timezone_from_windows", lambda: None
        )
        monkeypatch.setattr(sys, "platform", "win32")
        assert detect_local_timezone() is None


class TestWizard:
    """交互式配置向导流程"""

    def test_new_sftp_profile_with_retry_and_save(self, tmp_path, monkeypatch):
        """首次 SFTP 配置：空值/非法输入重填，保存完整配置"""
        key = _write_key(tmp_path)
        inputs = [
            "",  # 主机必填
            "nas.local",
            "bad host",  # 用户名含空格
            "user",
            str(key),
            "/volume1/Photos",
            "/volume1/.nas-photosync/ledger",
            "",  # 接受检测到的时区 Asia/Shanghai
        ]
        code, outputs, path = _run_wizard(
            tmp_path, inputs, profile="client-sftp", monkeypatch=monkeypatch
        )
        assert code == 0
        assert path.exists()
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert data["config_version"] == 2
        assert data["destination"]["sftp"]["host"] == "nas.local"
        assert data["destination"]["photos_root"] == "/volume1/Photos"
        assert data["timezone"] == "Asia/Shanghai"
        # 未询问的高级字段写入完整默认值
        assert data["transfer"]["verify"]["mode"] == "size"
        assert any("This field is required" in line for line in outputs)
        assert any("Invalid value" in line for line in outputs)
        assert any("Saved configuration" in line for line in outputs)

    def test_new_local_with_backend_choice_and_timezone_edit(
        self, tmp_path, monkeypatch
    ):
        """无 profile 时通过菜单选择 local，修改时区并接受目录路径"""
        photos = tmp_path / "photos"
        ledger = tmp_path / "ledger"
        inputs = [
            "abc",  # 非数字非法输入
            "9",  # 越界序号
            "local",  # 接受 backend 名称
            str(photos),
            str(ledger),
            "Bad/Zone",
            "Asia/Tokyo",
        ]
        code, outputs, path = _run_wizard(
            tmp_path,
            inputs,
            monkeypatch=monkeypatch,
            detected_timezone=None,
        )
        assert code == 0
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert data["destination"]["backend"] == "local"
        assert data["destination"]["local"] == {
            "photos_dir": str(photos),
            "ledger_dir": str(ledger),
        }
        assert data["timezone"] == "Asia/Tokyo"
        assert any("Could not detect" in line for line in outputs)
        assert any("Invalid choice" in line for line in outputs)
        assert sum("Invalid choice" in line for line in outputs) == 2

    def test_webdav_flow_rejects_bad_url_and_password_file(self, tmp_path, monkeypatch):
        """WebDAV：拒绝明文 HTTP 与缺失密码文件，接受推荐根目录"""
        pass_file = _write_pass(tmp_path)
        inputs = [
            "http://nas.example.test",  # 未显式允许明文 HTTP
            "https://nas.example.test:5006/",
            "tester",
            str(tmp_path / "missing.pass"),
            str(pass_file),
            "",  # 接受默认 /Photos
            "",  # 接受默认 /.nas-photosync/ledger
            "",  # 时区
        ]
        code, outputs, path = _run_wizard(
            tmp_path, inputs, profile="webdav", monkeypatch=monkeypatch
        )
        assert code == 0
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert data["destination"]["backend"] == "webdav"
        assert data["destination"]["webdav"]["url"] == "https://nas.example.test:5006"
        assert data["destination"]["photos_root"] == "/Photos"
        assert data["destination"]["ledger_root"] == "/.nas-photosync/ledger"
        assert any("plaintext" in line for line in outputs)
        assert any("Invalid value" in line for line in outputs)

    def test_webdav_existing_allow_insecure_http(self, tmp_path, monkeypatch):
        """已有配置显式允许明文 HTTP 时向导接受 http URL"""
        pass_file = _write_pass(tmp_path)
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"].update(
            {
                "backend": "webdav",
                "photos_root": "/Photos",
                "ledger_root": "/.nas-photosync/ledger",
            }
        )
        config._config["destination"]["webdav"].update(
            {
                "url": "http://nas.example.test:5005",
                "username": "tester",
                "password_file": str(pass_file),
                "allow_insecure_http": True,
            }
        )
        config._config["timezone"] = "Asia/Shanghai"
        config.save()
        inputs = ["", "", "", "", "", "", ""]
        code, _outputs, path = _run_wizard(
            tmp_path, inputs, profile="webdav", monkeypatch=monkeypatch
        )
        assert code == 0
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert data["destination"]["webdav"]["url"] == "http://nas.example.test:5005"

    def test_edit_existing_prefills_and_keeps_values(self, tmp_path, monkeypatch):
        """编辑已有配置：回车保持旧值，只改一项并保留其他高级配置"""
        key = _write_key(tmp_path)
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"].update(
            {
                "backend": "sftp",
                "photos_root": "/old/photos",
                "ledger_root": "/old/ledger",
            }
        )
        config._config["destination"]["sftp"].update(
            {"host": "old.local", "username": "olduser", "key_path": str(key)}
        )
        config._config["photos"]["layout"] = "monthly"
        config._config["timezone"] = "Asia/Tokyo"
        config.save()
        original = yaml.safe_load(config.config_path.read_text(encoding="utf-8"))

        inputs = [
            "new.local",  # host 改为新值
            "",  # 其余全部回车保持
            "",
            "",
            "",
            "",
            "y",  # 确认保存
        ]
        code, outputs, path = _run_wizard(
            tmp_path,
            inputs,
            profile="sftp",
            monkeypatch=monkeypatch,
            path=config.config_path,
        )
        assert code == 0
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert data["destination"]["sftp"]["host"] == "new.local"
        assert data["destination"]["sftp"]["username"] == "olduser"
        assert data["photos"]["layout"] == "monthly"
        assert data["timezone"] == "Asia/Tokyo"
        assert original["destination"]["sftp"]["host"] == "old.local"
        joined = "\n".join(outputs)
        assert "Editing existing configuration" in joined
        assert "old.local -> new.local" in joined
        assert "Changes to be saved" in joined

    def test_edit_local_preserves_existing_directories(self, tmp_path, monkeypatch):
        """编辑 local 配置时旧目录作为默认值并可回车保持"""
        photos = tmp_path / "photos"
        ledger = tmp_path / "ledger"
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"].update(
            {
                "backend": "local",
                "local": {
                    "photos_dir": str(photos),
                    "ledger_dir": str(ledger),
                },
            }
        )
        config._config["timezone"] = "Asia/Shanghai"
        config.save()
        code, outputs, _path = _run_wizard(
            tmp_path,
            ["", "", "", "y"],
            profile="local",
            monkeypatch=monkeypatch,
            path=config.config_path,
        )
        assert code == 0
        assert any("Configuration unchanged" in line for line in outputs)

    def test_edit_changed_declined_does_not_write(self, tmp_path, monkeypatch):
        """编辑后拒绝保存时配置保持不变"""
        key = _write_key(tmp_path)
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"].update(
            {
                "backend": "sftp",
                "photos_root": "/p",
                "ledger_root": "/l",
            }
        )
        config._config["destination"]["sftp"].update(
            {"host": "old.local", "username": "user", "key_path": str(key)}
        )
        config.save()
        before = config.config_path.read_text(encoding="utf-8")
        code, outputs, _path = _run_wizard(
            tmp_path,
            ["new.local", "", "", "", "", "", "n"],
            profile="sftp",
            monkeypatch=monkeypatch,
            path=config.config_path,
        )
        assert code == 1
        assert config.config_path.read_text(encoding="utf-8") == before
        assert any("Cancelled" in line for line in outputs)

    def test_edit_confirm_retry(self, tmp_path, monkeypatch):
        """保存确认只接受 y/n，未知输入重问"""
        key = _write_key(tmp_path)
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"].update({"photos_root": "/p", "ledger_root": "/l"})
        config._config["destination"]["sftp"].update(
            {"host": "old.local", "username": "user", "key_path": str(key)}
        )
        config.save()
        code, outputs, _path = _run_wizard(
            tmp_path,
            ["new.local", "", "", "", "", "", "maybe", "yes"],
            profile="sftp",
            monkeypatch=monkeypatch,
            path=config.config_path,
        )
        assert code == 0
        assert any("Please answer y or n" in line for line in outputs)

    def test_connectivity_failure_warns_but_saves(self, tmp_path, monkeypatch):
        """只读连通性测试失败时打印警告并仍然保存配置"""
        key = _write_key(tmp_path)
        inputs = [
            "nas.local",
            "user",
            str(key),
            "/photos",
            "/ledger",
            "",
        ]
        code, outputs, path = _run_wizard(
            tmp_path,
            inputs,
            profile="sftp",
            probe=(False, "connection refused"),
            monkeypatch=monkeypatch,
        )
        assert code == 0
        assert path.exists()
        assert any("connectivity check failed" in line for line in outputs)
        assert any("connection refused" in line for line in outputs)

    def test_cancel_keyboard_interrupt_leaves_no_file(self, tmp_path, monkeypatch):
        """Ctrl+C 中止时不创建配置文件"""
        config_path = tmp_path / "config.yaml"

        def raise_interrupt(_prompt: str) -> str:
            """模拟 Ctrl+C"""
            raise KeyboardInterrupt

        code = config_wizard.run_config_wizard(
            config_path,
            profile="sftp",
            input_fn=raise_interrupt,
            output_fn=lambda _line: None,
        )
        assert code == 1
        assert not config_path.exists()

    def test_cancel_eof_leaves_no_file(self, tmp_path, monkeypatch):
        """EOF 中止被视为取消且不写文件"""
        config_path = tmp_path / "config.yaml"

        def raise_eof(_prompt: str) -> str:
            """模拟输入流结束"""
            raise EOFError

        code = config_wizard.run_config_wizard(
            config_path,
            profile="sftp",
            input_fn=raise_eof,
            output_fn=lambda _line: None,
        )
        assert code == 1
        assert not config_path.exists()

    def test_invalid_existing_yaml_returns_two(self, tmp_path, monkeypatch):
        """已有配置不是合法 YAML 映射时报错且不覆盖"""
        path = tmp_path / "config.yaml"
        path.write_text("- not\n- a\n- mapping\n", encoding="utf-8")
        before = path.read_text(encoding="utf-8")
        code, outputs, _ = _run_wizard(
            tmp_path, [], profile="sftp", monkeypatch=monkeypatch, path=path
        )
        assert code == 2
        assert path.read_text(encoding="utf-8") == before
        assert any("cannot read configuration" in line for line in outputs)

    def test_non_utf8_existing_config_reports_encoding(self, tmp_path, monkeypatch):
        """已有配置不是 UTF-8 时给出编码提示且不覆盖"""
        path = tmp_path / "config.yaml"
        original = "# 中文\nconfig_version: 2\n".encode("gbk")
        path.write_bytes(original)
        code, outputs, _ = _run_wizard(
            tmp_path, [], profile="sftp", monkeypatch=monkeypatch, path=path
        )
        assert code == 2
        assert path.read_bytes() == original
        assert any("UTF-8" in line for line in outputs)

    def test_unreadable_existing_config(self, tmp_path, monkeypatch):
        """读取配置抛出 OSError 时返回 2"""
        path = tmp_path / "config.yaml"
        path.write_text("config_version: 2\n", encoding="utf-8")

        def fail_open(*_args, **_kwargs):
            """模拟读取失败"""
            raise OSError("permission denied")

        monkeypatch.setattr("builtins.open", fail_open)
        code, outputs, _ = _run_wizard(
            tmp_path, [], profile="sftp", monkeypatch=monkeypatch, path=path
        )
        assert code == 2
        assert any("cannot read configuration" in line for line in outputs)

    def test_docker_profile_rejected(self, tmp_path, monkeypatch):
        """nas-docker 不能用于交互向导，提示使用模板"""
        code, outputs, path = _run_wizard(
            tmp_path, [], profile="nas-docker", monkeypatch=monkeypatch
        )
        assert code == 2
        assert not path.exists()
        assert any("mounted read-only" in line for line in outputs)

    def test_legacy_placeholder_treated_unconfigured_and_backup(
        self, tmp_path, monkeypatch
    ):
        """旧模板占位符不作为旧值；旧版配置保存前生成 .bak"""
        key = _write_key(tmp_path)
        path = tmp_path / "config.yaml"
        path.write_text(
            "nas:\n  host: YOUR_NAS_HOST\n  username: YOUR_NAS_USER\n"
            "  key_path: /tmp/key\nphotos:\n  root: /old/photos\n"
            "ledger:\n  remote_path: /old/ledger\n",
            encoding="utf-8",
        )
        inputs = [
            "",  # 占位符要求重填
            "nas.local",
            "user",
            str(key),
            "/photos",
            "/ledger",
            "",
            "y",
        ]
        code, outputs, _path = _run_wizard(
            tmp_path,
            inputs,
            profile="sftp",
            monkeypatch=monkeypatch,
            path=path,
        )
        assert code == 0
        assert (tmp_path / "config.yaml.bak").exists()
        assert any("This field is required" in line for line in outputs)
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert data["destination"]["sftp"]["host"] == "nas.local"
        assert data["config_version"] == 2

    def test_save_failure_returns_two(self, tmp_path, monkeypatch):
        """写入失败时返回 2 且输出错误"""
        key = _write_key(tmp_path)
        inputs = ["nas.local", "user", str(key), "/photos", "/ledger", ""]

        def fail_save(_self):
            """模拟写入磁盘失败"""
            raise OSError("disk full")

        monkeypatch.setattr(Config, "save", fail_save)
        code, outputs, _path = _run_wizard(
            tmp_path, inputs, profile="sftp", monkeypatch=monkeypatch
        )
        assert code == 2
        assert any("failed to save configuration" in line for line in outputs)

    def test_probe_local_and_backend_variants(self, tmp_path, monkeypatch):
        """探测辅助函数处理 local、成功、失败原因、异常与关闭"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"]["backend"] = "local"
        assert config_wizard._probe_target(config) == (True, "")

        class Backend:
            """假目标后端"""

            last_connection_error = "refused"

            def __init__(self, reachable: bool = False, boom: bool = False):
                """保存行为配置"""
                self.reachable = reachable
                self.boom = boom
                self.closed = False

            def test_connection(self) -> bool:
                """返回预设连通结果或抛异常"""
                if self.boom:
                    raise RuntimeError("boom")
                return self.reachable

            def close(self) -> None:
                """记录关闭调用"""
                self.closed = True

        config._config["destination"]["backend"] = "sftp"
        backend = Backend(reachable=False)
        monkeypatch.setattr(
            "nas_photosync.app.runtime.build_backend", lambda _config: backend
        )
        assert config_wizard._probe_target(config) == (False, "refused")
        assert backend.closed is True

        backend_ok = Backend(reachable=True)
        monkeypatch.setattr(
            "nas_photosync.app.runtime.build_backend", lambda _config: backend_ok
        )
        assert config_wizard._probe_target(config) == (True, "")

        backend_boom = Backend(boom=True)
        monkeypatch.setattr(
            "nas_photosync.app.runtime.build_backend", lambda _config: backend_boom
        )
        assert config_wizard._probe_target(config) == (False, "boom")

        def fail_build(_config):
            """模拟构建后端异常"""
            raise ValueError("bad config")

        monkeypatch.setattr("nas_photosync.app.runtime.build_backend", fail_build)
        assert config_wizard._probe_target(config) == (False, "bad config")

        class CloseBoom(Backend):
            """关闭连接抛异常的假后端"""

            def close(self) -> None:
                """始终失败"""
                raise RuntimeError("close failed")

        backend_close = CloseBoom(reachable=True)
        monkeypatch.setattr(
            "nas_photosync.app.runtime.build_backend", lambda _config: backend_close
        )
        assert config_wizard._probe_target(config) == (True, "")

    def test_format_change(self):
        """变更摘要格式化空值与非空值"""
        assert config_wizard._format_change(None) == config_wizard.tr("(not set)")
        assert config_wizard._format_change("") == config_wizard.tr("(not set)")
        assert config_wizard._format_change("x\n") == "x\\n"


class TestAdditionalCoverage:
    """补充覆盖边界分支"""

    def test_raw_string_and_configured_missing(self):
        """raw_string 处理非字符串；_configured 处理缺失键"""
        assert config_validation.raw_string({}, "x") == ""
        assert config_validation.raw_string({"x": " v "}, "x") == "v"
        assert config_validation.raw_string({"x": 1}, "x") == ""
        assert config_validation._configured({}, "x") is False

    def test_missing_fields_non_dict_groups(self, tmp_path):
        """destination 下各子分组不是字典时按空分组处理"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"]["sftp"] = "bad"
        config._config["destination"]["local"] = "bad"
        config._config["destination"]["webdav"] = "bad"
        for backend in ("sftp", "local", "webdav"):
            config._config["destination"]["backend"] = backend
            assert config_validation.missing_required_fields(config)

    def test_local_directory_no_existing_parent(self, monkeypatch, tmp_path):
        """绝对路径不存在任何已存在祖先时报告错误"""
        from pathlib import Path

        monkeypatch.setattr(Path, "exists", lambda _self: False)
        target = str(tmp_path / "nonexistent" / "x")
        with pytest.raises(ValueError, match="no existing parent"):
            config_validation.validate_local_directory(target, "p")

    def test_raw_helpers_and_usable(self, tmp_path):
        """Config 原始访问辅助与向导旧值判断"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        assert config.get_raw("a.b") is None
        config.set_raw("a.b", 1)
        config.set_raw("a", "not-a-dict")
        config.set_raw("a.b", 2)
        assert config.get_raw("a.b") == 2
        clone = config.clone()
        clone.set_raw("a.b", 3)
        assert config.get_raw("a.b") == 2
        assert clone.get_raw("a.b") == 3
        assert clone.config_path == config.config_path
        assert config_wizard._is_usable(123) is False
        assert config_wizard._is_usable("  YOUR_NAS_HOST ") is False
        assert config_wizard._is_usable("nas.local") is True
        assert config_validation.is_placeholder("YOUR_NAS_USER") is True

    def test_old_value_local_non_dict_falls_back(self, tmp_path):
        """local 分组非字典时旧值回退到全局 dest 字段"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config.set_raw("destination.backend", "local")
        config.set_raw("destination.local", "not-a-dict")
        config.set_raw("destination.photos_root", "/fallback")
        assert (
            config_wizard._old_value(config, "destination.photos_root") == "/fallback"
        )

    def test_ask_text_without_example_or_current(self):
        """_ask_text 在无示例、无旧值时可完成输入"""
        outputs: list[str] = []
        result = config_wizard._ask_text(
            outputs.append,
            lambda _p: "value",
            title="Title",
            description="Desc",
            current=None,
            example=None,
            validator=lambda v: v,
        )
        assert result == "value"
        assert any("Required" in line for line in outputs)

    def test_ask_choice_enter_numeric_and_eof(self):
        """_ask_choice 支持回车默认、序号选择和 EOF 中止"""
        outputs: list[str] = []
        options = (("a", "A"), ("b", "B"))
        assert (
            config_wizard._ask_choice(
                outputs.append,
                lambda _p: "",
                title="Pick",
                options=options,
                current=None,
            )
            == "a"
        )
        assert (
            config_wizard._ask_choice(
                outputs.append,
                lambda _p: "2",
                title="Pick",
                options=options,
                current="a",
            )
            == "b"
        )

        def eof(_prompt: str) -> str:
            """模拟 EOF"""
            raise EOFError

        with pytest.raises(KeyboardInterrupt):
            config_wizard._ask_choice(
                outputs.append, eof, title="Pick", options=options, current=None
            )

    def test_ask_confirm_eof(self):
        """_ask_confirm 遇到 EOF 视为中断"""

        def eof(_prompt: str) -> str:
            """模拟 EOF"""
            raise EOFError

        with pytest.raises(KeyboardInterrupt):
            config_wizard._ask_confirm(lambda _line: None, eof, "Save?")

    def test_final_missing_validation_failure(self, tmp_path, monkeypatch):
        """字段校验后若最终仍有缺失必填项则报错不保存"""
        from nas_photosync.app.config_validation import MissingField

        def fake_prompt(*_args, **_kwargs):
            """模拟未写入必填字段的询问过程"""
            return None

        monkeypatch.setattr(config_wizard, "_prompt_backend_fields", fake_prompt)
        monkeypatch.setattr(
            config_wizard,
            "missing_required_fields",
            lambda _c: [MissingField("x", "x is missing")],
        )
        monkeypatch.setattr(config_wizard, "detect_local_timezone", lambda: "UTC")
        code, outputs, path = _run_wizard(
            tmp_path, [""], profile="sftp", monkeypatch=monkeypatch
        )
        assert code == 2
        assert not path.exists()
        assert any("x is missing" in line for line in outputs)

    def test_new_config_without_changes_still_saves(self, tmp_path, monkeypatch):
        """首次配置即使没有任何字段差异也直接保存默认配置"""
        monkeypatch.setattr(config_wizard, "_prompt_backend_fields", lambda *_a: None)
        monkeypatch.setattr(config_wizard, "missing_required_fields", lambda _c: [])
        code, _outputs, path = _run_wizard(
            tmp_path,
            [""],
            profile="sftp",
            monkeypatch=monkeypatch,
            detected_timezone="Asia/Shanghai",
        )
        assert code == 0
        assert path.exists()

    def test_edit_save_confirmation_interrupted(self, tmp_path, monkeypatch):
        """编辑模式修改后在保存确认处中断不写文件"""
        key = _write_key(tmp_path)
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"].update(
            {
                "backend": "sftp",
                "photos_root": "/p",
                "ledger_root": "/l",
            }
        )
        config._config["destination"]["sftp"].update(
            {"host": "old.local", "username": "user", "key_path": str(key)}
        )
        config.save()
        before = config.config_path.read_text(encoding="utf-8")
        state = {"count": 0}
        answers = iter(["new.local", "", "", "", "", "", None])

        def fake_input(_prompt: str) -> str:
            """在确认问题处模拟 Ctrl+C"""
            value = next(answers)
            if value is None:
                raise KeyboardInterrupt
            return value

        monkeypatch.setattr(config_wizard, "detect_local_timezone", lambda: "UTC")
        monkeypatch.setattr(config_wizard, "_probe_target", lambda _config: (True, ""))
        code = config_wizard.run_config_wizard(
            config.config_path,
            profile="sftp",
            input_fn=fake_input,
            output_fn=lambda _line: state.__setitem__("count", state["count"] + 1),
        )
        assert code == 1
        assert config.config_path.read_text(encoding="utf-8") == before

    def test_localtime_file_variants(self, monkeypatch):
        """覆盖 /etc/localtime 符号链接与 /etc/timezone 各分支"""
        from nas_photosync.platforms import timezone as tz_module

        class FakePath:
            """可配置行为的假路径对象"""

            def __init__(self, path: str, *, resolved, read_fail=False, content=""):
                """保存路径行为配置"""
                self.path = path
                self._resolved = resolved
                self._read_fail = read_fail
                self._content = content

            def resolve(self):
                """返回预设目标或抛错"""
                if isinstance(self._resolved, Exception):
                    raise self._resolved
                return self._resolved

            def read_text(self, encoding: str = "utf-8"):
                """返回预设内容或抛读写错误"""
                if self._read_fail:
                    raise OSError("denied")
                return self._content

        class Factory:
            """根据路径字符串构造 FakePath"""

            def __init__(self, config):
                """保存测试配置"""
                self.config = config

            def __call__(self, path: str) -> FakePath:
                """返回对应路径的假对象"""
                return self.config[path]

        # 1) localtime 指向合法 zoneinfo 时区
        resolved = Path("/usr/share/zoneinfo/Asia/Tokyo")
        monkeypatch.setattr(
            tz_module,
            "Path",
            Factory(
                {
                    "/etc/localtime": FakePath("/etc/localtime", resolved=resolved),
                    "/etc/timezone": FakePath(
                        "/etc/timezone", resolved=None, content=""
                    ),
                }
            ),
        )
        assert tz_module._timezone_from_localtime() == "Asia/Tokyo"

        # 2) localtime resolve 抛错，回退 /etc/timezone
        monkeypatch.setattr(
            tz_module,
            "Path",
            Factory(
                {
                    "/etc/localtime": FakePath(
                        "/etc/localtime", resolved=OSError("missing")
                    ),
                    "/etc/timezone": FakePath(
                        "/etc/timezone", resolved=None, content="Asia/Shanghai\n"
                    ),
                }
            ),
        )
        assert tz_module._timezone_from_localtime() == "Asia/Shanghai"

        # 3) /etc/timezone 读取失败
        monkeypatch.setattr(
            tz_module,
            "Path",
            Factory(
                {
                    "/etc/localtime": FakePath(
                        "/etc/localtime", resolved=Path("/etc/localtime")
                    ),
                    "/etc/timezone": FakePath(
                        "/etc/timezone", resolved=None, read_fail=True
                    ),
                }
            ),
        )
        assert tz_module._timezone_from_localtime() is None

        # 4) /etc/timezone 为空
        monkeypatch.setattr(
            tz_module,
            "Path",
            Factory(
                {
                    "/etc/localtime": FakePath(
                        "/etc/localtime", resolved=Path("/etc/localtime")
                    ),
                    "/etc/timezone": FakePath(
                        "/etc/timezone", resolved=None, content=""
                    ),
                }
            ),
        )
        assert tz_module._timezone_from_localtime() is None

        # 5) localtime 指向非法时区名时回退 /etc/timezone
        monkeypatch.setattr(
            tz_module,
            "Path",
            Factory(
                {
                    "/etc/localtime": FakePath(
                        "/etc/localtime",
                        resolved=Path("/usr/share/zoneinfo/Not/AZone"),
                    ),
                    "/etc/timezone": FakePath(
                        "/etc/timezone", resolved=None, content=""
                    ),
                }
            ),
        )
        assert tz_module._timezone_from_localtime() is None

    def test_invalid_inputs_report_required_and_missing_fields_runtime(
        self, tmp_path, monkeypatch
    ):
        """空配置在 doctor、watch 预检与 build_backend 中清晰报错"""
        from nas_photosync.app import watch
        from nas_photosync.app.doctor import DOCTOR_ERROR, run_doctor
        from nas_photosync.app.runtime import TargetConfigError, build_backend

        config = Config(config_path=str(tmp_path / "config.yaml"))
        report = run_doctor(config, online=True)
        checks = {check["name"]: check for check in report["checks"]}
        assert checks["required_fields"]["status"] == DOCTOR_ERROR
        assert "destination.photos_root" in checks["required_fields"]["detail"]
        assert checks["destination_connection"]["status"] == DOCTOR_ERROR
        assert watch._preflight(config) is False
        with pytest.raises(TargetConfigError, match="missing required configuration"):
            build_backend(config)
