"""
配置管理模块

负责加载和管理配置文件。新的配置会与默认配置深度合并，
因此旧配置文件缺少的新字段会自动补齐。
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """递归合并配置，override 优先"""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


class Config:
    """配置类"""

    def __init__(self, config_path: str | None = None) -> None:
        """
        初始化配置

        Args:
            config_path: 配置文件路径，默认使用
                ``~/.config/snapsync/config.yaml``
        """
        if config_path is None:
            resolved_path: Path = Path.home() / ".config" / "snapsync" / "config.yaml"
        else:
            resolved_path = Path(config_path).expanduser()

        self.config_path: Path = resolved_path
        self._config: dict[str, Any] = {}
        self._load_config()

    def _load_config(self) -> None:
        """加载配置文件，并与默认配置深度合并"""
        defaults = self._get_default_config()
        if not self.config_path.exists():
            self._config = defaults
            self._save_config()
            return

        with open(self.config_path, encoding="utf-8") as handle:
            loaded = yaml.safe_load(handle)
        if not isinstance(loaded, dict):
            loaded = {}
        self._config = _deep_merge(defaults, loaded)

    def _save_config(self) -> None:
        """保存配置文件"""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.config_path, "w", encoding="utf-8") as handle:
            yaml.dump(
                self._config,
                handle,
                allow_unicode=True,
                default_flow_style=False,
                sort_keys=False,
            )

    def save(self) -> None:
        """把当前配置写回文件"""
        self._save_config()

    def _get_default_config(self) -> dict[str, Any]:
        """获取默认配置"""
        return {
            "nas": {
                "host": "YOUR_NAS_HOST",
                "port": 22,
                "username": "YOUR_NAS_USER",
                "key_path": "~/.ssh/id_ed25519",
                "remote_path": "/volume1/Photos",
                "known_hosts": "~/.ssh/known_hosts",
                "strict_host_key_checking": True,
                "batch_mode": True,
            },
            "ledger": {
                "remote_path": "/volume1/.snapsync/ledger",
                "local_dir": "~/.local/share/snapsync/ledger",
                "outbox_dir": "~/.local/share/snapsync/outbox",
                "host_id": "",
                "verify_segments": True,
                "segment_max_events": 500,
            },
            "sd_card": {
                "mount_point": "/media/SD_CARD",
                "photo_pattern": "DSC_*.JPG",
                "min_size_gb": 30,
                "max_size_gb": 256,
            },
            "database": {
                "path": "~/.local/share/snapsync/cache.db",
            },
            "logging": {
                "level": "INFO",
                "file": "~/.local/share/snapsync/logs/snapsync.log",
                "max_size_mb": 10,
                "backup_count": 5,
            },
            "audio": {
                "use_pc_speaker": True,
                "success_pattern": "rising",
                "failure_pattern": "falling",
            },
            "timezone": "Asia/Shanghai",
            "performance": {
                "use_local_cache": True,
                "cache_dir": "~/.cache/snapsync",
                "max_cache_size_gb": 20,
                "parallel_uploads": 4,
                "cleanup_on_success": True,
            },
            "audit": {
                "nice": 19,
                "ionice_class": 3,
            },
        }

    @property
    def nas(self) -> dict[str, Any]:
        """获取 NAS 配置"""
        value = self._config.get("nas", {})
        return value if isinstance(value, dict) else {}

    @property
    def ledger(self) -> dict[str, Any]:
        """获取账本配置"""
        value = self._config.get("ledger", {})
        return value if isinstance(value, dict) else {}

    @property
    def sd_card(self) -> dict[str, Any]:
        """获取 SD 卡配置"""
        value = self._config.get("sd_card", {})
        return value if isinstance(value, dict) else {}

    @property
    def database(self) -> dict[str, Any]:
        """获取本地缓存配置"""
        value = self._config.get("database", {})
        return value if isinstance(value, dict) else {}

    @property
    def logging(self) -> dict[str, Any]:
        """获取日志配置"""
        value = self._config.get("logging", {})
        return value if isinstance(value, dict) else {}

    @property
    def audio(self) -> dict[str, Any]:
        """获取音频配置"""
        value = self._config.get("audio", {})
        return value if isinstance(value, dict) else {}

    @property
    def timezone(self) -> str:
        """获取默认时区"""
        value = self._config.get("timezone", "Asia/Shanghai")
        return value if isinstance(value, str) else "Asia/Shanghai"

    @property
    def performance(self) -> dict[str, Any]:
        """获取性能配置"""
        value = self._config.get("performance", {})
        return value if isinstance(value, dict) else {}

    @property
    def audit(self) -> dict[str, Any]:
        """获取审计配置"""
        value = self._config.get("audit", {})
        return value if isinstance(value, dict) else {}

    def get(self, key: str, default: Any = None) -> Any:
        """获取配置项，支持 ``nas.host`` 这种点号路径"""
        keys = key.split(".")
        value: Any = self._config
        for part in keys:
            if isinstance(value, dict):
                value = value.get(part)
                if value is None:
                    return default
            else:
                return default
        return value
