"""
配置管理命令

提供 ``config init`` 与 ``config migrate``，用于生成 v2 配置和迁移旧文件。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

from nas_photosync.app.config import (
    LEGACY_ONLY_CONFIG_KEYS,
    Config,
    deprecated_config_keys,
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
        config._config["destination"].update({"backend": "local"})
        return
    if profile == PROFILE_CLIENT_WEBDAV:
        config._config["destination"].update({"backend": "webdav"})
        return

    config._config["destination"].update(
        {
            "backend": "local",
            "local": {"photos_dir": "/photos", "ledger_dir": "/ledger"},
        }
    )
    config._config["source"].update(
        {
            "scan_roots": ["/cards"],
            "discovery": "fs",
            "eject": "never",
        }
    )
    config._config["source"]["watch"].update({"loop": True})
    config._config["state"]["dir"] = "/state"
    config._config["cache"]["dir"] = "/cache"
    config._config["logging"]["file"] = ""
    config._config["feedback"]["sound"]["mode"] = "off"
    config._config["feedback"]["notifications"]["mode"] = "off"


def _interactive_terminal() -> bool:
    """
    判断当前终端是否可以运行交互式向导

    Returns:
        ``True`` 表示标准输入与标准输出都是交互式 TTY
    """
    return bool(sys.stdin.isatty() and sys.stdout.isatty())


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
        print(f"Config already exists: {display_path}; use --force to overwrite")
        return 2

    # 不预先删除旧配置：Config.save 先写同目录临时文件并 fsync，成功后再
    # 原子替换；磁盘满/权限失败时保留原有配置。
    config = Config(str(path))
    _apply_profile(config, args.profile)
    config.save()
    profile = escape_control_characters(str(args.profile))
    print(f"Created config: {display_path} (profile: {profile})")
    return 0


def cmd_config_migrate(args: argparse.Namespace) -> int:
    """把旧版配置迁移为 v2，并保留备份"""
    path = Path(args.config or _default_config_path()).expanduser()
    display_path = escape_control_characters(str(path))
    if not path.exists():
        print(f"Config not found: {display_path}")
        return 2

    with open(path, encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle)
    if not isinstance(loaded, dict):
        print(f"Config is not a mapping: {display_path}")
        return 2

    legacy = (
        bool(LEGACY_ONLY_CONFIG_KEYS.intersection(loaded))
        or loaded.get("config_version") != 2
        or bool(deprecated_config_keys(loaded))
    )
    if not legacy:
        print(f"Config is already v2: {display_path}")
        return 0

    if args.dry_run:
        print(f"Would migrate config: {display_path}")
        return 0

    backup = path.with_suffix(path.suffix + ".bak")
    # 备份同样采用 0600 原子写入，避免预置符号链接或宽松权限泄露配置。
    atomic_write_bytes(backup, path.read_bytes(), mode=0o600)
    config = Config(str(path))
    config.save()
    print(
        f"Migrated config: {display_path} "
        f"(backup: {escape_control_characters(str(backup))})"
    )
    return 0
