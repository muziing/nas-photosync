"""
运行时组件构建

把配置转换为账本、缓存、远程后端和上传器实例，供 CLI 和主流程复用。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from snapsync.app.config import Config
from snapsync.ledger.client import (
    LedgerClient,
    LedgerPaths,
    load_or_create_host_id,
)
from snapsync.remote import SSHBackend, SSHConfig
from snapsync.remote.uploader import NASUploader
from snapsync.storage.ledger_store import LedgerStore


@dataclass
class Runtime:
    """一组运行时组件"""

    config: Config
    store: LedgerStore
    ssh_config: SSHConfig
    backend: SSHBackend
    paths: LedgerPaths
    ledger: LedgerClient
    uploader: NASUploader
    host_id: str

    def close(self) -> None:
        """释放资源"""
        self.store.close()

    def __enter__(self) -> Runtime:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


def build_runtime(config: Config) -> Runtime:
    """
    根据配置构建运行时组件

    Args:
        config: 配置对象

    Returns:
        Runtime
    """
    nas_config = config.nas
    ledger_config = config.ledger

    local_dir = Path(ledger_config["local_dir"]).expanduser()
    outbox_dir = Path(ledger_config["outbox_dir"]).expanduser()
    host_id = load_or_create_host_id(
        local_dir,
        str(ledger_config.get("host_id", "")),
    )

    ssh_config = SSHConfig(
        host=str(nas_config["host"]),
        port=int(nas_config["port"]),
        username=str(nas_config["username"]),
        key_path=str(nas_config["key_path"]),
        known_hosts=str(nas_config.get("known_hosts", "~/.ssh/known_hosts")),
        strict_host_key_checking=bool(nas_config.get("strict_host_key_checking", True)),
        batch_mode=bool(nas_config.get("batch_mode", True)),
    )
    backend = SSHBackend(ssh_config)
    paths = LedgerPaths(
        remote_root=str(ledger_config["remote_path"]),
        local_root=local_dir,
        outbox_dir=outbox_dir,
        host_id=host_id,
        verify_segments=bool(ledger_config.get("verify_segments", True)),
        segment_max_events=int(ledger_config.get("segment_max_events", 500)),
    )
    store = LedgerStore(config.database["path"])
    ledger = LedgerClient(backend, paths, store)

    uploader = NASUploader(
        host=ssh_config.host,
        port=ssh_config.port,
        username=ssh_config.username,
        key_path=ssh_config.key_path,
        remote_path=str(nas_config["remote_path"]),
        known_hosts=ssh_config.known_hosts,
        strict_host_key_checking=ssh_config.strict_host_key_checking,
        batch_mode=ssh_config.batch_mode,
    )

    return Runtime(
        config=config,
        store=store,
        ssh_config=ssh_config,
        backend=backend,
        paths=paths,
        ledger=ledger,
        uploader=uploader,
        host_id=host_id,
    )
