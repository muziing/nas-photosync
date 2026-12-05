"""
配置模块测试
"""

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

        # 验证必需的配置项存在
        assert "host" in config.nas
        assert "mount_point" in config.sd_card
        assert "path" in config.database
        assert "level" in config.logging
