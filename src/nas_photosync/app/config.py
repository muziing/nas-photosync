"""
配置管理模块

负责加载和管理配置文件。新的配置会与默认配置深度合并，
缺少的字段会使用默认值。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

from nas_photosync.app.config_defaults import default_config
from nas_photosync.app.config_models import (
    NotificationSettings,
    SoundSettings,
    WatchSettings,
)
from nas_photosync.app.config_parsers import (
    _deep_merge,
    _parse_bool,
    _parse_choice,
    _parse_non_negative_int,
    _parse_non_negative_seconds,
    _parse_percent,
    _parse_positive_float,
    _parse_positive_int,
    _parse_volume,
    _parse_watch_number,
    parse_language,
)

logger = logging.getLogger(__name__)

# 同步后卸载 SD 卡的合法策略
EJECT_POLICIES = frozenset({"auto", "always", "never"})

# 声音后端选择
SOUND_MODES = frozenset({"auto", "desktop", "buzzer", "off"})

# 声音提示音模式
SOUND_PATTERNS = frozenset({"rising", "falling", "double", "none"})

# 桌面通知发送策略
NOTIFICATION_MODES = frozenset({"auto", "always", "off"})

# 上传后校验模式
UPLOAD_VERIFY_MODES = frozenset({"off", "size", "hash", "sample"})

# 远端 fsync 策略
REMOTE_FSYNC_MODES = frozenset({"auto", "off"})

# 单文件上传超时策略
UPLOAD_TIMEOUT_MODES = frozenset({"auto", "fixed"})

# 照片目录布局
PHOTO_LAYOUTS = frozenset({"flat", "monthly"})

# 照片根目录默认值；只在配置缺失或为空时使用
DEFAULT_PHOTO_ROOT = "/volume1/Photos"


class Config:
    """配置类"""

    def __init__(self, config_path: str | None = None) -> None:
        """
        初始化配置

        Args:
            config_path: 配置文件路径，默认使用
                ``~/.config/nas-photosync/config.yaml``
        """
        if config_path is None:
            resolved_path: Path = (
                Path.home() / ".config" / "nas-photosync" / "config.yaml"
            )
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
        return default_config()

    @property
    def nas(self) -> dict[str, Any]:
        """获取 NAS 配置"""
        value = self._config.get("nas", {})
        return value if isinstance(value, dict) else {}

    @property
    def photos(self) -> dict[str, Any]:
        """获取照片目标目录配置"""
        value = self._config.get("photos", {})
        return value if isinstance(value, dict) else {}

    @property
    def photo_root(self) -> str:
        """
        获取 NAS 照片根目录

        Returns:
            非空的 POSIX 路径；配置缺失或为空时回退默认值并记录警告
        """
        raw = str(self.photos.get("root", "") or "").strip()
        if not raw:
            logger.warning(
                "photos.root is empty; falling back to %s", DEFAULT_PHOTO_ROOT
            )
            return DEFAULT_PHOTO_ROOT
        return raw

    @property
    def photo_layout(self) -> str:
        """
        获取照片目录布局

        Returns:
            ``flat`` 或 ``monthly``；非法值回退 ``flat``
        """
        return _parse_choice(
            self.photos.get("layout", "flat"),
            "photos.layout",
            PHOTO_LAYOUTS,
            "flat",
        )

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
                "Invalid storage.eject_after_sync value: %r; falling back to auto",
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
        return local_dir.parent / "nas-photosync.lock"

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
            str(self.database.get("path", "~/.local/share/nas-photosync/cache.db"))
        ).expanduser()
        return cache_path.with_name("manifest.db")

    @property
    def journal_dir(self) -> Path:
        """上传批次 journal 目录

        与锁文件一样放在账本本地目录的上级，便于测试或自定义数据目录时
        自动隔离，不需要单独配置。
        """
        local_dir = Path(self.ledger["local_dir"]).expanduser()
        return local_dir.parent / "journal"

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
            raise ValueError(f"Invalid eject policy: {policy!r}")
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
    def language(self) -> str:
        """获取界面语言设置

        Returns:
            ``auto`` 或受支持的语言标签；非法值回退 ``auto``
        """
        return parse_language(self._config.get("language", "auto"))

    @property
    def performance(self) -> dict[str, Any]:
        """获取性能配置"""
        value = self._config.get("performance", {})
        return value if isinstance(value, dict) else {}

    @property
    def upload(self) -> dict[str, Any]:
        """获取上传安全配置"""
        value = self._config.get("upload", {})
        return value if isinstance(value, dict) else {}

    @property
    def upload_verify(self) -> dict[str, Any]:
        """获取上传后校验配置"""
        value = self.upload.get("verify", {})
        return value if isinstance(value, dict) else {}

    @property
    def upload_verify_mode(self) -> str:
        """上传后校验模式

        Returns:
            ``off`` / ``size`` / ``hash`` / ``sample``；非法值回退 ``size``
        """
        return _parse_choice(
            self.upload_verify.get("mode", "size"),
            "upload.verify.mode",
            UPLOAD_VERIFY_MODES,
            "size",
        )

    @property
    def upload_verify_sample_percent(self) -> int:
        """``sample`` 模式下执行哈希校验的百分比"""
        return _parse_percent(
            self.upload_verify.get("sample_percent", 10),
            "upload.verify.sample_percent",
            default=10,
        )

    @property
    def upload_timeout(self) -> dict[str, Any]:
        """获取上传超时配置"""
        value = self.upload.get("timeout", {})
        return value if isinstance(value, dict) else {}

    @property
    def upload_timeout_mode(self) -> str:
        """单文件上传超时模式

        Returns:
            ``auto`` 或 ``fixed``；非法值回退 ``auto``
        """
        return _parse_choice(
            self.upload_timeout.get("mode", "auto"),
            "upload.timeout.mode",
            UPLOAD_TIMEOUT_MODES,
            "auto",
        )

    @property
    def upload_timeout_base_sec(self) -> int:
        """``auto`` 的基础预算或 ``fixed`` 的固定超时（秒）"""
        return _parse_positive_int(
            self.upload_timeout.get("base_sec", 300),
            "upload.timeout.base_sec",
            default=300,
        )

    @property
    def upload_min_speed_mib_s(self) -> float:
        """``auto`` 模式估算吞吐下限（MiB/s）"""
        return _parse_positive_float(
            self.upload_timeout.get("min_speed_mib_s", 2.0),
            "upload.timeout.min_speed_mib_s",
            default=2.0,
        )

    @property
    def upload_timeout_max_sec(self) -> int:
        """``auto`` 模式的单文件超时上限（秒）

        Returns:
            不小于 ``base_sec`` 的上限；配置更小时自动抬高
        """
        maximum = _parse_positive_int(
            self.upload_timeout.get("max_sec", 21600),
            "upload.timeout.max_sec",
            default=21600,
        )
        return max(self.upload_timeout_base_sec, maximum)

    @property
    def upload_temp(self) -> dict[str, Any]:
        """获取远端临时文件清理配置"""
        value = self.upload.get("temp", {})
        return value if isinstance(value, dict) else {}

    @property
    def upload_temp_max_age_hours(self) -> float:
        """远端 ``.temp`` 过期清理阈值（小时）；0 表示关闭"""
        return _parse_non_negative_seconds(
            self.upload_temp.get("max_age_hours", 72),
            "upload.temp.max_age_hours",
            72.0,
        )

    @property
    def upload_remote_fsync(self) -> str:
        """远端 fsync 策略

        Returns:
            ``auto`` 或 ``off``；非法值回退 ``auto``
        """
        return _parse_choice(
            self.upload.get("remote_fsync", "auto"),
            "upload.remote_fsync",
            REMOTE_FSYNC_MODES,
            "auto",
        )

    @property
    def fast_skip(self) -> dict[str, Any]:
        """获取快速跳过配置"""
        value = self._config.get("fast_skip", {})
        return value if isinstance(value, dict) else {}

    @property
    def fast_skip_known(self) -> str:
        """已知照片快速跳过策略

        Returns:
            ``auto`` 或 ``off``；非法值回退 ``auto``
        """
        raw = self.fast_skip.get("known", "auto")
        value = str(raw).strip().lower()
        if value not in {"auto", "off"}:
            logger.warning(
                "Invalid fast_skip.known value: %r; falling back to auto",
                raw,
            )
            return "auto"
        return value

    @property
    def verify_sample(self) -> int:
        """每次滚动校验的照片数量"""
        return _parse_non_negative_int(
            self.fast_skip.get("verify_sample", 50),
            "fast_skip.verify_sample",
            default=50,
        )

    @property
    def full_hash_interval_days(self) -> int:
        """全量哈希提醒间隔天数，0 表示关闭"""
        return _parse_non_negative_int(
            self.fast_skip.get("full_hash_interval_days", 0),
            "fast_skip.full_hash_interval_days",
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
