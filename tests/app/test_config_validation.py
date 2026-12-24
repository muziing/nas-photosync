"""配置必填项与字段校验函数测试"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from nas_photosync.app import config_validation
from nas_photosync.app.config import Config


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
