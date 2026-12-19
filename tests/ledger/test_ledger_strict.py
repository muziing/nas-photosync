"""
账本严格只读拉取测试

覆盖 ``LedgerClient.pull(strict=True, read_only=True)`` 的完整性要求：
远端根缺失、空账本、校验失败、无效 JSON 以及不创建远端目录。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from nas_photosync.core.events import EVENT_IGNORED, LedgerEvent
from nas_photosync.ledger.client import LedgerClient, LedgerPaths, LedgerPullError
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.target.local import LocalBackend


def _write_exact(path, text: str) -> None:
    """按 UTF-8 精确字节写入，避免 Windows 文本模式转换换行"""
    path.write_bytes(text.encode("utf-8"))


HASH = "a" * 64


def _event() -> LedgerEvent:
    """构造一个最小的合法账本事件"""
    return LedgerEvent(
        event=EVENT_IGNORED,
        hash=HASH,
        rev=1,
        host="host",
        ts="2026-12-01T00:00:00Z",
        size=1,
        src="ignored.jpg",
    )


def _sha256(text: str) -> str:
    """计算文本 SHA-256"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.fixture
def ledger_paths(tmp_path: Path) -> LedgerPaths:
    """构造隔离的账本路径"""
    return LedgerPaths(
        remote_root="/ledger",
        local_root=tmp_path / "mirror",
        outbox_dir=tmp_path / "outbox",
        host_id="host",
        verify_segments=True,
    )


@pytest.fixture
def backend(tmp_path: Path) -> LocalBackend:
    """构造本地目标后端"""
    return LocalBackend(tmp_path / "nas")


@pytest.fixture
def store(tmp_path: Path) -> LedgerStore:
    """构造临时账本缓存"""
    return LedgerStore(tmp_path / "cache.db")


def _write_segment(
    backend: LocalBackend,
    content: str,
    *,
    checksum: str | None = None,
    relative: str = "host/seg.jsonl",
) -> None:
    """写入远端段和可选的校验边车"""
    path = backend.root / "ledger" / relative  # type: ignore[operator]
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_exact(path, content)
    if checksum is not None:
        _write_exact(path.with_name(path.name + ".sha256"), checksum + "\n")


def test_strict_pull_applies_verified_segment(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """校验通过后应用远端段"""
    content = _event().to_json() + "\n"
    _write_segment(backend, content, checksum=_sha256(content))
    client = LedgerClient(backend, ledger_paths, store)

    applied = client.pull(strict=True, read_only=True)

    assert applied == 1
    assert store.get_photo(HASH) is not None
    assert (ledger_paths.local_root / "host" / "seg.jsonl").is_file()


def test_strict_pull_missing_remote_root_is_empty(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """远端根和本地镜像都为空时按空账本处理，且不创建远端目录"""
    client = LedgerClient(backend, ledger_paths, store)

    assert client.pull(strict=True, read_only=True) == 0
    assert not (backend.root / "ledger").exists()  # type: ignore[operator]


def test_strict_pull_missing_remote_root_with_local_mirror(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """远端根缺失但本地有段时拒绝给出结论"""
    local_segment = ledger_paths.local_root / "host" / "seg.jsonl"
    local_segment.parent.mkdir(parents=True)
    _write_exact(local_segment, _event().to_json() + "\n")
    client = LedgerClient(backend, ledger_paths, store)

    with pytest.raises(LedgerPullError, match="missing"):
        client.pull(strict=True, read_only=True)


def test_strict_pull_empty_remote_with_local_mirror(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """远端账本为空但本地有段时拒绝给出结论"""
    (backend.root / "ledger").mkdir(parents=True)  # type: ignore[operator]
    local_segment = ledger_paths.local_root / "host" / "seg.jsonl"
    local_segment.parent.mkdir(parents=True)
    _write_exact(local_segment, _event().to_json() + "\n")
    client = LedgerClient(backend, ledger_paths, store)

    with pytest.raises(LedgerPullError, match="empty"):
        client.pull(strict=True, read_only=True)


def test_strict_pull_rejects_bad_checksum(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """校验边车不一致时失败"""
    content = _event().to_json() + "\n"
    _write_segment(backend, content, checksum="b" * 64)
    client = LedgerClient(backend, ledger_paths, store)

    with pytest.raises(LedgerPullError, match="checksum"):
        client.pull(strict=True, read_only=True)


def test_strict_pull_rejects_missing_checksum(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """启用段校验但缺少边车时失败"""
    content = _event().to_json() + "\n"
    _write_segment(backend, content)
    client = LedgerClient(backend, ledger_paths, store)

    with pytest.raises(LedgerPullError, match="checksum"):
        client.pull(strict=True, read_only=True)


def test_strict_pull_ignores_disabled_segment_checksum(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """严格模式忽略 verify_segments=false：缺少边车仍然失败并告警"""
    content = _event().to_json() + "\n"
    _write_segment(backend, content)
    paths = LedgerPaths(
        remote_root=ledger_paths.remote_root,
        local_root=ledger_paths.local_root,
        outbox_dir=ledger_paths.outbox_dir,
        host_id=ledger_paths.host_id,
        verify_segments=False,
    )
    client = LedgerClient(backend, paths, store)

    with caplog.at_level("WARNING"):
        with pytest.raises(LedgerPullError, match="checksum"):
            client.pull(strict=True, read_only=True)
    assert "ignored in strict mode" in caplog.text
    assert store.count() == 0


def test_strict_pull_checksum_succeeds_when_config_disabled(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """严格模式在 verify_segments=false 时仍按有效边车校验通过"""
    content = _event().to_json() + "\n"
    _write_segment(backend, content, checksum=_sha256(content))
    paths = LedgerPaths(
        remote_root=ledger_paths.remote_root,
        local_root=ledger_paths.local_root,
        outbox_dir=ledger_paths.outbox_dir,
        host_id=ledger_paths.host_id,
        verify_segments=False,
    )
    client = LedgerClient(backend, paths, store)

    assert client.pull(strict=True, read_only=True) == 1
    assert store.get_photo(HASH) is not None


def test_strict_pull_rejects_invalid_json(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """严格模式遇到无效 JSON 行时失败"""
    content = "not-json\n"
    _write_segment(backend, content, checksum=_sha256(content))
    client = LedgerClient(backend, ledger_paths, store)

    with pytest.raises(LedgerPullError, match="invalid"):
        client.pull(strict=True, read_only=True)


def test_strict_pull_read_error(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """读取远端段失败时抛出 LedgerPullError"""
    content = _event().to_json() + "\n"
    _write_segment(backend, content, checksum=_sha256(content))
    client = LedgerClient(backend, ledger_paths, store)
    monkeypatch.setattr(
        backend,
        "read_text",
        lambda _path: (_ for _ in ()).throw(OSError("down")),
    )

    with pytest.raises(LedgerPullError, match="read"):
        client.pull(strict=True, read_only=True)


def test_strict_pull_list_error(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """列举远端段失败时抛出 LedgerPullError"""
    (backend.root / "ledger").mkdir(parents=True)  # type: ignore[operator]
    client = LedgerClient(backend, ledger_paths, store)
    monkeypatch.setattr(
        backend,
        "list_files",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("down")),
    )

    with pytest.raises(LedgerPullError, match="list"):
        client.pull(strict=True, read_only=True)


def test_strict_pull_can_create_remote_root(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """非只读严格拉取允许确保远端根存在"""
    content = _event().to_json() + "\n"
    _write_segment(backend, content, checksum=_sha256(content))
    client = LedgerClient(backend, ledger_paths, store)

    assert client.pull(strict=True, read_only=False) == 1


def test_strict_pull_rejects_local_extra_segment(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """本地镜像存在远端没有的段时拒绝给出结论"""
    content = _event().to_json() + "\n"
    _write_segment(backend, content, checksum=_sha256(content))
    extra = ledger_paths.local_root / "host" / "extra.jsonl"
    extra.parent.mkdir(parents=True)
    _write_exact(extra, content)
    client = LedgerClient(backend, ledger_paths, store)

    with pytest.raises(LedgerPullError, match="not present"):
        client.pull(strict=True, read_only=True)
