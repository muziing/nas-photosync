"""
默认配置

集中定义配置默认值，按 ``source`` / ``destination`` / ``transfer`` /
``state`` / ``cache`` / ``feedback`` 等领域分组。
"""

from __future__ import annotations

from typing import Any


def default_config() -> dict[str, Any]:
    """返回默认配置"""
    return {
        "config_version": 2,
        "source": {
            "mount_point": "",
            "scan_roots": [],
            "discovery": "auto",
            "policy": "balanced",
            "eject": "auto",
            "card_id": "auto",
            "watch": {
                "poll_interval_sec": 1.0,
                "settle_sec": 2.0,
                "timeout_sec": 0,
                "loop": False,
                "loop_interval_sec": 10.0,
                "removed_settle_sec": 5.0,
            },
        },
        "destination": {
            "backend": "sftp",
            "photos_root": "/volume1/Photos",
            "ledger_root": "/volume1/.nas-photosync/ledger",
            "local": {
                "photos_dir": "",
                "ledger_dir": "",
            },
            "sftp": {
                "host": "YOUR_NAS_HOST",
                "port": 22,
                "username": "YOUR_NAS_USER",
                "key_path": "~/.ssh/id_ed25519",
                "known_hosts": "~/.ssh/known_hosts",
                "strict_host_key_checking": True,
                "batch_mode": True,
            },
            "webdav": {
                "url": "",
                "username": "",
                "password_file": "",
                "verify_tls": True,
                "ca_file": "",
                "tls_server_name": "",
                "allow_insecure_http": False,
                "auth": "auto",
                "case_sensitive": True,
                "use_env_proxy": False,
            },
            "smb": {
                "server": "",
                "share": "",
                "username": "",
                "password_file": "",
                "domain": "",
            },
            "ftp": {
                "host": "",
                "port": 21,
                "username": "",
                "password_file": "",
                "tls": True,
            },
        },
        "photos": {
            "layout": "flat",
        },
        "media": {
            "include_videos": True,
        },
        "ledger": {
            "host_id": "",
            "verify_segments": True,
            "segment_max_events": 500,
        },
        "transfer": {
            "strategy": "auto",
            "verify": {
                "mode": "size",
                "sample_percent": 10,
            },
            "timeout": {
                "mode": "auto",
                "base_sec": 300,
                "min_speed_mib_s": 2.0,
                "max_sec": 21600,
            },
            "temp": {
                "max_age_hours": 72,
            },
            "remote_fsync": "auto",
            "require_atomic_rename": True,
        },
        "state": {
            "dir": "~/.local/share/nas-photosync",
            "database": "",
            "manifest": "",
            "ledger_dir": "",
            "outbox_dir": "",
            "journal_dir": "",
            "lock_path": "",
        },
        "cache": {
            "dir": "~/.cache/nas-photosync",
            "max_size_gb": 20,
            "min_free_gb": 5,
            "retention_days": 7,
            "cleanup_on_success": True,
        },
        "fast_skip": {
            "known": "auto",
            "verify_sample": 50,
            "full_hash_interval_days": 0,
        },
        "audit": {
            "hash_mode": "auto",
            "nice": 19,
            "ionice_class": 3,
        },
        "logging": {
            "level": "INFO",
            "file": "~/.local/share/nas-photosync/logs/nasphotosync.log",
            "max_size_mb": 10,
            "backup_count": 5,
        },
        "feedback": {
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
        },
        "hooks": {
            "commands": [],
        },
        "timezone": "Asia/Shanghai",
        "language": "auto",
    }
