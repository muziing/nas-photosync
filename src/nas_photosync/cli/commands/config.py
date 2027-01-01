"""
配置管理命令

提供 ``config init`` 与 ``config migrate``，用于生成 v2 配置和迁移旧文件。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from nas_photosync.app.config import (
    LEGACY_ONLY_CONFIG_KEYS,
    Config,
    ConfigLoadError,
    deprecated_config_keys,
    read_config_file,
)
from nas_photosync.app.config_wizard import run_config_wizard
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.fsutil import atomic_write_bytes
from nas_photosync.core.i18n import tr

# 配置模板
PROFILE_CLIENT_SFTP = "client-sftp"
PROFILE_CLIENT_LOCAL = "client-local"
PROFILE_CLIENT_WEBDAV = "client-webdav"
PROFILE_NAS_DOCKER = "nas-docker"

PROFILES = (
    PROFILE_CLIENT_SFTP,
    PROFILE_CLIENT_LOCAL,
    PROFILE_CLIENT_WEBDAV,
    PROFILE_NAS_DOCKER,
)


def _default_config_path() -> Path:
    """返回默认配置路径"""
    return Path.home() / ".config" / "nas-photosync" / "config.yaml"


def _apply_profile(config: Config, profile: str) -> None:
    """
    把模板差异写入配置对象

    Args:
        config: 配置对象
        profile: 模板名称
    """
    if profile == PROFILE_CLIENT_SFTP:
        return
    if profile == PROFILE_CLIENT_LOCAL:
        config.set_raw("destination.backend", "local")
        return
    if profile == PROFILE_CLIENT_WEBDAV:
        config.set_raw("destination.backend", "webdav")
        return

    config.set_raw("destination.backend", "local")
    config.set_raw("destination.local.photos_dir", "/photos")
    config.set_raw("destination.local.ledger_dir", "/ledger")
    config.set_raw("source.scan_roots", ["/cards"])
    config.set_raw("source.discovery", "fs")
    config.set_raw("source.eject", "never")
    config.set_raw("source.watch.loop", True)
    config.set_raw("state.dir", "/state")
    config.set_raw("cache.dir", "/cache")
    config.set_raw("logging.file", "")
    config.set_raw("feedback.sound.mode", "off")
    config.set_raw("feedback.notifications.mode", "off")


def _interactive_terminal() -> bool:
    """
    判断当前终端是否可以运行交互式向导

    Returns:
        ``True`` 表示标准输入与标准输出都是交互式 TTY
    """
    return bool(sys.stdin.isatty() and sys.stdout.isatty())


def _report_config_error(error: ConfigLoadError) -> int:
    """
    把配置加载错误以本地化消息输出到 stderr

    Args:
        error: 配置加载异常

    Returns:
        固定返回退出码 2
    """
    print(
        tr("Error: %(error)s", error=escape_control_characters(str(error))),
        file=sys.stderr,
    )
    return 2


def cmd_config_init(args: argparse.Namespace) -> int:
    """生成 v2 配置模板；带 ``--interactive`` 时运行交互式向导"""
    path = Path(args.config or _default_config_path()).expanduser()
    display_path = escape_control_characters(str(path))
    if getattr(args, "interactive", False):
        if not _interactive_terminal():
            print(
                tr(
                    "Interactive configuration requires an interactive terminal; "
                    "use nasphotosync config init --profile <name> in "
                    "non-interactive environments."
                )
            )
            return 2
        return run_config_wizard(path, profile=getattr(args, "profile", None))
    if path.exists() and not args.force:
        print(
            tr(
                "Config already exists: %(path)s; use --force to overwrite",
                path=display_path,
            )
        )
        return 2

    # 不预先删除旧配置：Config.save 先写同目录临时文件并 fsync，成功后再
    # 原子替换；磁盘满/权限失败时保留原有配置。
    try:
        config = Config(str(path))
    except ConfigLoadError as exc:
        return _report_config_error(exc)
    _apply_profile(config, args.profile)
    config.save()
    profile = escape_control_characters(str(args.profile))
    print(
        tr(
            "Created config: %(path)s (profile: %(profile)s)",
            path=display_path,
            profile=profile,
        )
    )
    return 0


def cmd_config_migrate(args: argparse.Namespace) -> int:
    """把旧版配置迁移为 v2，并保留备份"""
    path = Path(args.config or _default_config_path()).expanduser()
    display_path = escape_control_characters(str(path))
    if not path.exists():
        print(tr("Config not found: %(path)s", path=display_path))
        return 2

    try:
        loaded = read_config_file(path)
    except ConfigLoadError as exc:
        return _report_config_error(exc)
    if not isinstance(loaded, dict):
        print(tr("Config is not a mapping: %(path)s", path=display_path))
        return 2

    legacy = (
        bool(LEGACY_ONLY_CONFIG_KEYS.intersection(loaded))
        or loaded.get("config_version") != 2
        or bool(deprecated_config_keys(loaded))
    )
    if not legacy:
        print(tr("Config is already v2: %(path)s", path=display_path))
        return 0

    if args.dry_run:
        print(tr("Would migrate config: %(path)s", path=display_path))
        return 0

    backup = path.with_suffix(path.suffix + ".bak")
    # 备份同样采用 0600 原子写入，避免预置符号链接或宽松权限泄露配置。
    atomic_write_bytes(backup, path.read_bytes(), mode=0o600)
    try:
        config = Config(str(path))
    except ConfigLoadError as exc:
        return _report_config_error(exc)
    config.save()
    print(
        tr(
            "Migrated config: %(path)s (backup: %(backup)s)",
            path=display_path,
            backup=escape_control_characters(str(backup)),
        )
    )
    return 0
