"""
配置模块测试
"""

from pathlib import Path

import pytest
import yaml

from snapsync.config import Config


class TestConfig:
    """配置类测试"""

    def test_default_config_creation(self, tmp_path):
        """测试默认配置创建"""
        config_path = tmp_path / "config.yaml"
        config = Config(config_path=str(config_path))

        # 验证配置文件已创建
        assert config_path.exists()

        # 验证默认配置项
        assert config.nas["host"] == "YOUR_NAS_HOST"
        assert config.nas["port"] == 22
        assert config.nas["remote_path"] == "/volume1/Photos"
        assert config.nas["known_hosts"] == "~/.ssh/known_hosts"
        assert config.nas["strict_host_key_checking"] is True
        assert config.sd_card["min_size_gb"] == 30
        assert config.sd_card["max_size_gb"] == 256
        assert config.logging["level"] == "INFO"
        assert config.database["path"].endswith("cache.db")
        assert config.ledger["remote_path"] == "/volume1/.snapsync/ledger"
        assert config.audit["nice"] == 19
        assert config.audit["ionice_class"] == 3
        assert config.watch["poll_interval_sec"] == 1.0
        assert config.watch["settle_sec"] == 2.0
        assert config.watch["timeout_sec"] == 0
        assert config.watch["mount_roots"] == []
        assert config.watch["include_fixed_drives"] is False

    def test_non_mapping_config_falls_back_to_defaults(self, tmp_path):
        """配置文件顶层不是映射时按空配置处理"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("- item1\n- item2\n", encoding="utf-8")

        config = Config(config_path=str(config_path))

        assert config.nas["host"] == "YOUR_NAS_HOST"

    def test_load_existing_config(self, tmp_path):
        """测试加载已存在的配置文件"""
        config_path = tmp_path / "config.yaml"

        # 创建自定义配置
        custom_config = {
            "nas": {
                "host": "192.168.1.100",
                "port": 2222,
                "username": "testuser",
                "key_path": "~/.ssh/test_key",
                "remote_path": "/test/path",
            },
            "sd_card": {
                "mount_point": "/mnt/test",
                "photo_pattern": "IMG_*.JPG",
                "min_size_gb": 16,
                "max_size_gb": 128,
            },
            "database": {
                "path": "/test/db.sqlite",
                "backup_path": "/test/backup",
                "backup_to_nas": False,
            },
            "logging": {
                "level": "DEBUG",
                "file": "/test/log.txt",
                "max_size_mb": 5,
                "backup_count": 3,
            },
            "audio": {
                "use_pc_speaker": False,
                "success_pattern": "custom",
                "failure_pattern": "custom",
            },
        }

        with open(config_path, "w") as f:
            yaml.dump(custom_config, f)

        # 加载配置
        config = Config(config_path=str(config_path))

        # 验证配置已加载
        assert config.nas["host"] == "192.168.1.100"
        assert config.nas["port"] == 2222
        assert config.sd_card["photo_pattern"] == "IMG_*.JPG"
        assert config.logging["level"] == "DEBUG"

    def test_config_get_method(self, tmp_path):
        """测试配置 get 方法"""
        config_path = tmp_path / "config.yaml"
        config = Config(config_path=str(config_path))

        # 测试嵌套访问
        assert config.get("nas.host") == "YOUR_NAS_HOST"
        assert config.get("nas.port") == 22
        assert config.get("logging.level") == "INFO"

        # 测试默认值
        assert config.get("nonexistent.key", "default") == "default"
        assert config.get("nas.nonexistent", 123) == 123

    def test_partial_config_gets_new_defaults(self, tmp_path):
        """旧配置缺少的新字段会被默认配置补齐"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("nas:\n  host: test.host\n", encoding="utf-8")

        config = Config(config_path=str(config_path))
        assert config.nas["host"] == "test.host"
        assert config.nas["known_hosts"] == "~/.ssh/known_hosts"
        assert config.ledger["segment_max_events"] == 500
        assert config.database["path"].endswith("cache.db")
        assert config.watch["poll_interval_sec"] == 1.0
        assert config.watch["include_fixed_drives"] is False

    def test_config_properties(self, tmp_path):
        """测试配置属性访问"""
        config_path = tmp_path / "config.yaml"
        config = Config(config_path=str(config_path))

        # 测试各个属性
        assert isinstance(config.nas, dict)
        assert isinstance(config.sd_card, dict)
        assert isinstance(config.database, dict)
        assert isinstance(config.logging, dict)
        assert isinstance(config.audio, dict)
        assert isinstance(config.watch, dict)

        # 验证必需的配置项存在
        assert "host" in config.nas
        assert "mount_point" in config.sd_card
        assert "path" in config.database
        assert "level" in config.logging

    def test_eject_after_sync_default(self, tmp_path):
        """sd_card.eject_after_sync 默认值为 auto"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        assert config.sd_card["eject_after_sync"] == "auto"
        assert config.eject_after_sync == "auto"

    def test_eject_after_sync_valid_values(self, tmp_path):
        """合法取值会原样返回（大小写与空白被规范化）"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        for value in ("auto", "always", "never"):
            config._config["sd_card"]["eject_after_sync"] = value
            assert config.eject_after_sync == value
        config._config["sd_card"]["eject_after_sync"] = " ALWAYS "
        assert config.eject_after_sync == "always"

    def test_eject_after_sync_invalid_falls_back_to_auto(self, tmp_path):
        """非法取值回退为 auto，避免同步流程因配置错误中断"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["sd_card"]["eject_after_sync"] = "sometimes"
        assert config.eject_after_sync == "auto"

    def test_watch_settings_defaults(self, tmp_path):
        """watch_settings 返回校验后的默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        settings = config.watch_settings()
        assert settings.poll_interval_sec == 1.0
        assert settings.settle_sec == 2.0
        assert settings.timeout_sec == 0.0
        assert settings.mount_roots == ()
        assert settings.include_fixed_drives is False

    def test_watch_settings_reads_values(self, tmp_path):
        """watch_settings 读取并规范化配置值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["watch"]["poll_interval_sec"] = 2
        config._config["watch"]["settle_sec"] = 0
        config._config["watch"]["timeout_sec"] = 30
        config._config["watch"]["mount_roots"] = [" /mnt/a ", "/mnt/b"]
        config._config["watch"]["include_fixed_drives"] = True

        settings = config.watch_settings()
        assert settings.poll_interval_sec == 2.0
        assert settings.settle_sec == 0.0
        assert settings.timeout_sec == 30.0
        assert settings.mount_roots == ("/mnt/a", "/mnt/b")
        assert settings.include_fixed_drives is True

    @pytest.mark.parametrize(
        ("key", "value"),
        [
            ("poll_interval_sec", 0),
            ("poll_interval_sec", -1),
            ("poll_interval_sec", "fast"),
            ("settle_sec", -1),
            ("timeout_sec", -1),
            ("mount_roots", "/mnt"),
            ("mount_roots", [123]),
            ("include_fixed_drives", "yes"),
        ],
    )
    def test_watch_settings_rejects_invalid_values(self, tmp_path, key, value):
        """非法 watch 配置抛出 ValueError"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["watch"][key] = value
        with pytest.raises(ValueError):
            config.watch_settings()

    def test_override_eject_after_sync(self, tmp_path):
        """可以临时覆盖卸载策略"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config.override_eject_after_sync("never")
        assert config.eject_after_sync == "never"
        with pytest.raises(ValueError):
            config.override_eject_after_sync("sometimes")

    def test_default_config_path_uses_home(self, tmp_path, monkeypatch):
        """未指定路径时使用用户主目录下的默认配置"""
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        config = Config()

        expected = tmp_path / ".config" / "snapsync" / "config.yaml"
        assert config.config_path == expected
        assert expected.exists()

    def test_watch_settings_allows_none_mount_roots(self, tmp_path):
        """mount_roots 为 None 时按空列表处理"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["watch"]["mount_roots"] = None
        assert config.watch_settings().mount_roots == ()

    def test_get_returns_default_when_intermediate_not_dict(self, tmp_path):
        """点号路径中间节点不是字典时返回默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        assert config.get("nas.host.extra", "fallback") == "fallback"

    def test_fast_skip_defaults(self, tmp_path):
        """快速跳过默认配置"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        assert config.fast_skip_known == "auto"
        assert config.verify_sample == 50
        assert config.full_hash_interval_days == 0

    def test_manifest_path_defaults_to_cache_sibling(self, tmp_path):
        """未配置 manifest_path 时使用 cache.db 同目录"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["database"]["path"] = str(tmp_path / "state" / "cache.db")
        assert config.manifest_path == tmp_path / "state" / "manifest.db"

    def test_manifest_path_explicit(self, tmp_path):
        """可以显式配置清单路径"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["database"]["manifest_path"] = str(tmp_path / "m.db")
        assert config.manifest_path == tmp_path / "m.db"

    def test_fast_skip_invalid_values_fall_back(self, tmp_path):
        """非法快速跳过配置回退默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["performance"]["fast_skip_known"] = "sometimes"
        config._config["performance"]["verify_sample"] = -1
        config._config["performance"]["full_hash_interval_days"] = "soon"

        assert config.fast_skip_known == "auto"
        assert config.verify_sample == 50
        assert config.full_hash_interval_days == 0
