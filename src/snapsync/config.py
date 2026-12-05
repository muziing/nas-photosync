"""
配置管理模块

负责加载和管理配置文件
"""

from pathlib import Path
from typing import Any

import yaml


class Config:
    """配置类"""

    def __init__(self, config_path: str | None = None) -> None:
        """
        初始化配置

        Args:
            config_path: 配置文件路径，默认使用 ~/.config/snapsync/config.yaml
        """
        if config_path is None:
            resolved_path: Path = Path.home() / ".config" / "snapsync" / "config.yaml"
        else:
            resolved_path = Path(config_path)

        self.config_path: Path = resolved_path
        self._config: dict[str, Any] = {}
        self._load_config()

    def _load_config(self) -> None:
        """加载配置文件"""
        if not self.config_path.exists():
            # 使用默认配置
            self._config = self._get_default_config()
            self._save_config()
        else:
            with open(self.config_path, encoding="utf-8") as f:
                loaded = yaml.safe_load(f)
                self._config = loaded if isinstance(loaded, dict) else {}

    def _save_config(self) -> None:
        """保存配置文件"""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.config_path, "w", encoding="utf-8") as f:
            yaml.dump(self._config, f, allow_unicode=True, default_flow_style=False)

    def _get_default_config(self) -> dict[str, Any]:
        """获取默认配置"""
        return {
            "nas": {
                "host": "YOUR_NAS_HOST",
                "port": 22,
                "username": "YOUR_NAS_USER",
                "key_path": "~/.ssh/id_rsa",
                "remote_path": "/volume1/Photos/CAMERA_PHOTOS_OLD",
            },
            "sd_card": {
                "mount_point": "/media/SD_CARD",
                "photo_pattern": "DSC_*.JPG",
                "min_size_gb": 30,
                "max_size_gb": 256,
            },
            "database": {
                "path": "~/.local/share/snapsync/photos.db",
                "backup_path": "~/.local/share/snapsync/backup",
                "backup_to_nas": True,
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
        }

    @property
    def nas(self) -> dict[str, Any]:
        """获取NAS配置"""
        val = self._config.get("nas", {})
        return val if isinstance(val, dict) else {}

    @property
    def sd_card(self) -> dict[str, Any]:
        """获取SD卡配置"""
        val = self._config.get("sd_card", {})
        return val if isinstance(val, dict) else {}

    @property
    def database(self) -> dict[str, Any]:
        """获取数据库配置"""
        val = self._config.get("database", {})
        return val if isinstance(val, dict) else {}

    @property
    def logging(self) -> dict[str, Any]:
        """获取日志配置"""
        val = self._config.get("logging", {})
        return val if isinstance(val, dict) else {}

    @property
    def audio(self) -> dict[str, Any]:
        """获取音频配置"""
        val = self._config.get("audio", {})
        return val if isinstance(val, dict) else {}

    @property
    def timezone(self) -> str:
        """获取时区配置"""
        val = self._config.get("timezone", "Asia/Shanghai")
        return val if isinstance(val, str) else "Asia/Shanghai"

    @property
    def performance(self) -> dict[str, Any]:
        """获取性能配置"""
        val = self._config.get("performance", {})
        return val if isinstance(val, dict) else {}

    def get(self, key: str, default: Any = None) -> Any:
        """获取配置项"""
        keys = key.split(".")
        value: Any = self._config
        for k in keys:
            if isinstance(value, dict):
                value = value.get(k)
                if value is None:
                    return default
            else:
                return default
        return value
