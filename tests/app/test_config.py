"""配置模块测试"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
import yaml

from nas_photosync.app.config import Config, ConfigLoadError
from nas_photosync.app.config_defaults import default_config


class TestConfig:
    """配置类测试"""

    def test_default_config_creation(self, tmp_path):
        """测试默认配置创建"""
        config_path = tmp_path / "config.yaml"
        config = Config(config_path=str(config_path))

        # 验证配置文件已创建
        assert config_path.exists()

        # 验证默认配置项：需要用户填写的字段统一留空
        assert config.nas["host"] == ""
        assert config.nas["port"] == 22
        assert "remote_path" not in config.nas
        assert config.photos["root"] == ""
        assert config.photo_root == ""
        assert config.photos["layout"] == "flat"
        assert config.photo_layout == "flat"
        assert config.include_videos is True
        assert config.nas["known_hosts"] == "~/.ssh/known_hosts"
        assert config.nas["strict_host_key_checking"] is True

        assert config.storage["eject_after_sync"] == "auto"
        assert config.logging["level"] == "INFO"
        assert config.database["path"].endswith("cache.db")
        assert config.ledger_root == ""
        assert config.audit["nice"] == 19
        assert config.audit["ionice_class"] == 3
        assert config.upload["verify"]["mode"] == "size"
        assert config.upload["remote_fsync"] == "auto"
        assert config.fast_skip["known"] == "auto"
        assert config.performance["max_cache_size_gb"] == 20
        assert config.performance["cache_min_free_gb"] == 5
        assert config.performance["cache_retention_days"] == 7
        assert config.watch["poll_interval_sec"] == 1.0
        assert config.watch["settle_sec"] == 2.0
        assert config.watch["timeout_sec"] == 0
        assert "mount_roots" not in config.watch
        assert "include_fixed_drives" not in config.watch

    def test_non_mapping_config_falls_back_to_defaults(self, tmp_path):
        """配置文件顶层不是映射时按空配置处理"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("- item1\n- item2\n", encoding="utf-8")

        config = Config(config_path=str(config_path))

        assert config.nas["host"] == ""

    def test_load_existing_config(self, tmp_path):
        """测试加载已存在的配置文件"""
        config_path = tmp_path / "config.yaml"

        custom_config = {
            "nas": {
                "host": "192.168.1.100",
                "port": 2222,
                "username": "testuser",
                "key_path": "~/.ssh/test_key",
            },
            "photos": {
                "root": "/test/path",
                "layout": "monthly",
            },
            "storage": {
                "eject_after_sync": "never",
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
            "sound": {
                "mode": "buzzer",
                "volume": 0.5,
                "success_pattern": "double",
                "failure_pattern": "falling",
            },
            "notifications": {
                "mode": "off",
                "timeout_sec": 3,
                "notify_no_photos": False,
                "show_mount_point": False,
            },
        }

        with open(config_path, "w", encoding="utf-8") as f:
            yaml.dump(custom_config, f)

        config = Config(config_path=str(config_path))

        assert config.nas["host"] == "192.168.1.100"
        assert config.nas["port"] == 2222
        assert config.photo_root == "/test/path"
        assert config.photo_layout == "monthly"
        assert config.storage["eject_after_sync"] == "never"
        assert config.eject_after_sync == "never"
        assert config.logging["level"] == "DEBUG"
        assert config.sound["mode"] == "buzzer"
        assert config.notifications["mode"] == "off"

    def test_config_get_method(self, tmp_path):
        """测试配置 get 方法"""
        config_path = tmp_path / "config.yaml"
        config = Config(config_path=str(config_path))

        assert config.get("nas.host") == ""
        assert config.get("nas.port") == 22
        assert config.get("logging.level") == "INFO"
        assert config.get("nonexistent.key", "default") == "default"
        assert config.get("nas.nonexistent", 123) == 123

    def test_partial_config_gets_new_defaults(self, tmp_path):
        """配置缺少的新字段会被默认配置补齐"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("nas:\n  host: test.host\n", encoding="utf-8")

        config = Config(config_path=str(config_path))
        assert config.nas["host"] == "test.host"
        assert config.nas["known_hosts"] == "~/.ssh/known_hosts"
        assert config.ledger["segment_max_events"] == 500
        assert config.database["path"].endswith("cache.db")
        assert config.watch["poll_interval_sec"] == 1.0
        assert config.storage["eject_after_sync"] == "auto"

    def test_config_properties(self, tmp_path):
        """测试配置属性访问"""
        config_path = tmp_path / "config.yaml"
        config = Config(config_path=str(config_path))

        assert isinstance(config.nas, dict)
        assert isinstance(config.storage, dict)
        assert isinstance(config.database, dict)
        assert isinstance(config.logging, dict)
        assert isinstance(config.sound, dict)
        assert isinstance(config.notifications, dict)
        assert isinstance(config.watch, dict)

        assert "host" in config.nas
        assert "eject_after_sync" in config.storage
        assert "path" in config.database
        assert "level" in config.logging

    def test_photo_layout_reads_and_normalizes(self, tmp_path):
        """photos.layout 支持 flat/monthly，并规范化大小写与空白"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        for value in ("flat", "monthly", " MONTHLY "):
            config._config["photos"]["layout"] = value
            assert config.photo_layout == value.strip().lower()

    def test_photo_layout_invalid_falls_back_to_flat(self, tmp_path):
        """非法布局回退 flat，避免同步因配置错误中断"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["photos"]["layout"] = "yearly"
        assert config.photo_layout == "flat"

    def test_photo_root_empty_is_unconfigured(self, tmp_path, caplog):
        """photos.root 为空时保持为空并告警提示配置"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"]["photos_root"] = "   "
        assert config.photo_root == ""
        assert "photos.root is empty" in caplog.text

    def test_photos_section_not_mapping(self, tmp_path):
        """photos 不是映射时按空配置处理"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["photos"] = "monthly"
        assert config.photos == {}
        assert config.photo_root == ""
        assert config.photo_layout == "flat"

    def test_eject_after_sync_default(self, tmp_path):
        """storage.eject_after_sync 默认值为 auto"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        assert config.storage["eject_after_sync"] == "auto"
        assert config.eject_after_sync == "auto"

    def test_eject_after_sync_valid_values(self, tmp_path):
        """合法取值会原样返回（大小写与空白被规范化）"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        for value in ("auto", "always", "never"):
            config._config["source"]["eject"] = value
            assert config.eject_after_sync == value
        config._config["source"]["eject"] = " ALWAYS "
        assert config.eject_after_sync == "always"

    def test_eject_after_sync_invalid_falls_back_to_auto(self, tmp_path):
        """非法取值回退为 auto，避免同步流程因配置错误中断"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["source"]["eject"] = "sometimes"
        assert config.eject_after_sync == "auto"

    def test_watch_settings_defaults(self, tmp_path):
        """watch_settings 返回校验后的默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        settings = config.watch_settings()
        assert settings.poll_interval_sec == 1.0
        assert settings.settle_sec == 2.0
        assert settings.timeout_sec == 0.0

    def test_watch_settings_reads_values(self, tmp_path):
        """watch_settings 读取并规范化配置值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["source"]["watch"]["poll_interval_sec"] = 2
        config._config["source"]["watch"]["settle_sec"] = 0
        config._config["source"]["watch"]["timeout_sec"] = 30

        settings = config.watch_settings()
        assert settings.poll_interval_sec == 2.0
        assert settings.settle_sec == 0.0
        assert settings.timeout_sec == 30.0

    @pytest.mark.parametrize(
        ("key", "value"),
        [
            ("poll_interval_sec", 0),
            ("poll_interval_sec", -1),
            ("poll_interval_sec", "fast"),
            ("settle_sec", -1),
            ("timeout_sec", -1),
        ],
    )
    def test_watch_settings_rejects_invalid_values(self, tmp_path, key, value):
        """非法 watch 配置抛出 ValueError"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["source"]["watch"][key] = value
        with pytest.raises(ValueError):
            config.watch_settings()

    def test_override_eject_after_sync(self, tmp_path):
        """可以临时覆盖卸载策略"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config.override_eject_after_sync("never")
        assert config.eject_after_sync == "never"
        assert config.storage["eject_after_sync"] == "never"
        with pytest.raises(ValueError):
            config.override_eject_after_sync("sometimes")

    def test_default_config_path_uses_home(self, tmp_path, monkeypatch):
        """未指定路径时使用用户主目录下的默认配置"""
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        config = Config()

        expected = tmp_path / ".config" / "nas-photosync" / "config.yaml"
        assert config.config_path == expected
        assert expected.exists()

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
        assert config.verified_ttl_days == 0
        assert config.fast_skip["known"] == "auto"

    def test_upload_verify_defaults(self, tmp_path):
        """上传后校验默认配置"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        assert config.upload_verify_mode == "size"
        assert config.upload_verify_sample_percent == 10
        assert config.upload_remote_fsync == "auto"
        assert config.upload["verify"]["mode"] == "size"

    def test_upload_verify_reads_values(self, tmp_path):
        """上传后校验读取并规范化配置值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["transfer"]["verify"]["mode"] = " HASH "
        config._config["transfer"]["verify"]["sample_percent"] = 50
        config._config["transfer"]["remote_fsync"] = "OFF"

        assert config.upload_verify_mode == "hash"
        assert config.upload_verify_sample_percent == 50
        assert config.upload_remote_fsync == "off"

    def test_upload_verify_invalid_values_fall_back(self, tmp_path):
        """非法上传校验配置回退默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["transfer"]["verify"]["mode"] = "checksum"
        config._config["transfer"]["verify"]["sample_percent"] = 101
        config._config["transfer"]["remote_fsync"] = "sometimes"

        assert config.upload_verify_mode == "size"
        assert config.upload_verify_sample_percent == 10
        assert config.upload_remote_fsync == "auto"

    def test_upload_verify_auto_deprecated_falls_back_size(self, tmp_path, caplog):
        """verify.mode: auto 已废弃，告警并回退 size，而非静默按 off"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["transfer"]["verify"]["mode"] = " AUTO "

        with caplog.at_level(logging.WARNING):
            assert config.upload_verify_mode == "size"
        assert "transfer.verify.mode 'auto' is deprecated" in caplog.text

    def test_upload_verify_off_yaml_boolean(self, tmp_path):
        """YAML 把未加引号的 off 解析为布尔值时仍按 off 处理"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["transfer"]["verify"]["mode"] = False
        assert config.upload_verify_mode == "off"

    def test_upload_timeout_defaults(self, tmp_path):
        """上传超时默认按文件大小自动计算"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        assert config.upload_timeout_mode == "auto"
        assert config.upload_timeout_base_sec == 300
        assert config.upload_min_speed_mib_s == 2.0
        assert config.upload_timeout_max_sec == 21600
        assert config.upload_temp_max_age_hours == 72.0

    def test_upload_timeout_reads_values(self, tmp_path):
        """上传超时读取并规范化配置值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["transfer"]["timeout"] = {
            "mode": " FIXED ",
            "base_sec": 900,
            "min_speed_mib_s": 1.5,
            "max_sec": 7200,
        }
        config._config["transfer"]["temp"] = {"max_age_hours": 24}

        assert config.upload_timeout_mode == "fixed"
        assert config.upload_timeout_base_sec == 900
        assert config.upload_min_speed_mib_s == 1.5
        assert config.upload_timeout_max_sec == 7200
        assert config.upload_temp_max_age_hours == 24.0

    def test_upload_timeout_invalid_values_fall_back(self, tmp_path):
        """非法上传超时配置回退默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["transfer"]["timeout"] = {
            "mode": "sometimes",
            "base_sec": 0,
            "min_speed_mib_s": -1,
            "max_sec": "many",
        }
        config._config["transfer"]["temp"] = {"max_age_hours": -2}

        assert config.upload_timeout_mode == "auto"
        assert config.upload_timeout_base_sec == 300
        assert config.upload_min_speed_mib_s == 2.0
        assert config.upload_timeout_max_sec == 21600
        assert config.upload_temp_max_age_hours == 72.0

    def test_upload_timeout_max_not_below_base(self, tmp_path):
        """单文件上限小于基础预算时自动抬高到基础预算"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["transfer"]["timeout"] = {
            "base_sec": 600,
            "max_sec": 300,
        }
        assert config.upload_timeout_max_sec == 600

    def test_upload_temp_zero_disables_cleanup(self, tmp_path):
        """临时文件清理阈值 0 表示关闭"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["transfer"]["temp"] = {"max_age_hours": 0}
        assert config.upload_temp_max_age_hours == 0.0

    def test_upload_timeout_section_not_mapping(self, tmp_path):
        """timeout/temp 不是映射时按空配置处理"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["transfer"]["timeout"] = "invalid"
        config._config["transfer"]["temp"] = "invalid"

        assert config.upload_timeout == {}
        assert config.upload_temp == {}
        assert config.upload_timeout_mode == "auto"

    def test_rename_policy_defaults_and_values(self, tmp_path):
        """重命名策略默认值与合法配置读取"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        assert config.rename_policy == {
            "timeout_sec": 60,
            "retries": 1,
            "retry_backoff_sec": 1.0,
        }
        assert config.rename_timeout_sec == 60.0
        assert config.rename_retries == 1
        assert config.rename_retry_backoff_sec == 1.0

        config._config["transfer"]["rename"] = {
            "timeout_sec": 12.5,
            "retries": 3,
            "retry_backoff_sec": 0,
        }
        assert config.rename_timeout_sec == 12.5
        assert config.rename_retries == 3
        assert config.rename_retry_backoff_sec == 0.0

    def test_rename_policy_invalid_values_fall_back(self, tmp_path):
        """非法重命名策略配置回退默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["transfer"]["rename"] = {
            "timeout_sec": 0,
            "retries": -1,
            "retry_backoff_sec": -2,
        }
        assert config.rename_timeout_sec == 60.0
        assert config.rename_retries == 1
        assert config.rename_retry_backoff_sec == 1.0

        config._config["transfer"]["rename"] = {
            "timeout_sec": "soon",
            "retries": "many",
            "retry_backoff_sec": "later",
        }
        assert config.rename_timeout_sec == 60.0
        assert config.rename_retries == 1
        assert config.rename_retry_backoff_sec == 1.0

        config._config["transfer"]["rename"] = "invalid"
        assert config.rename_policy == {}
        assert config.rename_timeout_sec == 60.0
        assert config.rename_retries == 1
        assert config.rename_retry_backoff_sec == 1.0

    def test_journal_dir_follows_ledger_local_dir(self, tmp_path):
        """journal 目录位于账本本地目录的上级"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
        assert config.journal_dir == tmp_path / "state" / "journal"

    def test_upload_section_not_mapping(self, tmp_path):
        """upload 不是映射时按空配置处理"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["transfer"] = "invalid"
        assert config.upload == {}
        assert config.upload_verify_mode == "size"

    def test_fast_skip_section_not_mapping(self, tmp_path):
        """fast_skip 不是映射时按空配置处理"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["fast_skip"] = "invalid"
        assert config.fast_skip == {}
        assert config.fast_skip_known == "auto"

    def test_manifest_path_defaults_to_cache_sibling(self, tmp_path):
        """未配置 manifest_path 时使用 cache.db 同目录"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["state"]["database"] = str(tmp_path / "state" / "cache.db")
        assert config.manifest_path == tmp_path / "state" / "manifest.db"

    def test_manifest_path_explicit(self, tmp_path):
        """可以显式配置清单路径"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["state"]["manifest"] = str(tmp_path / "m.db")
        assert config.manifest_path == tmp_path / "m.db"

    def test_fast_skip_invalid_values_fall_back(self, tmp_path):
        """非法快速跳过配置回退默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["fast_skip"]["known"] = "sometimes"
        config._config["fast_skip"]["verify_sample"] = -1
        config._config["fast_skip"]["full_hash_interval_days"] = "soon"
        config._config["fast_skip"]["verified_ttl_days"] = -5

        assert config.fast_skip_known == "auto"
        assert config.verify_sample == 50
        assert config.full_hash_interval_days == 0
        assert config.verified_ttl_days == 0

    def test_fast_skip_known_accepts_yaml_false_as_off(self, tmp_path):
        """fast_skip.known 的 YAML 布尔 false 应等同于 off"""
        path = tmp_path / "config.yaml"
        path.write_text("fast_skip:\n  known: off\n", encoding="utf-8")
        config = Config(config_path=str(path))
        assert config.fast_skip_known == "off"

    def test_fast_skip_verified_ttl_days_reads_value(self, tmp_path):
        """verified_ttl_days 接受非负整数"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["fast_skip"]["verified_ttl_days"] = 30
        assert config.verified_ttl_days == 30

    def test_fast_skip_verified_ttl_days_rejects_overflow_and_huge_values(
        self, tmp_path, caplog
    ):
        """超大或溢出值回退默认值并告警，不触发 timedelta 溢出"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["fast_skip"]["verified_ttl_days"] = float("inf")
        config._config["fast_skip"]["verify_sample"] = float("inf")
        with caplog.at_level(logging.WARNING):
            assert config.verified_ttl_days == 0
            assert config.verify_sample == 50
        assert "is not an integer" in caplog.text

        config._config["fast_skip"]["verified_ttl_days"] = 10**100
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            assert config.verified_ttl_days == 36500
        assert "is too large" in caplog.text
        assert "clamping to the maximum" in caplog.text
        assert "fast_skip.verified_ttl_days" in caplog.text

    def test_old_performance_fast_skip_fields_are_ignored(self, tmp_path):
        """旧 performance 下的快速跳过字段不再读取"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["performance"] = {
            "fast_skip_known": "off",
            "verify_sample": 7,
            "full_hash_interval_days": 3,
        }

        assert config.fast_skip_known == "auto"
        assert config.verify_sample == 50
        assert config.full_hash_interval_days == 0

    def test_sound_settings_defaults(self, tmp_path):
        """sound_settings 返回校验后的默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        settings = config.sound_settings()
        assert settings.mode == "auto"
        assert settings.volume == 0.8
        assert settings.success_pattern == "rising"
        assert settings.failure_pattern == "falling"

    def test_sound_settings_reads_values(self, tmp_path):
        """sound_settings 读取并规范化配置值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["feedback"]["sound"]["mode"] = " BUZZER "
        config._config["feedback"]["sound"]["volume"] = 0.25
        config._config["feedback"]["sound"]["success_pattern"] = "double"
        config._config["feedback"]["sound"]["failure_pattern"] = "none"

        settings = config.sound_settings()
        assert settings.mode == "buzzer"
        assert settings.volume == 0.25
        assert settings.success_pattern == "double"
        assert settings.failure_pattern == "none"

    def test_sound_settings_invalid_falls_back(self, tmp_path):
        """非法声音配置回退默认值，避免同步中断"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["feedback"]["sound"]["mode"] = "loud"
        config._config["feedback"]["sound"]["volume"] = 2
        config._config["feedback"]["sound"]["success_pattern"] = "custom"
        config._config["feedback"]["sound"]["failure_pattern"] = "custom"

        settings = config.sound_settings()
        assert settings.mode == "auto"
        assert settings.volume == 0.8
        assert settings.success_pattern == "rising"
        assert settings.failure_pattern == "falling"

    def test_sound_volume_non_numeric_falls_back(self, tmp_path):
        """音量不是数字时回退默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["feedback"]["sound"]["volume"] = "loud"
        assert config.sound_settings().volume == 0.8

    def test_notification_settings_defaults(self, tmp_path):
        """notification_settings 返回默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        settings = config.notification_settings()
        assert settings.mode == "auto"
        assert settings.timeout_sec == 6.0
        assert settings.notify_no_photos is True
        assert settings.notify_started is True
        assert settings.notify_ejected is True
        assert settings.show_mount_point is True

    def test_notification_settings_reads_values(self, tmp_path):
        """notification_settings 读取并规范化配置值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["feedback"]["notifications"]["mode"] = " ALWAYS "
        config._config["feedback"]["notifications"]["timeout_sec"] = 2
        config._config["feedback"]["notifications"]["notify_no_photos"] = False
        config._config["feedback"]["notifications"]["notify_started"] = False
        config._config["feedback"]["notifications"]["notify_ejected"] = False
        config._config["feedback"]["notifications"]["show_mount_point"] = False

        settings = config.notification_settings()
        assert settings.mode == "always"
        assert settings.timeout_sec == 2.0
        assert settings.notify_no_photos is False
        assert settings.notify_started is False
        assert settings.notify_ejected is False
        assert settings.show_mount_point is False

    def test_notification_settings_invalid_falls_back(self, tmp_path):
        """非法通知配置回退默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["feedback"]["notifications"]["mode"] = "loud"
        config._config["feedback"]["notifications"]["timeout_sec"] = -1
        config._config["feedback"]["notifications"]["notify_no_photos"] = "yes"
        config._config["feedback"]["notifications"]["notify_started"] = 1
        config._config["feedback"]["notifications"]["notify_ejected"] = 0
        config._config["feedback"]["notifications"]["show_mount_point"] = 1

        settings = config.notification_settings()
        assert settings.mode == "auto"
        assert settings.timeout_sec == 6.0
        assert settings.notify_no_photos is True
        assert settings.notify_started is True
        assert settings.notify_ejected is True
        assert settings.show_mount_point is True

    def test_notification_timeout_non_numeric_falls_back(self, tmp_path):
        """通知超时不是数字时回退默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["feedback"]["notifications"]["timeout_sec"] = "soon"
        assert config.notification_settings().timeout_sec == 6.0


class TestConfigV2Compatibility:
    """v2 分组、旧路径兼容与迁移分支"""

    def test_get_supports_legacy_paths(self, tmp_path):
        """get 同时支持旧点号路径与新分组"""
        config = Config(config_path=str(tmp_path / "config.yaml"))

        assert config.get("photos.root") == ""
        assert config.get("photos.layout") == "flat"
        assert config.get("ledger.remote_path") == ""
        assert config.get("storage.eject_after_sync") == "auto"
        assert config.get("watch.poll_interval_sec") == 1.0
        assert config.get("upload.verify.mode") == "size"
        assert config.get("sound.mode") == "auto"
        assert config.get("notifications.mode") == "auto"
        assert config.get("database.path").endswith("cache.db")
        assert config.get("database.manifest_path").endswith("manifest.db")
        assert config.get("performance.max_cache_size_gb") == 20
        assert config.get("fast_skip.known") == "auto"
        assert config.get("nonexistent", "x") == "x"

    def test_legacy_config_migrates_all_groups(self, tmp_path):
        """旧配置迁移覆盖 photos/ledger/database/performance/feedback"""
        path = tmp_path / "config.yaml"
        path.write_text(
            "nas:\n  host: old.host\n"
            "photos:\n  root: /old/photos\n  layout: monthly\n"
            "ledger:\n  remote_path: /old/ledger\n  local_dir: /state/ledger\n"
            "  outbox_dir: /state/outbox\n  host_id: old-host\n"
            "  verify_segments: false\n  segment_max_events: 10\n"
            "storage:\n  eject_after_sync: never\n"
            "watch:\n  poll_interval_sec: 2\n"
            "database:\n  path: /state/cache.db\n  manifest_path: /state/m.db\n"
            "performance:\n  use_local_cache: false\n  cache_dir: /cache\n"
            "  max_cache_size_gb: 3\n  cache_min_free_gb: 1\n"
            "  cache_retention_days: 2\n  cleanup_on_success: false\n"
            "upload:\n  verify:\n    mode: hash\n"
            "sound:\n  mode: 'off'\n"
            "notifications:\n  mode: 'off'\n",
            encoding="utf-8",
        )

        config = Config(str(path))

        assert config.destination_backend == "sftp"
        assert config.nas["host"] == "old.host"
        assert config.photo_root == "/old/photos"
        assert config.photo_layout == "monthly"
        assert config.ledger_root == "/old/ledger"
        assert config.ledger_local_dir == Path("/state/ledger")
        assert config.ledger_outbox_dir == Path("/state/outbox")
        assert config.ledger["host_id"] == "old-host"
        assert config.ledger["verify_segments"] is False
        assert config.ledger["segment_max_events"] == 10
        assert config.eject_after_sync == "never"
        assert config.watch["poll_interval_sec"] == 2
        assert config.database_path == Path("/state/cache.db")
        assert config.manifest_path == Path("/state/m.db")
        assert config.transfer_strategy == "direct"
        assert config.cache["dir"] == "/cache"
        assert config.cache["max_size_gb"] == 3
        assert config.cache["min_free_gb"] == 1
        assert config.cache["retention_days"] == 2
        assert config.cache["cleanup_on_success"] is False
        assert config.upload_verify_mode == "hash"
        assert config.sound["mode"] == "off"
        assert config.notifications["mode"] == "off"

    def test_state_path_overrides(self, tmp_path):
        """state 下的显式路径覆盖派生值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["state"].update(
            {
                "journal_dir": str(tmp_path / "j"),
                "lock_path": str(tmp_path / "l"),
            }
        )
        assert config.journal_dir == tmp_path / "j"
        assert config.lock_path == tmp_path / "l"

    def test_local_root_fallbacks(self, tmp_path):
        """local 后端缺少目录时回退到逻辑路径"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["destination"]["backend"] = "local"
        config._config["destination"]["local"] = {
            "photos_dir": "",
            "ledger_dir": "",
        }
        assert config.photo_root == config.destination["photos_root"]
        assert config.ledger_root == config.destination["ledger_root"]

        config._config["destination"]["photos_root"] = ""
        config._config["destination"]["ledger_root"] = ""
        assert config.photo_root == ""
        assert config.ledger_root == ""

    def test_transfer_settings_and_invalid_fallbacks(self, tmp_path):
        """传输策略与原子改名配置的合法值与回退"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        assert config.transfer_strategy == "auto"
        assert config.require_atomic_rename is True

        config._config["transfer"]["strategy"] = "direct"
        config._config["transfer"]["require_atomic_rename"] = False
        assert config.transfer_strategy == "direct"
        assert config.require_atomic_rename is False

        config._config["transfer"]["strategy"] = "sometimes"
        config._config["transfer"]["require_atomic_rename"] = "maybe"
        assert config.transfer_strategy == "auto"
        assert config.require_atomic_rename is True

    def test_get_non_mapping_branch(self, tmp_path):
        """路径中间不是字典时返回默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["timezone"] = "Asia/Shanghai"
        assert config.get("timezone.nested", "fallback") == "fallback"

    def test_get_unknown_legacy_subpaths(self, tmp_path):
        """旧路径未知子键回退默认值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        assert config.get("photos.unknown", "x") == "x"
        assert config.get("ledger.unknown", "x") == "x"
        assert config.get("database.unknown", "x") == "x"

    def test_migration_with_empty_groups(self, tmp_path):
        """旧配置只有空分组时走迁移的缺失字段分支"""
        path = tmp_path / "config.yaml"
        path.write_text(
            "photos: {}\nledger: {}\ndatabase: {}\nperformance: {}\n",
            encoding="utf-8",
        )
        config = Config(str(path))
        assert config.photo_root == ""
        assert config.ledger_root == ""
        assert config.database_path.name == "cache.db"
        assert config.performance["max_cache_size_gb"] == 20

    def test_source_card_id_modes(self, tmp_path):
        """source.card_id 合法值、YAML 布尔值与非法回退"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        assert config.source_card_id == "auto"
        config._config["source"]["card_id"] = "off"
        assert config.source_card_id == "off"
        config._config["source"]["card_id"] = "sometimes"
        assert config.source_card_id == "auto"

    def test_source_card_id_yaml_bool(self, tmp_path):
        """未加引号的 off 会被 YAML 解析成 False，仍应按 off 处理

        真实用户按文档写 ``card_id: off`` 时 PyYAML 给出布尔 False；
        早期实现把它转成 "false" 后静默回落到 auto，属于真实缺陷。
        """
        path = tmp_path / "config.yaml"
        path.write_text(
            "config_version: 2\nsource:\n  card_id: off\n", encoding="utf-8"
        )
        config = Config(str(path))
        assert config.source_card_id == "off"

        path.write_text("config_version: 2\nsource:\n  card_id: on\n", encoding="utf-8")
        config = Config(str(path))
        assert config.source_card_id == "auto"

    def test_default_config_excludes_deprecated_fields(self, tmp_path):
        """新生成默认配置不再包含废弃字段与 SMB/FTP 占位"""
        defaults = default_config()
        assert "policy" not in defaults["source"]
        assert "hash_mode" not in defaults["audit"]
        assert "smb" not in defaults["destination"]
        assert "ftp" not in defaults["destination"]

        path = tmp_path / "config.yaml"
        Config(str(path))
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert "policy" not in loaded["source"]
        assert "hash_mode" not in loaded["audit"]
        assert "smb" not in loaded["destination"]
        assert "ftp" not in loaded["destination"]

    def test_deprecated_fields_warn_and_are_ignored(self, tmp_path, caplog):
        """旧配置中的废弃字段记录告警并在内存中移除"""
        path = tmp_path / "config.yaml"
        path.write_text(
            "config_version: 2\n"
            "source:\n  policy: strict\n"
            "audit:\n  hash_mode: full\n"
            "destination:\n  smb:\n    server: nas\n  ftp:\n    host: nas\n",
            encoding="utf-8",
        )

        with caplog.at_level(logging.WARNING):
            config = Config(str(path))

        for key in (
            "source.policy",
            "audit.hash_mode",
            "destination.smb",
            "destination.ftp",
        ):
            assert f"Configuration key {key} is deprecated and ignored" in caplog.text
        assert "policy" not in config.source
        assert "hash_mode" not in config.audit
        assert "smb" not in config.destination
        assert "ftp" not in config.destination

    def test_deprecated_key_detection_ignores_non_mapping_groups(self, tmp_path):
        """废弃键检测遇到非字典分组时不报错"""
        path = tmp_path / "config.yaml"
        path.write_text(
            "config_version: 2\nsource: text\naudit: []\ndestination: false\n",
            encoding="utf-8",
        )
        config = Config(str(path))
        assert config.source == {}
        assert config.destination_backend == "sftp"

    def test_source_discovery_values_and_invalid_scan_roots(self, tmp_path):
        """source.discovery 校验与 scan_roots 类型保护"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        assert config.source_discovery == "auto"
        config._config["source"]["discovery"] = "fs"
        assert config.source_discovery == "fs"
        config._config["source"]["discovery"] = "invalid"
        assert config.source_discovery == "auto"

        config._config["source"]["scan_roots"] = "not-a-list"
        assert config.source_scan_roots == []
        config._config["source"]["scan_roots"] = ["/cards", " ", 3]
        assert config.source_scan_roots == ["/cards", "3"]


def test_include_videos_can_be_disabled(tmp_path):
    """media.include_videos=false 可关闭视频扫描与识别"""
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump({"config_version": 2, "media": {"include_videos": False}}),
        encoding="utf-8",
    )
    config = Config(config_path=str(config_path))
    assert config.include_videos is False


def test_include_videos_invalid_value_falls_back_true(tmp_path):
    """非布尔值回退默认 true"""
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump({"config_version": 2, "media": {"include_videos": "nope"}}),
        encoding="utf-8",
    )
    config = Config(config_path=str(config_path))
    assert config.include_videos is True


class TestNumericConfigRobustness:
    """数值配置对 NaN/Infinity/溢出/超大值的防御"""

    def test_watch_settings_loop_fields(self, tmp_path):
        """loop_interval_sec 与 removed_settle_sec 纳入 watch_settings 校验"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        settings = config.watch_settings()
        assert settings.loop_interval_sec == 10.0
        assert settings.removed_settle_sec == 5.0

        config._config["source"]["watch"]["loop_interval_sec"] = 1.5
        config._config["source"]["watch"]["removed_settle_sec"] = 0
        settings = config.watch_settings()
        assert settings.loop_interval_sec == 1.5
        assert settings.removed_settle_sec == 0.0

    @pytest.mark.parametrize(
        ("key", "value"),
        [
            ("poll_interval_sec", float("nan")),
            ("poll_interval_sec", float("inf")),
            ("poll_interval_sec", "nan"),
            ("poll_interval_sec", 10**400),
            ("poll_interval_sec", 1e12),
            ("poll_interval_sec", True),
            ("settle_sec", float("nan")),
            ("settle_sec", float("inf")),
            ("settle_sec", 10**400),
            ("timeout_sec", float("nan")),
            ("timeout_sec", float("inf")),
            ("timeout_sec", "inf"),
            ("timeout_sec", 1e12),
            ("loop_interval_sec", float("nan")),
            ("loop_interval_sec", float("inf")),
            ("loop_interval_sec", 10**400),
            ("removed_settle_sec", float("nan")),
            ("removed_settle_sec", -1),
            ("removed_settle_sec", 1e12),
        ],
    )
    def test_watch_settings_rejects_non_finite_and_huge_values(
        self, tmp_path, key, value
    ):
        """watch 配置拒绝 NaN/Infinity/溢出/负数/超大值"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["source"]["watch"][key] = value
        with pytest.raises(ValueError):
            config.watch_settings()

    @pytest.mark.parametrize(
        "bad",
        [float("nan"), float("inf"), 10**400, 1e12, "soon", None, True],
    )
    def test_float_settings_fall_back_on_invalid(self, tmp_path, bad, caplog):
        """正浮点/非负秒数/音量遇到非有限或超大值回退默认并告警"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["transfer"]["rename"]["timeout_sec"] = bad
        config._config["transfer"]["rename"]["retry_backoff_sec"] = bad
        config._config["transfer"]["timeout"]["min_speed_mib_s"] = bad
        config._config["transfer"]["temp"]["max_age_hours"] = bad
        config._config["feedback"]["notifications"]["timeout_sec"] = bad
        config._config["feedback"]["sound"]["volume"] = bad
        with caplog.at_level(logging.WARNING):
            assert config.rename_timeout_sec == 60.0
            assert config.rename_retry_backoff_sec == 1.0
            assert config.upload_min_speed_mib_s == 2.0
            assert config.upload_temp_max_age_hours == 72.0
            assert config.notification_settings().timeout_sec == 6.0
            assert config.sound_settings().volume == 0.8
        assert "falling back" in caplog.text

    @pytest.mark.parametrize("bad", [10**100, 10**400, float("inf"), True])
    def test_int_settings_fall_back_on_huge_values(self, tmp_path, bad, caplog):
        """整数配置遇到超大/溢出值回退默认并告警"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["transfer"]["timeout"]["base_sec"] = bad
        config._config["transfer"]["timeout"]["max_sec"] = bad
        config._config["transfer"]["rename"]["retries"] = bad
        config._config["transfer"]["verify"]["sample_percent"] = bad
        config._config["fast_skip"]["verify_sample"] = bad
        config._config["fast_skip"]["full_hash_interval_days"] = bad
        with caplog.at_level(logging.WARNING):
            assert config.upload_timeout_base_sec == 300
            assert config.upload_timeout_max_sec == 21600
            assert config.rename_retries == 1
            assert config.upload_verify_sample_percent == 10
            assert config.verify_sample == 50
            assert config.full_hash_interval_days == 0
        assert "falling back" in caplog.text


class TestConfigEdgeCases:
    """配置边缘情况测试"""

    def test_config_with_invalid_yaml(self, tmp_path):
        """测试无效的YAML文件"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("invalid: yaml: content: [")

        with pytest.raises(ConfigLoadError, match="YAML"):
            Config(config_path=str(config_path))

    def test_config_with_empty_file(self, tmp_path):
        """测试空的配置文件"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("")

        config = Config(config_path=str(config_path))
        # 应该加载默认配置
        assert config.nas is not None

    def test_config_get_with_nested_missing_key(self, tmp_path):
        """测试获取不存在的嵌套键"""
        config_path = tmp_path / "config.yaml"
        config = Config(config_path=str(config_path))

        result = config.get("nonexistent.deeply.nested.key", "default")
        assert result == "default"

    def test_config_with_partial_config(self, tmp_path):
        """测试部分配置"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("nas:\n  host: test.host\n")

        config = Config(config_path=str(config_path))
        assert config.nas["host"] == "test.host"
        # 其他配置应该使用默认值或空字典
        assert isinstance(config.storage, dict)

    def test_config_property_types(self, tmp_path):
        """测试配置属性的类型安全"""
        config_path = tmp_path / "config.yaml"
        # 写入非预期类型的值
        config_path.write_text(
            "nas: 'not_a_dict'\nstorage: 123\ndatabase: true\n"
            "logging: []\nsound: null\nnotifications: null\n"
            "timezone: 42\nperformance: 'string'\nupload: 'string'\n"
            "fast_skip: 'string'\n"
        )

        config = Config(config_path=str(config_path))
        # 非法旧分组被忽略，v2 默认值继续生效；非法新分组回退为空字典
        assert config.nas["host"] == ""
        assert config.storage["eject_after_sync"] == "auto"
        assert config.logging == {}
        assert config.sound["mode"] == "auto"
        assert config.notifications["mode"] == "auto"
        assert config.timezone == "Asia/Shanghai"
        assert config.performance["max_cache_size_gb"] == 20
        assert config.upload_verify_mode == "size"
        assert config.fast_skip == {}
        assert config.fast_skip_known == "auto"
