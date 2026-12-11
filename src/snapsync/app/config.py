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

# 声音后端选择
SOUND_MODES = frozenset({"auto", "desktop", "buzzer", "off"})

# 声音提示音模式
SOUND_PATTERNS = frozenset({"rising", "falling", "double", "none"})

# 桌面通知发送策略
NOTIFICATION_MODES = frozenset({"auto", "always", "off"})


@dataclass(frozen=True)
class WatchSettings:
    """``watch`` 模式的已校验配置"""

    poll_interval_sec: float
    settle_sec: float
    timeout_sec: float


@dataclass(frozen=True)
class SoundSettings:
    """声音提示的已校验配置"""

    mode: str
    volume: float
    success_pattern: str
    failure_pattern: str


@dataclass(frozen=True)
class NotificationSettings:
    """桌面通知的已校验配置"""

    mode: str
    timeout_sec: float
    notify_no_photos: bool
    notify_started: bool
    notify_ejected: bool
    show_mount_point: bool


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
    except TypeError, ValueError:
        logger.warning("%s 不是整数: %r，回退为 %s", name, value, default)
        return default
    if number < 0:
        logger.warning("%s 不能为负数: %s，回退为 %s", name, number, default)
        return default
    return number


def _parse_choice(
    value: Any,
    name: str,
    choices: frozenset[str],
    default: str,
) -> str:
    """
    解析枚举字符串配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        choices: 合法取值集合
        default: 非法值回退值

    Returns:
        规范化后的枚举值；非法值回退到 ``default`` 并记录警告
    """
    if isinstance(value, bool):
        # PyYAML 会把未加引号的 off 解析为布尔 False，这里按字面量处理
        normalized = "off" if value is False else "on"
    else:
        normalized = str(value if value is not None else default).strip().lower()
    if normalized not in choices:
        logger.warning("%s 取值非法: %r，已回退为 %s", name, value, default)
        return default
    return normalized


def _parse_bool(value: Any, name: str, default: bool) -> bool:
    """
    解析布尔配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        default: 非布尔值回退值

    Returns:
        布尔值；类型不正确时回退到 ``default`` 并记录警告
    """
    if isinstance(value, bool):
        return value
    logger.warning("%s 必须是布尔值: %r，已回退为 %s", name, value, default)
    return default


def _parse_volume(value: Any, name: str, default: float) -> float:
    """
    解析 0.0–1.0 的音量配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        default: 非法值回退值

    Returns:
        合法音量；越界或非数字时回退到 ``default`` 并记录警告
    """
    try:
        volume = float(value)
    except TypeError, ValueError:
        logger.warning("%s 不是数字: %r，已回退为 %s", name, value, default)
        return default
    if not 0.0 <= volume <= 1.0:
        logger.warning("%s 必须在 0.0–1.0 之间: %s，已回退为 %s", name, volume, default)
        return default
    return volume


def _parse_non_negative_seconds(value: Any, name: str, default: float) -> float:
    """
    解析非负秒数配置

    Args:
        value: 原始配置值
        name: 配置项名称，用于错误信息
        default: 非法值回退值

    Returns:
        非负秒数；非法值回退到 ``default`` 并记录警告
    """
    try:
        seconds = float(value)
    except TypeError, ValueError:
        logger.warning("%s 不是数字: %r，已回退为 %s", name, value, default)
        return default
    if seconds < 0:
        logger.warning("%s 不能为负数: %s，已回退为 %s", name, seconds, default)
        return default
    return seconds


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

        if "audio" in loaded:
            logger.warning(
                "配置项 audio 已移除，请改用 sound / notifications；本次忽略旧配置"
            )
            loaded.pop("audio", None)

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
            "storage": {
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
            },
            "sound": {
                "mode": "auto",
                "volume": 0.8,
                "success_pattern": "rising",
                "failure_pattern": "falling",
            },
            "notifications": {
                "mode": "auto",
                "timeout_sec": 6,
                "notify_no_photos": True,
                "notify_started": True,
                "notify_ejected": True,
                "show_mount_point": True,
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
    def storage(self) -> dict[str, Any]:
        """获取存储/卡片策略配置"""
        value = self._config.get("storage", {})
        return value if isinstance(value, dict) else {}

    @property
    def eject_after_sync(self) -> str:
        """
        获取同步后卸载策略

        读取新的 ``storage.eject_after_sync``。

        Returns:
            ``auto`` / ``always`` / ``never`` 之一；缺省或非法时回退 ``auto``
        """
        raw = self.storage.get("eject_after_sync")
        value = str(raw if raw is not None else "auto").strip().lower()
        if value not in EJECT_POLICIES:
            logger.warning(
                "storage.eject_after_sync 取值非法: %r，已回退为 auto",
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
    def lock_path(self) -> Path:
        """本地操作锁文件路径

        锁文件与账本本地镜像放在同一个数据目录下，便于测试或 e2e 使用临时
        ``ledger.local_dir`` 时自动隔离。
        """
        local_dir = Path(self.ledger["local_dir"]).expanduser()
        return local_dir.parent / "snapsync.lock"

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
            ValueError: 数值越界或类型错误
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

        return WatchSettings(
            poll_interval_sec=poll_interval,
            settle_sec=settle,
            timeout_sec=timeout,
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
        self._config.setdefault("storage", {})["eject_after_sync"] = value

    @property
    def sound(self) -> dict[str, Any]:
        """获取声音提示配置"""
        value = self._config.get("sound", {})
        return value if isinstance(value, dict) else {}

    @property
    def notifications(self) -> dict[str, Any]:
        """获取桌面通知配置"""
        value = self._config.get("notifications", {})
        return value if isinstance(value, dict) else {}

    def sound_settings(self) -> SoundSettings:
        """
        读取并校验声音提示配置

        Returns:
            已校验的 :class:`SoundSettings`；非法值回退默认值
        """
        sound = self.sound
        return SoundSettings(
            mode=_parse_choice(
                sound.get("mode", "auto"),
                "sound.mode",
                SOUND_MODES,
                "auto",
            ),
            volume=_parse_volume(
                sound.get("volume", 0.8),
                "sound.volume",
                0.8,
            ),
            success_pattern=_parse_choice(
                sound.get("success_pattern", "rising"),
                "sound.success_pattern",
                SOUND_PATTERNS,
                "rising",
            ),
            failure_pattern=_parse_choice(
                sound.get("failure_pattern", "falling"),
                "sound.failure_pattern",
                SOUND_PATTERNS,
                "falling",
            ),
        )

    def notification_settings(self) -> NotificationSettings:
        """
        读取并校验桌面通知配置

        Returns:
            已校验的 :class:`NotificationSettings`；非法值回退默认值
        """
        notifications = self.notifications
        return NotificationSettings(
            mode=_parse_choice(
                notifications.get("mode", "auto"),
                "notifications.mode",
                NOTIFICATION_MODES,
                "auto",
            ),
            timeout_sec=_parse_non_negative_seconds(
                notifications.get("timeout_sec", 6),
                "notifications.timeout_sec",
                6.0,
            ),
            notify_no_photos=_parse_bool(
                notifications.get("notify_no_photos", True),
                "notifications.notify_no_photos",
                True,
            ),
            notify_started=_parse_bool(
                notifications.get("notify_started", True),
                "notifications.notify_started",
                True,
            ),
            notify_ejected=_parse_bool(
                notifications.get("notify_ejected", True),
                "notifications.notify_ejected",
                True,
            ),
            show_mount_point=_parse_bool(
                notifications.get("show_mount_point", True),
                "notifications.show_mount_point",
                True,
            ),
        )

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
