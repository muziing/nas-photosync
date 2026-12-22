"""
配置边缘情况测试
"""

from __future__ import annotations

import pytest

from nas_photosync.app.config import Config, ConfigLoadError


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
