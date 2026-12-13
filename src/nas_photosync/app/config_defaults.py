"""
默认配置

集中定义配置默认值，便于按配置域独立维护。
"""

from __future__ import annotations

from typing import Any


def default_config() -> dict[str, Any]:
    """返回默认配置"""
    return {
        "nas": {
            "host": "YOUR_NAS_HOST",
            "port": 22,
            "username": "YOUR_NAS_USER",
            "key_path": "~/.ssh/id_ed25519",
            "known_hosts": "~/.ssh/known_hosts",
            "strict_host_key_checking": True,
            "batch_mode": True,
        },
        "photos": {
            "root": "/volume1/Photos",
            "layout": "flat",
        },
        "ledger": {
            "remote_path": "/volume1/.nas-photosync/ledger",
            "local_dir": "~/.local/share/nas-photosync/ledger",
            "outbox_dir": "~/.local/share/nas-photosync/outbox",
            "host_id": "",
            "verify_segments": True,
            "segment_max_events": 500,
        },
        "storage": {
            "eject_after_sync": "auto",
        },
        "database": {
            "path": "~/.local/share/nas-photosync/cache.db",
            "manifest_path": "",
        },
        "logging": {
            "level": "INFO",
            "file": "~/.local/share/nas-photosync/logs/nasphotosync.log",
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
        "language": "auto",
        "upload": {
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
        },
        "fast_skip": {
            "known": "auto",
            "verify_sample": 50,
            "full_hash_interval_days": 0,
        },
        "performance": {
            "use_local_cache": True,
            "cache_dir": "~/.cache/nas-photosync",
            "max_cache_size_gb": 20,
            "cache_min_free_gb": 5,
            "cache_retention_days": 7,
            "parallel_uploads": 4,
            "cleanup_on_success": True,
        },
        "audit": {
            "nice": 19,
            "ionice_class": 3,
        },
    }
