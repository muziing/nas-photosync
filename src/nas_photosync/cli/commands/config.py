"""
配置管理命令

提供 ``config init`` 与 ``config migrate``，用于生成 v2 配置和迁移旧文件。
"""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from nas_photosync.app.config import (
    LEGACY_ONLY_CONFIG_KEYS,
    Config,
    deprecated_config_keys,
)
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.fsutil import atomic_write_bytes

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
        photos_dir = str(Path.home() / "nas" / "photos")
        ledger_dir = str(Path.home() / "nas" / "ledger")
        config._config["destination"].update(
            {
                "backend": "local",
                "local": {
                    "photos_dir": photos_dir,
                    "ledger_dir": ledger_dir,
                },
            }
        )
        return
    if profile == PROFILE_CLIENT_WEBDAV:
        config._config["destination"].update(
            {
                "backend": "webdav",
                "photos_root": "/Photos",
                "ledger_root": "/.nas-photosync/ledger",
                "webdav": {
                    "url": "https://YOUR_NAS_HOST:5006",
                    "username": "YOUR_NAS_USER",
                    "password_file": "~/.config/nas-photosync/webdav.pass",
                    "verify_tls": True,
                    "ca_file": "",
                    "tls_server_name": "",
                    "allow_insecure_http": False,
                    "auth": "auto",
                    "case_sensitive": True,
                    "use_env_proxy": False,
                },
            }
        )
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


def cmd_config_init(args: argparse.Namespace) -> int:
    """生成 v2 配置模板"""
    path = Path(args.config or _default_config_path()).expanduser()
    display_path = escape_control_characters(str(path))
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
