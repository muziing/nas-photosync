"""默认配置构造测试"""

from __future__ import annotations

from nas_photosync.app.config_defaults import default_config


def test_defaults_cover_expected_groups_and_legacy_defaults() -> None:
    """默认配置包含 v2 主要分组和稳定的默认值"""
    config = default_config()

    assert config["config_version"] == 2
    assert {"source", "destination", "transfer", "state", "cache"} <= set(config)
    assert config["destination"]["backend"] == "sftp"
    assert config["destination"]["sftp"]["port"] == 22
    assert config["destination"]["sftp"]["strict_host_key_checking"] is True
    assert config["transfer"]["verify"]["mode"] == "size"
    assert config["transfer"]["require_atomic_rename"] is True
    assert config["photos"]["layout"] == "flat"
    assert config["timezone"] == "Asia/Shanghai"


def test_defaults_return_independent_nested_mappings() -> None:
    """每次调用返回独立副本，修改一个配置不会污染后续默认值"""
    first = default_config()
    first["destination"]["local"]["photos_dir"] = "/tmp/photos"
    first["hooks"]["commands"].append({"command": ["hook"]})

    second = default_config()
    assert second["destination"]["local"]["photos_dir"] == ""
    assert second["hooks"]["commands"] == []
