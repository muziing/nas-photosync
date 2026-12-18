"""
在线 dry-run 只读语义测试

覆盖 ``sync --dry-run`` 跳过 outbox 推送、以只读方式拉取账本，以及失败时
提示本地 ``preview`` 命令。
"""

from __future__ import annotations

import logging
from pathlib import Path

from nas_photosync.core.results import SyncStatus
from nas_photosync.sync.pipeline import SyncRequest
from tests.sync.factories import make_pipeline


def test_prepare_ledger_dry_run_skips_outbox_and_reads_only():
    """dry-run 不 flush outbox，且 pull 使用 read_only=True"""
    pipeline = make_pipeline()
    pipeline._request = SyncRequest(dry_run=True)
    pipeline._store = make_pipeline().deps.store_factory.return_value
    pipeline._ledger = make_pipeline().deps.ledger_factory.return_value
    pipeline._store.processed_hashes.return_value = set()
    pipeline._store.processed_metadata.return_value = []
    pipeline.deps.backend.check_known_host.return_value = True
    pipeline._ledger.pull.return_value = 0
    pipeline._ledger.known_host_ids.return_value = {"host-1"}

    result = pipeline._prepare_ledger()

    assert result is None
    pipeline._ledger.flush_outbox.assert_not_called()
    pipeline._ledger.pull.assert_called_once_with(read_only=True)


def test_prepare_ledger_dry_run_host_key_missing_hints_preview(caplog):
    """dry-run 缺少主机密钥时提示可使用 preview"""
    pipeline = make_pipeline()
    pipeline._request = SyncRequest(dry_run=True)
    pipeline._store = make_pipeline().deps.store_factory.return_value
    pipeline._ledger = make_pipeline().deps.ledger_factory.return_value
    pipeline._detected_mount = Path("/media/card")
    pipeline.deps.backend.check_known_host.return_value = False

    with caplog.at_level(logging.INFO):
        result = pipeline._prepare_ledger()

    assert result is not None
    assert result.status is SyncStatus.HOST_KEY_MISSING
    assert "nasphotosync preview" in caplog.text


def test_prepare_ledger_dry_run_pull_failure_hints_preview(caplog):
    """dry-run 拉取账本失败时提示可使用 preview"""
    pipeline = make_pipeline()
    pipeline._request = SyncRequest(dry_run=True)
    pipeline._store = make_pipeline().deps.store_factory.return_value
    pipeline._ledger = make_pipeline().deps.ledger_factory.return_value
    pipeline._detected_mount = Path("/media/card")
    pipeline.deps.backend.check_known_host.return_value = True
    pipeline._ledger.pull.side_effect = RuntimeError("offline")

    with caplog.at_level(logging.INFO):
        result = pipeline._prepare_ledger()

    assert result is not None
    assert result.status is SyncStatus.NAS_UNREACHABLE
    assert "nasphotosync preview" in caplog.text


def test_prepare_ledger_normal_run_pushes_outbox():
    """非 dry-run 正常推送 outbox 并使用普通 pull"""
    pipeline = make_pipeline()
    pipeline._request = SyncRequest(dry_run=False)
    pipeline._store = make_pipeline().deps.store_factory.return_value
    pipeline._ledger = make_pipeline().deps.ledger_factory.return_value
    pipeline._store.processed_hashes.return_value = set()
    pipeline._store.processed_metadata.return_value = []
    pipeline.deps.backend.check_known_host.return_value = True
    pipeline._ledger.flush_outbox.return_value = 1
    pipeline._ledger.pull.return_value = 0
    pipeline._ledger.known_host_ids.return_value = {"host-1"}

    assert pipeline._prepare_ledger() is None
    pipeline._ledger.flush_outbox.assert_called_once_with()
    pipeline._ledger.pull.assert_called_once_with(read_only=False)
