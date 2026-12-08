"""
配置管理模块

负责加载和管理配置文件。新的配置会与默认配置深度合并，
因此旧配置文件缺少的新字段会自动补齐。
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

# 同步后卸载 SD 卡的合法策略
EJECT_POLICIES = frozenset({"auto", "always", "never"})


@dataclass(frozen=True)
class WatchSettings:
    """``watch`` 模式的已校验配置"""

    poll_interval_sec: float
    settle_sec: float
    timeout_sec: float
    mount_roots: tuple[str, ...]
    include_fixed_drives: bool


def _parse_watch_number(
    value: Any,
    name: str,
    *,
    minimum: float,
    exclusive: bool,
) -> float:
    """
    解析并校验 watch 数值配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        minimum: 允许的最小值
        exclusive: 为 ``True`` 时要求严格大于 ``minimum``

    Returns:
        校验通过的浮点数

    Raises:
        ValueError: 不是数字或超出允许范围
    """
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是数字，当前值: {value!r}") from exc

    valid = number > minimum if exclusive else number >= minimum
    if not valid:
        comparator = ">" if exclusive else ">="
        raise ValueError(f"{name} 必须 {comparator} {minimum}，当前值: {number}")
    return number


def _parse_non_negative_int(
    value: Any,
    name: str,
    *,
    default: int,
) -> int:
    """
    解析非负整数配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        default: 非法值回退值

    Returns:
        非负整数；非法值回退到 ``default`` 并记录警告
    """
    try:
        number = int(value)
    except (TypeError, ValueError):
        logger.warning("%s 不是整数: %r，回退为 %s", name, value, default)
        return default
    if number < 0:
        logger.warning("%s 不能为负数: %s，回退为 %s", name, number, default)
        return default
    return number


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
                "eject_after_sync": "auto",
            },
            "database": {
                "path": "~/.local/share/snapsync/cache.db",
                "manifest_path": "",
            },
            "logging": {
                "level": "INFO",
                "file": "~/.local/share/snapsync/logs/snapsync.log",
                "max_size_mb": 10,
                "backup_count": 5,
            },
            "watch": {
                "poll_interval_sec": 1.0,
                "settle_sec": 2.0,
                "timeout_sec": 0,
                "mount_roots": [],
                "include_fixed_drives": False,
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
                "fast_skip_known": "auto",
                "verify_sample": 50,
                "full_hash_interval_days": 0,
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
    def eject_after_sync(self) -> str:
        """
        获取同步后卸载策略

        Returns:
            ``auto`` / ``always`` / ``never`` 之一；配置缺省或取值非法时
            回退到 ``auto``
        """
        raw = self.sd_card.get("eject_after_sync", "auto")
        value = str(raw).strip().lower()
        if value not in EJECT_POLICIES:
            logger.warning(
                "sd_card.eject_after_sync 取值非法: %r，已回退为 auto",
                raw,
            )
            return "auto"
        return value

    @property
    def database(self) -> dict[str, Any]:
        """获取本地缓存配置"""
        value = self._config.get("database", {})
        return value if isinstance(value, dict) else {}

    @property
    def manifest_path(self) -> Path:
        """本地卡片清单路径

        未显式配置时，使用 ``database.path`` 同目录下的 ``manifest.db``，
        这样测试或自定义缓存目录不会写到默认用户目录。
        """
        raw = str(self.database.get("manifest_path", "") or "").strip()
        if raw:
            return Path(raw).expanduser()
        cache_path = Path(
            str(self.database.get("path", "~/.local/share/snapsync/cache.db"))
        ).expanduser()
        return cache_path.with_name("manifest.db")

    @property
    def logging(self) -> dict[str, Any]:
        """获取日志配置"""
        value = self._config.get("logging", {})
        return value if isinstance(value, dict) else {}

    @property
    def watch(self) -> dict[str, Any]:
        """获取 watch 模式配置"""
        value = self._config.get("watch", {})
        return value if isinstance(value, dict) else {}

    def watch_settings(self) -> WatchSettings:
        """
        读取并校验 watch 模式配置

        Returns:
            已校验的 :class:`WatchSettings`

        Raises:
            ValueError: 数值越界、类型错误或 ``mount_roots`` 不是字符串列表
        """
        watch = self.watch

        poll_interval = _parse_watch_number(
            watch.get("poll_interval_sec", 1.0),
            "watch.poll_interval_sec",
            minimum=0.0,
            exclusive=True,
        )
        settle = _parse_watch_number(
            watch.get("settle_sec", 2.0),
            "watch.settle_sec",
            minimum=0.0,
            exclusive=False,
        )
        timeout = _parse_watch_number(
            watch.get("timeout_sec", 0),
            "watch.timeout_sec",
            minimum=0.0,
            exclusive=False,
        )

        raw_roots = watch.get("mount_roots", [])
        if raw_roots is None:
            raw_roots = []
        if not isinstance(raw_roots, list):
            raise ValueError("watch.mount_roots 必须是列表")
        roots: list[str] = []
        for item in raw_roots:
            if not isinstance(item, str):
                raise ValueError(
                    f"watch.mount_roots 中的路径必须是字符串，当前值: {item!r}"
                )
            text = item.strip()
            if text:
                roots.append(text)

        raw_fixed = watch.get("include_fixed_drives", False)
        if not isinstance(raw_fixed, bool):
            raise ValueError(
                f"watch.include_fixed_drives 必须是布尔值，当前值: {raw_fixed!r}"
            )

        return WatchSettings(
            poll_interval_sec=poll_interval,
            settle_sec=settle,
            timeout_sec=timeout,
            mount_roots=tuple(roots),
            include_fixed_drives=raw_fixed,
        )

    def override_eject_after_sync(self, policy: str) -> None:
        """
        临时覆盖本次运行的卸载策略

        供 ``watch --no-eject`` 等命令行参数使用，只修改内存中的配置，
        不写回配置文件。

        Args:
            policy: ``auto`` / ``always`` / ``never``

        Raises:
            ValueError: 取值非法
        """
        value = str(policy).strip().lower()
        if value not in EJECT_POLICIES:
            raise ValueError(f"非法卸载策略: {policy!r}")
        self._config.setdefault("sd_card", {})["eject_after_sync"] = value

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
    def fast_skip_known(self) -> str:
        """已知照片快速跳过策略

        Returns:
            ``auto`` 或 ``off``；非法值回退 ``auto``
        """
        raw = self.performance.get("fast_skip_known", "auto")
        value = str(raw).strip().lower()
        if value not in {"auto", "off"}:
            logger.warning(
                "performance.fast_skip_known 取值非法: %r，已回退为 auto",
                raw,
            )
            return "auto"
        return value

    @property
    def verify_sample(self) -> int:
        """每次滚动校验的照片数量"""
        return _parse_non_negative_int(
            self.performance.get("verify_sample", 50),
            "performance.verify_sample",
            default=50,
        )

    @property
    def full_hash_interval_days(self) -> int:
        """全量哈希提醒间隔天数，0 表示关闭"""
        return _parse_non_negative_int(
            self.performance.get("full_hash_interval_days", 0),
            "performance.full_hash_interval_days",
            default=0,
        )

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
