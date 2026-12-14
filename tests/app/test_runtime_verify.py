"""
``verify-card`` 运行时会话测试
"""

from __future__ import annotations

from unittest.mock import MagicMock

from nas_photosync.app.runtime import CardVerifySession


def test_session_closes_manifest_and_store() -> None:
    """有清单时关闭清单和缓存"""
    manifest = MagicMock()
    store = MagicMock()
    with CardVerifySession(
        verifier=MagicMock(), store=store, manifest=manifest
    ) as verifier:
        assert verifier is not None
    manifest.close.assert_called_once()
    store.close.assert_called_once()


def test_session_without_manifest() -> None:
    """full 模式没有清单时只关闭缓存"""
    store = MagicMock()
    with CardVerifySession(verifier=MagicMock(), store=store, manifest=None):
        pass
    store.close.assert_called_once()
