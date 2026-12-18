"""
账本只读拉取测试

验证普通 ``pull(read_only=True)`` 不创建远端账本目录。
"""

from __future__ import annotations

from unittest.mock import MagicMock

from nas_photosync.ledger.client import LedgerClient, LedgerPaths
from nas_photosync.storage.ledger_store import LedgerStore


def test_pull_read_only_skips_ensure_dir(tmp_path):
    """read_only=True 时只读列目录，不调用 ensure_dir"""
    backend = MagicMock()
    backend.list_files.return_value = []
    paths = LedgerPaths(
        remote_root="/ledger",
        local_root=tmp_path / "local",
        outbox_dir=tmp_path / "outbox",
        host_id="host-1",
    )
    store = LedgerStore(tmp_path / "cache.db")
    client = LedgerClient(backend, paths, store)
    try:
        assert client.pull(read_only=True) == 0
        backend.ensure_dir.assert_not_called()

        assert client.pull(read_only=False) == 0
        backend.ensure_dir.assert_called_once_with("/ledger")
    finally:
        store.close()
