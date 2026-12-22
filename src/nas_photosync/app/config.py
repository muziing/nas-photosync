"""
配置管理模块

负责加载和管理配置文件。v2 配置按 ``source`` / ``destination`` /
``transfer`` / ``state`` / ``cache`` / ``feedback`` 等领域分组；旧版配置
会在内存中迁移并记录警告，推荐使用 ``nasphotosync config migrate`` 写回。
"""

from __future__ import annotations

import copy
import logging
import math
import os
import shlex
import stat
from pathlib import Path
from typing import Any

import yaml

from nas_photosync.app.config_defaults import default_config
from nas_photosync.app.config_models import (
    HookCommandSettings,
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
from nas_photosync.core.filenames import InvalidHostIdError
from nas_photosync.core.fsutil import (
    IS_WINDOWS,
    atomic_write_text,
    ensure_private_dir,
    open_regular_file,
)
from nas_photosync.core.i18n import tr
from nas_photosync.core.verify import MAX_VERIFIED_TTL_DAYS

logger = logging.getLogger(__name__)

# 同步后卸载 SD 卡的合法策略
EJECT_POLICIES = frozenset({"auto", "always", "never"})

# 声音后端选择
SOUND_MODES = frozenset({"auto", "desktop", "buzzer", "off"})

# 声音提示音模式
SOUND_PATTERNS = frozenset({"rising", "falling", "double", "none"})

# 桌面通知发送策略
NOTIFICATION_MODES = frozenset({"auto", "always", "off"})

# 外部命令钩子支持的事件（同步结果、watch 控制流失败复用 failure，以及生命周期）
HOOK_EVENTS = frozenset(
    {
        "success",
        "no_photos",
        "partial",
        "failure",
        "dry_run",
        "started",
        "ejected",
    }
)

# 外部命令钩子默认超时秒数
HOOK_COMMAND_DEFAULT_TIMEOUT_SEC = 10.0

# 上传后校验模式
UPLOAD_VERIFY_MODES = frozenset({"off", "size", "hash", "sample"})

# 远端 fsync 策略
REMOTE_FSYNC_MODES = frozenset({"auto", "off"})

# 单文件上传超时策略
UPLOAD_TIMEOUT_MODES = frozenset({"auto", "fixed"})

# 照片目录布局
PHOTO_LAYOUTS = frozenset({"flat", "monthly"})

# 支持的目标后端
DESTINATION_BACKENDS = frozenset({"sftp", "local", "webdav"})

# 已明确不提供原生实现的后端名称；保留专门识别以给出清晰错误
UNSUPPORTED_DESTINATION_BACKENDS = frozenset({"smb", "ftp"})

# WebDAV 认证方式
WEBDAV_AUTH_MODES = frozenset({"auto", "basic", "digest"})

# 本地缓存策略
TRANSFER_STRATEGIES = frozenset({"auto", "stage", "direct"})

# 源设备发现方式
SOURCE_DISCOVERY_MODES = frozenset({"auto", "lsblk", "fs"})

# 卡片标识读取方式
CARD_ID_MODES = frozenset({"auto", "off"})

# 旧版配置中需要迁移的顶层键
LEGACY_CONFIG_KEYS = frozenset(
    {
        "nas",
        "photos",
        "ledger",
        "storage",
        "database",
        "watch",
        "sound",
        "notifications",
        "performance",
        "upload",
        "fast_skip",
        "audit",
    }
)


# v2 也会使用 photos / ledger / fast_skip / audit，这些键不能单独作为旧版判据
LEGACY_ONLY_CONFIG_KEYS = LEGACY_CONFIG_KEYS - frozenset(
    {"photos", "ledger", "fast_skip", "audit"}
)


_MISSING = object()


def _dict_get(mapping: dict[str, Any], dotted: str, default: Any) -> Any:
    """按点号路径读取字典；缺失时返回 ``default``"""
    value: Any = mapping
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            return default
        value = value[part]
    return value


def _legacy_get(config: Any, key: str) -> Any:
    """把旧配置路径映射到 v2 属性；不适用时返回 ``_MISSING``"""
    prefix, _, rest = key.partition(".")
    if prefix == "nas":
        return _dict_get(config.nas, rest, _MISSING)
    if prefix == "photos":
        if rest == "root":
            return config.photo_root
        if rest == "layout":
            return config.photo_layout
        return _dict_get(config.photos, rest, _MISSING)
    if prefix == "ledger":
        if rest == "remote_path":
            return config.ledger_root
        return _dict_get(config.ledger, rest, _MISSING)
    if prefix == "storage" and rest == "eject_after_sync":
        return config.eject_after_sync
    if prefix == "watch":
        return _dict_get(config.watch, rest, _MISSING)
    if prefix == "upload":
        return _dict_get(config.transfer, rest, _MISSING)
    if prefix == "sound":
        return _dict_get(config.sound, rest, _MISSING)
    if prefix == "notifications":
        return _dict_get(config.notifications, rest, _MISSING)
    if prefix == "database":
        if rest == "path":
            return str(config.database_path)
        if rest == "manifest_path":
            return str(config.manifest_path)
    if prefix == "performance":
        return _dict_get(config.performance, rest, _MISSING)
    return _MISSING


class ConfigVersionError(ValueError):
    """配置文件版本不受支持或无法迁移"""


def deprecated_config_keys(loaded: dict[str, Any]) -> list[str]:
    """
    找出配置中已废弃或不再支持的键路径

    Args:
        loaded: 从 YAML 读取的原始配置字典

    Returns:
        已废弃键的点号路径列表；用于加载告警与迁移清理
    """
    keys: list[str] = []
    source = loaded.get("source")
    if isinstance(source, dict) and "policy" in source:
        keys.append("source.policy")
    audit = loaded.get("audit")
    if isinstance(audit, dict) and "hash_mode" in audit:
        keys.append("audit.hash_mode")
    destination = loaded.get("destination")
    if isinstance(destination, dict):
        for backend in ("smb", "ftp"):
            if backend in destination:
                keys.append(f"destination.{backend}")
    return keys


def _strip_deprecated_config_keys(loaded: dict[str, Any]) -> None:
    """
    从原始配置字典中移除已废弃键

    这些字段不改变程序行为；移除后再与默认配置合并，可避免废弃内容继续
    被写出到新配置。非字典分组保持原样，交给后续合并逻辑处理。

    Args:
        loaded: 从 YAML 读取的原始配置字典
    """
    source = loaded.get("source")
    if isinstance(source, dict):
        source.pop("policy", None)
    audit = loaded.get("audit")
    if isinstance(audit, dict):
        audit.pop("hash_mode", None)
    destination = loaded.get("destination")
    if isinstance(destination, dict):
        destination.pop("smb", None)
        destination.pop("ftp", None)


def _migrate_legacy_config(loaded: dict[str, Any]) -> dict[str, Any]:
    """
    把旧版配置迁移为 v2 结构

    迁移只发生在内存中；调用 ``config migrate --write`` 才会写回文件。

    Args:
        loaded: 旧版 YAML 字典

    Returns:
        v2 结构的配置字典
    """
    migrated: dict[str, Any] = {"config_version": 2}
    destination = migrated.setdefault("destination", {})
    source = migrated.setdefault("source", {})
    state = migrated.setdefault("state", {})
    transfer = migrated.setdefault("transfer", {})
    cache = migrated.setdefault("cache", {})
    feedback = migrated.setdefault("feedback", {})
    ledger = migrated.setdefault("ledger", {})

    nas = loaded.get("nas")
    if isinstance(nas, dict):
        destination["sftp"] = dict(nas)

    photos = loaded.get("photos")
    if isinstance(photos, dict):
        if "root" in photos:
            destination["photos_root"] = photos["root"]
        if "layout" in photos:
            migrated.setdefault("photos", {})["layout"] = photos["layout"]

    old_ledger = loaded.get("ledger")
    if isinstance(old_ledger, dict):
        if "remote_path" in old_ledger:
            destination["ledger_root"] = old_ledger["remote_path"]
        if "local_dir" in old_ledger:
            state["ledger_dir"] = old_ledger["local_dir"]
        if "outbox_dir" in old_ledger:
            state["outbox_dir"] = old_ledger["outbox_dir"]
        for key in ("host_id", "verify_segments", "segment_max_events"):
            if key in old_ledger:
                ledger[key] = old_ledger[key]

    storage = loaded.get("storage")
    if isinstance(storage, dict) and "eject_after_sync" in storage:
        source["eject"] = storage["eject_after_sync"]

    watch = loaded.get("watch")
    if isinstance(watch, dict):
        source["watch"] = dict(watch)

    database = loaded.get("database")
    if isinstance(database, dict):
        if "path" in database:
            state["database"] = database["path"]
        if "manifest_path" in database:
            state["manifest"] = database["manifest_path"]

    performance = loaded.get("performance")
    if isinstance(performance, dict):
        if "use_local_cache" in performance:
            transfer["strategy"] = (
                "stage" if performance["use_local_cache"] else "direct"
            )
        cache_keys = {
            "cache_dir": "dir",
            "max_cache_size_gb": "max_size_gb",
            "cache_min_free_gb": "min_free_gb",
            "cache_retention_days": "retention_days",
            "cleanup_on_success": "cleanup_on_success",
        }
        for old_key, new_key in cache_keys.items():
            if old_key in performance:
                cache[new_key] = performance[old_key]

    upload = loaded.get("upload")
    if isinstance(upload, dict):
        transfer.update(upload)

    sound = loaded.get("sound")
    if isinstance(sound, dict):
        feedback["sound"] = dict(sound)
    notifications = loaded.get("notifications")
    if isinstance(notifications, dict):
        feedback["notifications"] = dict(notifications)

    for key in ("fast_skip", "audit", "logging", "timezone", "language"):
        if key in loaded:
            migrated[key] = loaded[key]

    return migrated


def _parse_hook_command_line(value: Any, label: str) -> tuple[str, ...] | None:
    """
    解析单条钩子的 command 字段

    Args:
        value: 原始配置值，支持 YAML argv 列表或字符串
        label: 配置项位置，用于日志

    Returns:
        命令 token 元组；非法配置返回 ``None`` 并记录警告
    """
    if isinstance(value, str):
        try:
            tokens = shlex.split(value)
        except ValueError as exc:
            logger.warning(
                "%s command cannot be parsed: %s; disabling hook", label, exc
            )
            return None
        if not tokens or not tokens[0].strip():
            logger.warning("%s command is empty; disabling hook", label)
            return None
        return tuple(tokens)
    if isinstance(value, list):
        if not value or not all(isinstance(item, str) for item in value):
            logger.warning(
                "%s command must be a non-empty list of strings; disabling hook",
                label,
            )
            return None
        if not value[0].strip():
            logger.warning("%s executable is empty; disabling hook", label)
            return None
        return tuple(value)
    logger.warning(
        "%s command must be a string or list of strings; disabling hook", label
    )
    return None


def _parse_hook_events(value: Any, label: str) -> tuple[str, ...] | None:
    """
    解析单条钩子的 events 字段

    任何未知事件都会禁用整条钩子，避免命令在用户未预期的事件上运行。

    Args:
        value: 原始配置值
        label: 配置项位置，用于日志

    Returns:
        规范化后的非空事件元组；非法配置返回 ``None`` 并记录警告
    """
    if not isinstance(value, list) or not value:
        logger.warning("%s events must be a non-empty list; disabling hook", label)
        return None
    events: list[str] = []
    for item in value:
        if not isinstance(item, str):
            logger.warning("%s events must contain strings; disabling hook", label)
            return None
        name = item.strip().lower()
        if name not in HOOK_EVENTS:
            logger.warning("%s contains unknown event %r; disabling hook", label, item)
            return None
        if name not in events:
            events.append(name)
    return tuple(events)


def _parse_hook_timeout(value: Any, label: str) -> float | None:
    """
    解析单条钩子的 timeout_sec 字段

    Args:
        value: 原始配置值
        label: 配置项位置，用于日志

    Returns:
        正数超时秒数；非法配置返回 ``None`` 并记录警告
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        logger.warning(
            "%s timeout_sec must be a positive number; disabling hook", label
        )
        return None
    try:
        timeout = float(value)
    except (OverflowError, ValueError):
        timeout = float("nan")
    if math.isfinite(timeout) and timeout > 0:
        return timeout
    logger.warning("%s timeout_sec must be a positive number; disabling hook", label)
    return None


def _parse_hook_command(index: int, raw: Any) -> HookCommandSettings | None:
    """
    解析并校验单条外部命令钩子配置

    Args:
        index: 配置中的序号（从 1 开始）
        raw: 原始配置项

    Returns:
        已校验配置；任意字段非法时返回 ``None`` 并记录警告
    """
    label = f"hooks.commands[{index}]"
    if not isinstance(raw, dict):
        logger.warning("%s must be a mapping; disabling hook", label)
        return None
    command = _parse_hook_command_line(raw.get("command"), label)
    if command is None:
        return None
    events = _parse_hook_events(raw.get("events"), label)
    if events is None:
        return None
    timeout = _parse_hook_timeout(
        raw.get("timeout_sec", HOOK_COMMAND_DEFAULT_TIMEOUT_SEC),
        label,
    )
    if timeout is None:
        return None
    return HookCommandSettings(
        command=command,
        events=events,
        timeout_sec=timeout,
    )


class ConfigLoadError(Exception):
    """配置文件无法读取或解析（用户可修复的配置错误）"""

    def __init__(self, path: Path, detail: str) -> None:
        """
        初始化配置加载错误

        Args:
            path: 配置文件路径
            detail: 面向用户的错误细节（已本地化）
        """
        self.path = path
        self.detail = detail
        super().__init__(f"{path}: {detail}")


def read_config_file(path: Path) -> Any:
    """
    读取配置 YAML 文件并把编码、语法与 IO 错误转换为友好异常

    使用 ``utf-8-sig`` 兼容带 BOM 的 UTF-8 配置文件；不猜测 GBK 或 UTF-16
    等编码，避免静默加载乱码配置。

    Args:
        path: 配置文件路径

    Returns:
        ``yaml.safe_load`` 的结果，调用方负责映射类型校验

    Raises:
        ConfigLoadError: 文件不是合法 UTF-8、YAML 语法错误或读取失败
    """
    try:
        with open(path, encoding="utf-8-sig") as handle:
            return yaml.safe_load(handle)
    except UnicodeDecodeError as exc:
        raise ConfigLoadError(
            path,
            tr(
                "configuration file is not valid UTF-8; save it as UTF-8 (BOM optional)"
            ),
        ) from exc
    except yaml.YAMLError as exc:
        raise ConfigLoadError(
            path,
            tr("configuration file contains invalid YAML: %(error)s", error=exc),
        ) from exc
    except OSError as exc:
        raise ConfigLoadError(
            path,
            tr("cannot read configuration file: %(error)s", error=exc),
        ) from exc


class Config:
    """配置类"""

    def __init__(
        self, config_path: str | None = None, *, create_if_missing: bool = True
    ) -> None:
        """
        初始化配置

        Args:
            config_path: 配置文件路径，默认使用
                ``~/.config/nas-photosync/config.yaml``
            create_if_missing: 文件不存在时是否立即写入默认配置；交互向导
                读取配置时传 ``False``，避免在用户确认前落盘
        """
        if config_path is None:
            resolved_path: Path = (
                Path.home() / ".config" / "nas-photosync" / "config.yaml"
            )
        else:
            resolved_path = Path(config_path).expanduser()

        self.config_path: Path = resolved_path
        self._config: dict[str, Any] = {}
        self._create_if_missing = create_if_missing
        self._load_config()

    def _load_config(self) -> None:
        """加载配置文件，并与默认配置深度合并"""
        defaults = self._get_default_config()
        if not self.config_path.exists():
            self._config = defaults
            if self._create_if_missing:
                self._save_config()
            return

        self._check_existing_permissions()
        loaded = read_config_file(self.config_path)
        if not isinstance(loaded, dict):
            loaded = {}

        for key in deprecated_config_keys(loaded):
            logger.warning(
                "Configuration key %s is deprecated and ignored; "
                "remove it from the config file",
                key,
            )
        _strip_deprecated_config_keys(loaded)

        if "config_version" not in loaded and LEGACY_CONFIG_KEYS.intersection(loaded):
            logger.warning(
                "Legacy configuration detected; migrating in memory. Run "
                "`nasphotosync config migrate --write` to persist the v2 format."
            )
            loaded = _migrate_legacy_config(loaded)

        self._config = _deep_merge(defaults, loaded)

    def _check_existing_permissions(self) -> None:
        """
        加载已有配置前告警并尽力收紧过宽权限

        配置文件可能包含 NAS 主机、用户名与密码文件路径等敏感信息。POSIX
        下若已有文件对 group/other 可读，则尝试收紧到 ``0o600`` 并告警；
        只读挂载或权限不足时仅告警并继续加载，不影响正常使用。

        符号链接配置只告警不跟随修改，后续保存会原子替换链接本身。
        """
        if IS_WINDOWS:
            return
        try:
            info = self.config_path.lstat()
        except OSError:
            return
        if stat.S_ISLNK(info.st_mode):
            logger.warning(
                "Config path %s is a symlink; reading its target without modifying it",
                self.config_path,
            )
            return
        if not stat.S_ISREG(info.st_mode):
            return
        mode = stat.S_IMODE(info.st_mode)
        if not mode & 0o077:
            return
        try:
            fd = open_regular_file(
                self.config_path,
                os.O_RDONLY,
                enforce_mode=0o600,
                purpose="config file",
            )
        except OSError as exc:
            logger.warning(
                "Config file %s has permissions %04o broader than 0600 and "
                "could not be tightened: %s",
                self.config_path,
                mode,
                exc,
            )
            return
        os.close(fd)
        logger.warning(
            "Tightened config file permissions for %s from %04o to 0600",
            self.config_path,
            mode,
        )

    def _save_config(self) -> None:
        """
        原子保存配置文件

        配置文件可能包含 NAS 主机、用户名与密码文件路径等敏感信息：父目录
        收紧为 ``0o700``，内容先写入同目录随机临时文件并 fsync，再通过
        ``os.replace`` 原子替换目标文件（权限 ``0o600``）。序列化或写入失败
        时原配置保持不变，且符号链接目标文件不会被写穿。
        """
        if self.config_path.parent != Path("."):
            ensure_private_dir(
                self.config_path.parent,
                mode=0o700,
                purpose="config",
            )
        content = yaml.dump(
            self._config,
            allow_unicode=True,
            default_flow_style=False,
            sort_keys=False,
        )
        atomic_write_text(self.config_path, content, mode=0o600)

    def save(self) -> None:
        """把当前配置写回文件"""
        self._save_config()

    def _get_default_config(self) -> dict[str, Any]:
        """获取默认配置"""
        return default_config()

    # ------------------------------------------------------------------
    # 新分组
    # ------------------------------------------------------------------

    @property
    def config_version(self) -> int:
        """配置版本号"""
        value = self._config.get("config_version", 2)
        return int(value) if isinstance(value, int) else 2

    @property
    def source(self) -> dict[str, Any]:
        """源设备与触发配置"""
        value = self._config.get("source", {})
        return value if isinstance(value, dict) else {}

    @property
    def destination(self) -> dict[str, Any]:
        """目标端与后端配置"""
        value = self._config.get("destination", {})
        return value if isinstance(value, dict) else {}

    @property
    def transfer(self) -> dict[str, Any]:
        """上传传输与校验配置"""
        value = self._config.get("transfer", {})
        return value if isinstance(value, dict) else {}

    @property
    def state(self) -> dict[str, Any]:
        """本地持久状态配置"""
        value = self._config.get("state", {})
        return value if isinstance(value, dict) else {}

    @property
    def cache(self) -> dict[str, Any]:
        """本地缓存配置"""
        value = self._config.get("cache", {})
        return value if isinstance(value, dict) else {}

    @property
    def feedback(self) -> dict[str, Any]:
        """声音与通知配置"""
        value = self._config.get("feedback", {})
        return value if isinstance(value, dict) else {}

    @property
    def hooks(self) -> dict[str, Any]:
        """外部命令钩子配置"""
        value = self._config.get("hooks", {})
        return value if isinstance(value, dict) else {}

    @property
    def source_mount_point(self) -> str:
        """显式源挂载点；空字符串表示自动发现"""
        return str(self.source.get("mount_point", "") or "").strip()

    @property
    def source_scan_roots(self) -> list[str]:
        """源扫描根目录列表"""
        raw = self.source.get("scan_roots", [])
        if not isinstance(raw, list):
            logger.warning("source.scan_roots must be a list; using defaults")
            return []
        return [str(item).strip() for item in raw if str(item).strip()]

    @property
    def source_discovery(self) -> str:
        """源设备发现方式"""
        return _parse_choice(
            self.source.get("discovery", "auto"),
            "source.discovery",
            SOURCE_DISCOVERY_MODES,
            "auto",
        )

    @property
    def source_card_id(self) -> str:
        """卡片标识读取策略：``auto`` 或 ``off``

        使用 ``_parse_choice`` 统一处理 YAML 布尔值：PyYAML 会把未加引号的
        ``off`` 解析成 ``False``，若直接转字符串会得到 ``"false"`` 并静默
        回落到 ``auto``，导致容器内期望关闭卡片标识却未生效。
        """
        return _parse_choice(
            self.source.get("card_id", "auto"),
            "source.card_id",
            CARD_ID_MODES,
            "auto",
        )

    @property
    def destination_backend(self) -> str:
        """目标后端名称

        ``smb`` / ``ftp`` 已明确不提供原生实现；保留原值返回，由运行时装配、
        doctor 与 watch 预检给出清晰的“不支持”错误，避免静默回退到 SFTP。
        """
        raw = self.destination.get("backend", "sftp")
        if isinstance(raw, str):
            normalized = raw.strip().lower()
            if normalized in UNSUPPORTED_DESTINATION_BACKENDS:
                return normalized
        return _parse_choice(
            raw,
            "destination.backend",
            DESTINATION_BACKENDS,
            "sftp",
        )

    @property
    def webdav(self) -> dict[str, Any]:
        """WebDAV 后端配置字典"""
        value = self.destination.get("webdav", {})
        return value if isinstance(value, dict) else {}

    @property
    def webdav_url(self) -> str:
        """WebDAV 根地址"""
        return str(self.webdav.get("url", "") or "").strip()

    @property
    def webdav_username(self) -> str:
        """WebDAV 用户名"""
        return str(self.webdav.get("username", "") or "").strip()

    @property
    def webdav_password_file(self) -> str:
        """WebDAV 密码文件路径"""
        return str(self.webdav.get("password_file", "") or "").strip()

    @property
    def webdav_ca_file(self) -> str:
        """WebDAV CA/自签证书文件路径"""
        return str(self.webdav.get("ca_file", "") or "").strip()

    @property
    def webdav_tls_server_name(self) -> str:
        """WebDAV TLS 校验与 SNI 使用的主机名"""
        return str(self.webdav.get("tls_server_name", "") or "").strip()

    @property
    def webdav_verify_tls(self) -> bool:
        """是否校验 WebDAV 服务端 TLS 证书"""
        return _parse_bool(
            self.webdav.get("verify_tls", True),
            "destination.webdav.verify_tls",
            True,
        )

    @property
    def webdav_allow_insecure_http(self) -> bool:
        """是否显式允许明文 HTTP WebDAV"""
        return _parse_bool(
            self.webdav.get("allow_insecure_http", False),
            "destination.webdav.allow_insecure_http",
            False,
        )

    @property
    def webdav_auth(self) -> str:
        """WebDAV 认证方式：``auto`` / ``basic`` / ``digest``"""
        return _parse_choice(
            self.webdav.get("auth", "auto"),
            "destination.webdav.auth",
            WEBDAV_AUTH_MODES,
            "auto",
        )

    @property
    def webdav_case_sensitive(self) -> bool:
        """WebDAV 目标路径是否大小写敏感"""
        return _parse_bool(
            self.webdav.get("case_sensitive", True),
            "destination.webdav.case_sensitive",
            True,
        )

    @property
    def webdav_use_env_proxy(self) -> bool:
        """WebDAV 是否使用环境变量代理"""
        return _parse_bool(
            self.webdav.get("use_env_proxy", False),
            "destination.webdav.use_env_proxy",
            False,
        )

    # ------------------------------------------------------------------
    # 路径派生
    # ------------------------------------------------------------------

    @property
    def _state_dir(self) -> Path:
        """本地状态根目录"""
        raw = str(self.state.get("dir", "~/.local/share/nas-photosync"))
        return Path(raw).expanduser()

    def _state_path(self, key: str, default_name: str) -> Path:
        """读取可选覆盖路径，否则使用状态根目录下的默认文件"""
        raw = str(self.state.get(key, "") or "").strip()
        return Path(raw).expanduser() if raw else self._state_dir / default_name

    @property
    def database_path(self) -> Path:
        """本地 SQLite 缓存路径"""
        return self._state_path("database", "cache.db")

    @property
    def manifest_path(self) -> Path:
        """本地卡片清单路径；未显式配置时与数据库同目录"""
        raw = str(self.state.get("manifest", "") or "").strip()
        if raw:
            return Path(raw).expanduser()
        return self.database_path.with_name("manifest.db")

    @property
    def ledger_local_dir(self) -> Path:
        """本地账本镜像目录"""
        return self._state_path("ledger_dir", "ledger")

    @property
    def ledger_outbox_dir(self) -> Path:
        """本地账本 outbox 目录"""
        return self._state_path("outbox_dir", "outbox")

    @property
    def journal_dir(self) -> Path:
        """上传批次 journal 目录"""
        raw = str(self.state.get("journal_dir", "") or "").strip()
        if raw:
            return Path(raw).expanduser()
        return self.ledger_local_dir.parent / "journal"

    @property
    def lock_path(self) -> Path:
        """本地操作锁文件路径；默认与账本本地目录同级"""
        raw = str(self.state.get("lock_path", "") or "").strip()
        if raw:
            return Path(raw).expanduser()
        return self.ledger_local_dir.parent / "nas-photosync.lock"

    @property
    def photo_root(self) -> str:
        """
        获取当前后端的照片根目录

        Returns:
            ``local`` 后端返回 ``destination.local.photos_dir``；其他后端
            返回 NAS 内逻辑路径 ``destination.photos_root``
        """
        destination = self.destination
        if self.destination_backend == "local":
            local = destination.get("local", {})
            raw = str(local.get("photos_dir", "") or "").strip()
            if raw:
                return raw
        raw = str(destination.get("photos_root", "") or "").strip()
        if not raw:
            logger.warning(
                "photos.root is empty (destination.photos_root); configure it with "
                "`nasphotosync config init --interactive`"
            )
            return ""
        return raw

    @property
    def ledger_root(self) -> str:
        """获取当前后端的账本根目录"""
        destination = self.destination
        if self.destination_backend == "local":
            local = destination.get("local", {})
            raw = str(local.get("ledger_dir", "") or "").strip()
            if raw:
                return raw
        raw = str(destination.get("ledger_root", "") or "").strip()
        if not raw:
            logger.warning(
                "destination.ledger_root is empty; configure it with "
                "`nasphotosync config init --interactive`"
            )
            return ""
        return raw

    @property
    def photo_layout(self) -> str:
        """获取照片目录布局"""
        return _parse_choice(
            self.photos.get("layout", "flat"),
            "photos.layout",
            PHOTO_LAYOUTS,
            "flat",
        )

    @property
    def include_videos(self) -> bool:
        """是否把视频纳入扫描与相机卡识别"""
        return _parse_bool(
            self.media.get("include_videos", True),
            "media.include_videos",
            True,
        )

    # ------------------------------------------------------------------
    # 兼容旧属性
    # ------------------------------------------------------------------

    @property
    def nas(self) -> dict[str, Any]:
        """获取 SFTP 连接配置（兼容旧代码）"""
        value = self.destination.get("sftp", {})
        return value if isinstance(value, dict) else {}

    @property
    def photos(self) -> dict[str, Any]:
        """获取照片目录配置（包含兼容旧字段 ``root``）"""
        value = self._config.get("photos")
        if not isinstance(value, dict):
            return {}
        config = dict(value)
        config["root"] = self.photo_root
        return config

    @property
    def media(self) -> dict[str, Any]:
        """获取媒体格式与识别范围配置"""
        value = self._config.get("media", {})
        return value if isinstance(value, dict) else {}

    @property
    def ledger(self) -> dict[str, Any]:
        """获取账本配置"""
        value = self._config.get("ledger", {})
        return value if isinstance(value, dict) else {}

    @property
    def ledger_host_id(self) -> str:
        """
        获取配置中显式指定的主机标识

        ``null``/空字符串视为未配置（自动生成），与 doctor/hooks 的语义保持
        一致；其他非字符串类型（数字、布尔、列表、映射）直接报错，避免被
        ``str(None)`` 之类隐式转换误当成合法标识。

        Returns:
            去除首尾空白后的主机标识；未配置时返回空字符串

        Raises:
            InvalidHostIdError: 配置值不是字符串或 ``null``
        """
        raw = self.ledger.get("host_id", "")
        if raw is None:
            return ""
        if not isinstance(raw, str):
            raise InvalidHostIdError(
                f"ledger.host_id must be a string or null, got {type(raw).__name__}"
            )
        return raw.strip()

    @property
    def storage(self) -> dict[str, Any]:
        """获取源设备策略（兼容旧名称）"""
        return {"eject_after_sync": self.source.get("eject", "auto")}

    @property
    def database(self) -> dict[str, Any]:
        """获取本地缓存路径（兼容旧名称）"""
        return {
            "path": str(self.database_path),
            "manifest_path": str(self.manifest_path),
        }

    @property
    def performance(self) -> dict[str, Any]:
        """获取缓存与传输策略（兼容旧名称）"""
        cache = self.cache
        return {
            "use_local_cache": self.transfer.get("strategy", "auto") != "direct",
            "cache_dir": cache.get("dir", "~/.cache/nas-photosync"),
            "max_cache_size_gb": cache.get("max_size_gb", 20),
            "cache_min_free_gb": cache.get("min_free_gb", 5),
            "cache_retention_days": cache.get("retention_days", 7),
            "cleanup_on_success": cache.get("cleanup_on_success", True),
        }

    @property
    def watch(self) -> dict[str, Any]:
        """获取 watch 配置（兼容旧名称）"""
        value = self.source.get("watch", {})
        return value if isinstance(value, dict) else {}

    @property
    def sound(self) -> dict[str, Any]:
        """获取声音配置"""
        value = self.feedback.get("sound", {})
        return value if isinstance(value, dict) else {}

    @property
    def notifications(self) -> dict[str, Any]:
        """获取通知配置"""
        value = self.feedback.get("notifications", {})
        return value if isinstance(value, dict) else {}

    @property
    def upload(self) -> dict[str, Any]:
        """获取上传配置（兼容旧名称）"""
        return self.transfer

    # ------------------------------------------------------------------
    # 策略与设置
    # ------------------------------------------------------------------

    @property
    def eject_after_sync(self) -> str:
        """获取同步后卸载策略"""
        raw = self.source.get("eject")
        value = str(raw if raw is not None else "auto").strip().lower()
        if value not in EJECT_POLICIES:
            logger.warning(
                "Invalid source.eject value: %r; falling back to auto",
                raw,
            )
            return "auto"
        return value

    def override_eject_after_sync(self, policy: str) -> None:
        """临时覆盖本次运行的卸载策略"""
        value = str(policy).strip().lower()
        if value not in EJECT_POLICIES:
            raise ValueError(f"Invalid eject policy: {policy!r}")
        self._config.setdefault("source", {})["eject"] = value

    def watch_settings(self) -> WatchSettings:
        """读取并校验 watch 模式配置"""
        watch = self.watch
        poll_interval = _parse_watch_number(
            watch.get("poll_interval_sec", 1.0),
            "source.watch.poll_interval_sec",
            minimum=0.0,
            exclusive=True,
        )
        settle = _parse_watch_number(
            watch.get("settle_sec", 2.0),
            "source.watch.settle_sec",
            minimum=0.0,
            exclusive=False,
        )
        timeout = _parse_watch_number(
            watch.get("timeout_sec", 0),
            "source.watch.timeout_sec",
            minimum=0.0,
            exclusive=False,
        )
        loop_interval = _parse_watch_number(
            watch.get("loop_interval_sec", 10.0),
            "source.watch.loop_interval_sec",
            minimum=0.0,
            exclusive=False,
        )
        removed_settle = _parse_watch_number(
            watch.get("removed_settle_sec", 5.0),
            "source.watch.removed_settle_sec",
            minimum=0.0,
            exclusive=False,
        )
        return WatchSettings(
            poll_interval_sec=poll_interval,
            settle_sec=settle,
            timeout_sec=timeout,
            loop_interval_sec=loop_interval,
            removed_settle_sec=removed_settle,
        )

    def sound_settings(self) -> SoundSettings:
        """读取并校验声音提示配置"""
        sound = self.sound
        return SoundSettings(
            mode=_parse_choice(
                sound.get("mode", "auto"), "feedback.sound.mode", SOUND_MODES, "auto"
            ),
            volume=_parse_volume(
                sound.get("volume", 0.8), "feedback.sound.volume", 0.8
            ),
            success_pattern=_parse_choice(
                sound.get("success_pattern", "rising"),
                "feedback.sound.success_pattern",
                SOUND_PATTERNS,
                "rising",
            ),
            failure_pattern=_parse_choice(
                sound.get("failure_pattern", "falling"),
                "feedback.sound.failure_pattern",
                SOUND_PATTERNS,
                "falling",
            ),
        )

    def notification_settings(self) -> NotificationSettings:
        """读取并校验桌面通知配置"""
        notifications = self.notifications
        return NotificationSettings(
            mode=_parse_choice(
                notifications.get("mode", "auto"),
                "feedback.notifications.mode",
                NOTIFICATION_MODES,
                "auto",
            ),
            timeout_sec=_parse_non_negative_seconds(
                notifications.get("timeout_sec", 6),
                "feedback.notifications.timeout_sec",
                6.0,
            ),
            notify_no_photos=_parse_bool(
                notifications.get("notify_no_photos", True),
                "feedback.notifications.notify_no_photos",
                True,
            ),
            notify_started=_parse_bool(
                notifications.get("notify_started", True),
                "feedback.notifications.notify_started",
                True,
            ),
            notify_ejected=_parse_bool(
                notifications.get("notify_ejected", True),
                "feedback.notifications.notify_ejected",
                True,
            ),
            show_mount_point=_parse_bool(
                notifications.get("show_mount_point", True),
                "feedback.notifications.show_mount_point",
                True,
            ),
        )

    def hook_command_settings(self) -> tuple[HookCommandSettings, ...]:
        """读取并校验外部命令钩子配置，跳过非法条目并记录警告"""
        raw_commands = self.hooks.get("commands", [])
        if not isinstance(raw_commands, list):
            logger.warning("hooks.commands must be a list; disabling all hook commands")
            return ()
        parsed: list[HookCommandSettings] = []
        for index, item in enumerate(raw_commands, start=1):
            setting = _parse_hook_command(index, item)
            if setting is not None:
                parsed.append(setting)
        return tuple(parsed)

    @property
    def timezone(self) -> str:
        """获取默认时区"""
        value = self._config.get("timezone", "Asia/Shanghai")
        return value if isinstance(value, str) else "Asia/Shanghai"

    @property
    def language(self) -> str:
        """获取界面语言设置"""
        return parse_language(self._config.get("language", "auto"))

    @property
    def logging(self) -> dict[str, Any]:
        """获取日志配置"""
        value = self._config.get("logging", {})
        return value if isinstance(value, dict) else {}

    # ------------------------------------------------------------------
    # 传输与快速跳过
    # ------------------------------------------------------------------

    @property
    def transfer_strategy(self) -> str:
        """获取本地缓存策略"""
        return _parse_choice(
            self.transfer.get("strategy", "auto"),
            "transfer.strategy",
            TRANSFER_STRATEGIES,
            "auto",
        )

    @property
    def require_atomic_rename(self) -> bool:
        """是否要求目标端支持原子不覆盖放置"""
        return _parse_bool(
            self.transfer.get("require_atomic_rename", True),
            "transfer.require_atomic_rename",
            True,
        )

    @property
    def upload_verify(self) -> dict[str, Any]:
        """获取上传后校验配置"""
        value = self.transfer.get("verify", {})
        return value if isinstance(value, dict) else {}

    @property
    def upload_verify_mode(self) -> str:
        """上传后校验模式

        历史配置中的 ``auto`` 已废弃，不再按 ``off`` 静默处理；这里显式告警
        并回退到默认的 ``size`` 校验。
        """
        raw = self.upload_verify.get("mode", "size")
        if isinstance(raw, str) and raw.strip().lower() == "auto":
            logger.warning(
                "transfer.verify.mode 'auto' is deprecated; falling back to 'size'"
            )
            return "size"
        return _parse_choice(
            raw,
            "transfer.verify.mode",
            UPLOAD_VERIFY_MODES,
            "size",
        )

    @property
    def upload_verify_sample_percent(self) -> int:
        """``sample`` 模式下执行哈希校验的百分比"""
        return _parse_percent(
            self.upload_verify.get("sample_percent", 10),
            "transfer.verify.sample_percent",
            default=10,
        )

    @property
    def upload_timeout(self) -> dict[str, Any]:
        """获取上传超时配置"""
        value = self.transfer.get("timeout", {})
        return value if isinstance(value, dict) else {}

    @property
    def upload_timeout_mode(self) -> str:
        """单文件上传超时模式"""
        return _parse_choice(
            self.upload_timeout.get("mode", "auto"),
            "transfer.timeout.mode",
            UPLOAD_TIMEOUT_MODES,
            "auto",
        )

    @property
    def upload_timeout_base_sec(self) -> int:
        """``auto`` 的基础预算或 ``fixed`` 的固定超时"""
        return _parse_positive_int(
            self.upload_timeout.get("base_sec", 300),
            "transfer.timeout.base_sec",
            default=300,
        )

    @property
    def upload_min_speed_mib_s(self) -> float:
        """``auto`` 模式估算吞吐下限"""
        return _parse_positive_float(
            self.upload_timeout.get("min_speed_mib_s", 2.0),
            "transfer.timeout.min_speed_mib_s",
            default=2.0,
        )

    @property
    def upload_timeout_max_sec(self) -> int:
        """``auto`` 模式的单文件超时上限"""
        maximum = _parse_positive_int(
            self.upload_timeout.get("max_sec", 21600),
            "transfer.timeout.max_sec",
            default=21600,
        )
        return max(self.upload_timeout_base_sec, maximum)

    @property
    def rename_policy(self) -> dict[str, Any]:
        """获取远端重命名超时与重试配置"""
        value = self.transfer.get("rename", {})
        return value if isinstance(value, dict) else {}

    @property
    def rename_timeout_sec(self) -> float:
        """单次远端改名尝试的超时秒数"""
        return _parse_positive_float(
            self.rename_policy.get("timeout_sec", 60),
            "transfer.rename.timeout_sec",
            default=60.0,
        )

    @property
    def rename_retries(self) -> int:
        """远端改名失败后的额外重试次数"""
        return _parse_non_negative_int(
            self.rename_policy.get("retries", 1),
            "transfer.rename.retries",
            default=1,
        )

    @property
    def rename_retry_backoff_sec(self) -> float:
        """远端改名每次重试前的固定等待秒数"""
        return _parse_non_negative_seconds(
            self.rename_policy.get("retry_backoff_sec", 1.0),
            "transfer.rename.retry_backoff_sec",
            default=1.0,
        )

    @property
    def upload_temp(self) -> dict[str, Any]:
        """获取远端临时文件清理配置"""
        value = self.transfer.get("temp", {})
        return value if isinstance(value, dict) else {}

    @property
    def upload_temp_max_age_hours(self) -> float:
        """远端 ``.temp`` 过期清理阈值"""
        return _parse_non_negative_seconds(
            self.upload_temp.get("max_age_hours", 72),
            "transfer.temp.max_age_hours",
            72.0,
        )

    @property
    def upload_remote_fsync(self) -> str:
        """远端 fsync 策略"""
        return _parse_choice(
            self.transfer.get("remote_fsync", "auto"),
            "transfer.remote_fsync",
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
        """已知照片快速跳过策略"""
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
        """全量哈希提醒间隔天数"""
        return _parse_non_negative_int(
            self.fast_skip.get("full_hash_interval_days", 0),
            "fast_skip.full_hash_interval_days",
            default=0,
        )

    @property
    def verified_ttl_days(self) -> int:
        """可信清单条目最长有效天数；``0`` 表示不检查时间窗口"""
        value = _parse_non_negative_int(
            self.fast_skip.get("verified_ttl_days", 0),
            "fast_skip.verified_ttl_days",
            default=0,
            maximum=None,
        )
        if value > MAX_VERIFIED_TTL_DAYS:
            logger.warning(
                "fast_skip.verified_ttl_days is too large: %s (maximum %s); "
                "clamping to the maximum",
                value,
                MAX_VERIFIED_TTL_DAYS,
            )
            return MAX_VERIFIED_TTL_DAYS
        return value

    @property
    def audit(self) -> dict[str, Any]:
        """获取审计配置"""
        value = self._config.get("audit", {})
        return value if isinstance(value, dict) else {}

    def get(self, key: str, default: Any = None) -> Any:
        """获取配置项，支持新分组与旧点号路径"""
        legacy = _legacy_get(self, key)
        if legacy is not _MISSING:
            return legacy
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

    def get_raw(self, dotted: str, default: Any = None) -> Any:
        """
        按点号路径读取合并后的原始配置值

        供配置向导、模板生成等低频编辑场景使用；普通业务代码应优先使用
        类型化属性访问器。

        Args:
            dotted: 点号分隔的配置路径，例如 ``destination.backend``
            default: 路径不存在或中间值不是字典时的回退值

        Returns:
            原始配置值或默认值
        """
        return _dict_get(self._config, dotted, default)

    def set_raw(self, dotted: str, value: Any) -> None:
        """
        按点号路径写入原始配置值

        自动创建缺失的中间字典；若中间节点不是字典则覆盖为字典。仅供配置
        向导、模板生成和迁移等编辑场景使用。

        Args:
            dotted: 点号分隔的配置路径
            value: 待写入的值
        """
        parts = dotted.split(".")
        current = self._config
        for part in parts[:-1]:
            child = current.get(part)
            if not isinstance(child, dict):
                child = {}
                current[part] = child
            current = child
        current[parts[-1]] = value

    def clone(self) -> Config:
        """
        复制当前配置对象

        返回使用相同配置路径、但持有独立原始数据深拷贝的新对象，便于
        交互式向导在保存前基于现有配置构造候选配置。

        Returns:
            独立的 :class:`Config` 副本
        """
        clone = Config.__new__(Config)
        clone.config_path = self.config_path
        clone._create_if_missing = self._create_if_missing
        clone._config = copy.deepcopy(self._config)
        return clone
