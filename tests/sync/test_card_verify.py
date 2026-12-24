"""``verify-card`` 核验内核测试

使用临时卡片目录、SQLite 账本缓存、本地目标后端和清单替身覆盖 full/quick/
offline、账本状态、远端位置、侧车、超范围媒体和失败路径。"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.media.hashing as hashing_module
from nas_photosync.core.events import (
    EVENT_FORGOTTEN,
    EVENT_IGNORED,
    EVENT_UPLOADED,
    LedgerEvent,
)
from nas_photosync.core.filenames import InvalidHostIdError
from nas_photosync.core.photo import PhotoFile
from nas_photosync.core.verify import FileState, VerifyMode, VerifyVerdict
from nas_photosync.ledger.client import LedgerPullError
from nas_photosync.media.scanner import PhotoScanner
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.storage.manifest import CardRecord, ManifestEntry, ManifestStore
from nas_photosync.sync.card_verify import CardVerifier, _hash_photo, _media_counts
from nas_photosync.target.contracts import RemoteFile
from nas_photosync.target.local import LocalBackend


def test_card_verifier_rejects_invalid_host_id(tmp_path: Path) -> None:
    """CardVerifier 初始化时校验 host_id，拒绝路径穿越"""
    with pytest.raises(InvalidHostIdError):
        CardVerifier(
            scanner=MagicMock(),
            store=MagicMock(),
            backend=MagicMock(),
            ledger=None,
            manifest=None,
            photo_root="/photos",
            videos_enabled=True,
            outbox_dir=tmp_path,
            host_id="../evil",
            case_sensitive=True,
        )


@dataclass
class Env:
    """核验测试环境"""

    card_root: Path
    remote_root: Path
    store: LedgerStore
    verifier: CardVerifier
    manifest: ManifestStore | None
    identity: CardIdentity
    ledger: MagicMock | None


@contextmanager
def make_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    offline: bool = False,
    manifest: ManifestStore | None = None,
    outbox_pending: bool = False,
    card_reliable: bool = True,
    videos_enabled: bool = True,
    verified_ttl_days: int = 0,
) -> Iterator[Env]:
    """构造隔离的核验环境"""
    card_root = tmp_path / "card"
    dcf = card_root / "DCIM" / "100TEST"
    dcf.mkdir(parents=True)
    (dcf / "IMG_0001.JPG").write_bytes(b"photo-one")

    nas_root = tmp_path / "nas"
    remote_root = nas_root / "photos"
    remote_root.mkdir(parents=True)

    store = LedgerStore(tmp_path / "cache.db")
    identity = CardIdentity(
        card_id="card-1",
        source="linux_uuid",
        reliable=card_reliable,
        total_bytes=1024,
    )
    monkeypatch.setattr(
        "nas_photosync.sync.card_verify.identify_card",
        lambda _path: identity,
    )

    outbox = tmp_path / "outbox"
    if outbox_pending:
        host_outbox = outbox / "host"
        host_outbox.mkdir(parents=True)
        (host_outbox / "pending.jsonl").write_text("{}\n", encoding="utf-8")

    ledger = None
    if not offline:
        ledger = MagicMock()
        ledger.pull.return_value = 0

    backend = LocalBackend(nas_root)
    verifier = CardVerifier(
        scanner=PhotoScanner(include_videos=True),
        store=store,
        backend=backend,
        ledger=ledger,
        manifest=manifest,
        photo_root="/photos",
        videos_enabled=videos_enabled,
        outbox_dir=outbox,
        host_id="host",
        case_sensitive=True,
        verified_ttl_days=verified_ttl_days,
    )
    env = Env(
        card_root=card_root,
        remote_root=remote_root,
        store=store,
        verifier=verifier,
        manifest=manifest,
        identity=identity,
        ledger=ledger,
    )
    try:
        yield env
    finally:
        if env.manifest is not None:
            env.manifest.close()
        store.close()


def _event(
    event: str,
    content_hash: str,
    *,
    name: str | None = None,
    size: int | None = None,
) -> LedgerEvent:
    """构造测试账本事件"""
    return LedgerEvent(
        event=event,
        hash=content_hash,
        rev=1,
        host="host",
        ts="2026-12-01T00:00:00Z",
        name=name,
        size=size,
        src="IMG_0001.JPG",
        captured_local="2026-12-01T12:00:00" if name else None,
        captured_at_utc="2026-12-01T04:00:00Z" if name else None,
        utc_offset_minutes=480 if name else None,
        time_source="exif" if name else None,
        offset_source="exif_offset" if name else None,
    )


def add_uploaded(
    env: Env,
    *,
    nas_name: str = "2026-01/IMG_0001.JPG",
    remote: bool = True,
    remote_bytes: bytes | None = None,
    size_override: int | None = None,
) -> str:
    """为卡上的 IMG_0001.JPG 写入 uploaded 事件和远端文件"""
    source = env.card_root / "DCIM" / "100TEST" / "IMG_0001.JPG"
    content = source.read_bytes()
    content_hash = hashlib.sha256(content).hexdigest()
    env.store.apply_events(
        [
            _event(
                EVENT_UPLOADED,
                content_hash,
                name=nas_name,
                size=size_override if size_override is not None else len(content),
            )
        ]
    )
    if remote:
        destination = env.remote_root / nas_name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(remote_bytes if remote_bytes is not None else content)
    return content_hash


def add_ignored(env: Env) -> str:
    """为卡上的 IMG_0001.JPG 写入 ignored 事件"""
    content = (env.card_root / "DCIM" / "100TEST" / "IMG_0001.JPG").read_bytes()
    content_hash = hashlib.sha256(content).hexdigest()
    env.store.apply_events([_event(EVENT_IGNORED, content_hash, size=len(content))])
    return content_hash


def add_forgotten(env: Env) -> str:
    """为卡上的 IMG_0001.JPG 写入 forgotten 事件"""
    content = (env.card_root / "DCIM" / "100TEST" / "IMG_0001.JPG").read_bytes()
    content_hash = hashlib.sha256(content).hexdigest()
    env.store.apply_events([_event(EVENT_FORGOTTEN, content_hash)])
    return content_hash


def make_manifest(tmp_path: Path, env: Env, *, verified: bool = True) -> ManifestStore:
    """为当前卡片创建清单记录"""
    manifest = ManifestStore(tmp_path / "manifest.db")
    manifest.upsert_card(
        CardRecord(
            card_id="card-1",
            identity_source="linux_uuid",
            reliable=True,
            label=None,
            total_bytes=1024,
            initialized=True,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
    )
    source = env.card_root / "DCIM" / "100TEST" / "IMG_0001.JPG"
    stat = source.stat()
    manifest.upsert_entry(
        ManifestEntry(
            card_id="card-1",
            relpath="DCIM/100TEST/IMG_0001.JPG",
            size=stat.st_size,
            mtime_ns=stat.st_mtime_ns,
            content_hash=hashlib.sha256(source.read_bytes()).hexdigest(),
            source="full_hash",
            verified_ts="2026-12-01T00:00:00Z" if verified else None,
            first_seen_ts="2026-12-01T00:00:00Z",
            last_seen_ts="2026-12-01T00:00:00Z",
        )
    )
    return manifest


def verify(
    env: Env,
    *,
    mode: VerifyMode = VerifyMode.FULL,
    offline: bool = False,
    strict_ignored: bool = False,
):
    """调用核验器"""
    return env.verifier.verify(
        env.card_root,
        env.identity,
        mode=mode,
        offline=offline,
        strict_ignored=strict_ignored,
    )


class TestFullMode:
    """full 模式"""

    def test_safe(self, tmp_path, monkeypatch):
        """已上传且远端存在时返回 safe"""
        with make_env(tmp_path, monkeypatch) as env:
            add_uploaded(env)
            result = verify(env)

        assert result.verdict is VerifyVerdict.SAFE
        assert result.counts.backed_up == 1
        assert result.remote_checked is True
        assert result.remote.present == 1
        assert result.issues == ()
        assert "remote_content_not_hashed" in result.warnings

    def test_not_uploaded(self, tmp_path, monkeypatch):
        """哈希不在账本中时返回 not_safe"""
        with make_env(tmp_path, monkeypatch) as env:
            result = verify(env)

        assert result.verdict is VerifyVerdict.NOT_SAFE
        assert result.counts.not_uploaded == 1
        assert result.issues[0].state is FileState.NOT_UPLOADED

    def test_forgotten(self, tmp_path, monkeypatch):
        """forgotten 状态阻止 safe"""
        with make_env(tmp_path, monkeypatch) as env:
            add_forgotten(env)
            result = verify(env)

        assert result.verdict is VerifyVerdict.NOT_SAFE
        assert result.counts.forgotten == 1

    def test_missing_on_nas(self, tmp_path, monkeypatch):
        """账本有上传事件但 NAS 文件不存在"""
        with make_env(tmp_path, monkeypatch) as env:
            add_uploaded(env, remote=False)
            result = verify(env)

        assert result.verdict is VerifyVerdict.NOT_SAFE
        assert result.counts.missing_on_nas == 1
        assert result.remote.missing == 1

    def test_remote_size_mismatch(self, tmp_path, monkeypatch):
        """远端文件大小与账本不一致"""
        with make_env(tmp_path, monkeypatch) as env:
            add_uploaded(env, remote_bytes=b"x")
            result = verify(env)

        assert result.verdict is VerifyVerdict.NOT_SAFE
        assert result.counts.remote_size_mismatch == 1
        assert result.remote.size_mismatch == 1

    def test_ignored_default_allows_safe(self, tmp_path, monkeypatch):
        """ignored 默认放行，strict 时阻止"""
        with make_env(tmp_path, monkeypatch) as env:
            add_ignored(env)
            result = verify(env)
            strict = verify(env, strict_ignored=True)

        assert result.verdict is VerifyVerdict.SAFE
        assert result.counts.ignored == 1
        assert strict.verdict is VerifyVerdict.NOT_SAFE

    def test_out_of_scope(self, tmp_path, monkeypatch):
        """DCIM 外的视频阻止 safe"""
        with make_env(tmp_path, monkeypatch) as env:
            private = env.card_root / "PRIVATE" / "M4ROOT" / "CLIP"
            private.mkdir(parents=True)
            (private / "CLIP_0001.MP4").write_bytes(b"video")
            add_uploaded(env)
            result = verify(env)

        assert result.verdict is VerifyVerdict.NOT_SAFE
        assert result.counts.out_of_scope == 1
        assert (
            result.issues[-1].relpath.casefold() == "private/m4root/clip/clip_0001.mp4"
        )

    def test_empty_and_sidecar(self, tmp_path, monkeypatch):
        """空文件和侧车只计数/告警，不阻止 safe"""
        with make_env(tmp_path, monkeypatch) as env:
            dcf = env.card_root / "DCIM" / "100TEST"
            (dcf / "EMPTY.JPG").write_bytes(b"")
            (dcf / "IMG_0001.XML").write_bytes(b"<xml/>")
            add_uploaded(env)
            result = verify(env)

        assert result.verdict is VerifyVerdict.SAFE
        assert result.counts.empty == 1
        assert result.sidecars.total == 1
        assert "empty_media_present" in result.warnings
        assert "sidecars_present" in result.warnings

    def test_unreadable(self, tmp_path, monkeypatch):
        """读取失败返回 incomplete"""
        with make_env(tmp_path, monkeypatch) as env:
            monkeypatch.setattr(
                "nas_photosync.sync.card_verify._hash_photo",
                lambda _photo: (None, "read error: boom"),
            )
            result = verify(env)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert result.counts.unreadable == 1

    def test_changed_during_scan(self, tmp_path, monkeypatch):
        """哈希期间文件变化返回 incomplete"""
        with make_env(tmp_path, monkeypatch) as env:
            monkeypatch.setattr(
                "nas_photosync.sync.card_verify._hash_photo",
                lambda _photo: (None, "file changed during scan"),
            )
            result = verify(env)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert result.counts.changed_during_scan == 1

    def test_source_changed(self, tmp_path, monkeypatch):
        """核验结束时卡片身份变化返回 incomplete"""
        with make_env(tmp_path, monkeypatch) as env:
            add_uploaded(env)
            monkeypatch.setattr(
                "nas_photosync.sync.card_verify.identify_card",
                lambda _path: CardIdentity(
                    card_id="other-card",
                    source="linux_uuid",
                    reliable=True,
                    total_bytes=2048,
                ),
            )
            result = verify(env)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert "source_changed" in result.detail

    def test_outbox_pending(self, tmp_path, monkeypatch):
        """outbox 未推送时返回 incomplete"""
        with make_env(tmp_path, monkeypatch, outbox_pending=True) as env:
            add_uploaded(env)
            result = verify(env)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert result.outbox_pending == 1
        assert "outbox_pending" in result.warnings

    def test_ledger_pull_error(self, tmp_path, monkeypatch):
        """严格拉取失败返回 incomplete"""
        with make_env(tmp_path, monkeypatch) as env:
            assert env.ledger is not None
            env.ledger.pull.side_effect = LedgerPullError("boom")
            result = verify(env)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert "ledger_incomplete" in result.detail

    def test_remote_list_error(self, tmp_path, monkeypatch):
        """NAS 目录列举失败返回 incomplete"""
        with make_env(tmp_path, monkeypatch) as env:
            monkeypatch.setattr(
                env.verifier._backend,
                "list_files",
                MagicMock(side_effect=OSError("down")),
            )
            result = verify(env)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert "nas_unreachable" in result.detail


class TestOfflineMode:
    """offline 模式"""

    def test_present_is_likely_safe(self, tmp_path, monkeypatch):
        """缓存 present=1 时最高 likely_safe"""
        with make_env(tmp_path, monkeypatch, offline=True) as env:
            add_uploaded(env)
            result = verify(env, offline=True)

        assert result.verdict is VerifyVerdict.LIKELY_SAFE
        assert result.remote_checked is False
        assert "offline_presence_not_checked" in result.warnings
        assert "remote_content_not_hashed" not in result.warnings

    def test_unknown_presence(self, tmp_path, monkeypatch):
        """缓存 present=NULL 时 incomplete"""
        with make_env(tmp_path, monkeypatch, offline=True) as env:
            content_hash = add_uploaded(env)
            env.store._conn.execute(
                "UPDATE photos SET present = NULL WHERE hash = ?",
                (content_hash,),
            )
            env.store._conn.commit()
            result = verify(env, offline=True)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert result.counts.presence_unknown == 1


class TestQuickMode:
    """quick 模式"""

    def test_safe_is_likely(self, tmp_path, monkeypatch):
        """已验证清单条目只给出 likely_safe"""
        with make_env(tmp_path, monkeypatch) as env:
            manifest = make_manifest(tmp_path, env)
            env.verifier._manifest = manifest
            env.manifest = manifest
            add_uploaded(env)
            result = verify(env, mode=VerifyMode.QUICK)

        assert result.verdict is VerifyVerdict.LIKELY_SAFE
        assert result.manifest.verified == 1
        assert "quick_mode_not_authoritative" in result.warnings

    def test_same_size_same_mtime_replacement(self, tmp_path, monkeypatch):
        """同大小同 mtime 替换会骗过 quick，但默认 full 模式能发现"""
        with make_env(tmp_path, monkeypatch) as env:
            manifest = make_manifest(tmp_path, env)
            env.verifier._manifest = manifest
            env.manifest = manifest
            add_uploaded(env)
            source = env.card_root / "DCIM" / "100TEST" / "IMG_0001.JPG"
            info = source.stat()
            source.write_bytes(b"photo-two")
            os.utime(source, ns=(info.st_atime_ns, info.st_mtime_ns))
            assert source.stat().st_size == info.st_size
            assert source.stat().st_mtime_ns == info.st_mtime_ns

            quick = verify(env, mode=VerifyMode.QUICK)
            full = verify(env, mode=VerifyMode.FULL)

        assert quick.verdict is VerifyVerdict.LIKELY_SAFE
        assert quick.counts.backed_up == 1
        assert full.verdict is VerifyVerdict.NOT_SAFE
        assert full.counts.not_uploaded == 1

    def test_manifest_missing(self, tmp_path, monkeypatch):
        """quick 没有清单时 incomplete"""
        with make_env(tmp_path, monkeypatch) as env:
            result = verify(env, mode=VerifyMode.QUICK)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert result.counts.unverified == 1
        assert "manifest_missing" in result.warnings

    def test_unverified_entry(self, tmp_path, monkeypatch):
        """未完整校验的清单条目不能信任"""
        with make_env(tmp_path, monkeypatch) as env:
            manifest = make_manifest(tmp_path, env, verified=False)
            env.verifier._manifest = manifest
            env.manifest = manifest
            add_uploaded(env)
            result = verify(env, mode=VerifyMode.QUICK)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert result.manifest.unverified == 1

    def test_unreliable_card(self, tmp_path, monkeypatch):
        """卡片标识不可靠时 quick 不可用"""
        with make_env(tmp_path, monkeypatch, card_reliable=False) as env:
            manifest = make_manifest(tmp_path, env)
            env.verifier._manifest = manifest
            env.manifest = manifest
            result = verify(env, mode=VerifyMode.QUICK)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert "manifest_unreliable" in result.warnings

    def test_future_verified_timestamp_rejected(self, tmp_path, monkeypatch):
        """明显超前当前时间的 verified_ts 在 quick 中按未验证处理"""
        with make_env(tmp_path, monkeypatch) as env:
            manifest = make_manifest(tmp_path, env)
            entry = manifest.get_entry("card-1", "DCIM/100TEST/IMG_0001.JPG")
            assert entry is not None
            manifest.upsert_entry(
                ManifestEntry(
                    card_id="card-1",
                    relpath=entry.relpath,
                    size=entry.size,
                    mtime_ns=entry.mtime_ns,
                    content_hash=entry.content_hash,
                    source=entry.source,
                    verified_ts="9999-01-01T00:00:00Z",
                    first_seen_ts=entry.first_seen_ts,
                    last_seen_ts=entry.last_seen_ts,
                )
            )
            env.verifier._manifest = manifest
            env.manifest = manifest
            add_uploaded(env)
            result = verify(env, mode=VerifyMode.QUICK)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert result.counts.unverified == 1
        assert result.manifest.verified == 0

    def test_ledger_cache_permission_anomaly_rejects_quick(self, tmp_path, monkeypatch):
        """本地账本缓存权限异常时 quick 拒绝信任并回退为未验证"""
        if os.name != "posix":
            pytest.skip("POSIX permission semantics are required")
        with make_env(tmp_path, monkeypatch) as env:
            manifest = make_manifest(tmp_path, env)
            env.verifier._manifest = manifest
            env.manifest = manifest
            add_uploaded(env)
            cache_path = env.store.db_path
            env.store.close()
            os.chmod(cache_path, 0o644)
            reopened = LedgerStore(cache_path)
            try:
                assert reopened.trusted_permissions is False
                env.verifier._store = reopened
                result = verify(env, mode=VerifyMode.QUICK)
            finally:
                reopened.close()

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert result.counts.unverified == 1
        assert "ledger_cache_permissions_untrusted" in result.warnings

    def test_full_mode_rebuild_clears_untrusted_marker_after_strict_pull(
        self, tmp_path, monkeypatch
    ):
        """全量在线核验在严格拉取成功后清除缓存不可信标记"""
        if os.name != "posix":
            pytest.skip("POSIX permission semantics are required")
        with make_env(tmp_path, monkeypatch) as env:
            add_uploaded(env)
            cache_path = env.store.db_path
            env.store.close()
            os.chmod(cache_path, 0o644)
            reopened = LedgerStore(cache_path)
            try:
                assert reopened.trusted_permissions is False
                env.verifier._store = reopened
                result = verify(env)
                assert "ledger_cache_permissions_untrusted" in result.warnings
                assert reopened.trusted_permissions is True
            finally:
                reopened.close()

        assert result.verdict is VerifyVerdict.NOT_SAFE
        assert result.counts.not_uploaded == 1

    def test_stale_verified_entry_rejected_by_ttl(self, tmp_path, monkeypatch):
        """配置 verified TTL 后过期的已确认条目按未验证处理"""
        with make_env(tmp_path, monkeypatch, verified_ttl_days=10) as env:
            manifest = make_manifest(tmp_path, env)
            entry = manifest.get_entry("card-1", "DCIM/100TEST/IMG_0001.JPG")
            assert entry is not None
            manifest.upsert_entry(
                ManifestEntry(
                    card_id="card-1",
                    relpath=entry.relpath,
                    size=entry.size,
                    mtime_ns=entry.mtime_ns,
                    content_hash=entry.content_hash,
                    source=entry.source,
                    verified_ts="2020-01-01T00:00:00Z",
                    first_seen_ts=entry.first_seen_ts,
                    last_seen_ts=entry.last_seen_ts,
                )
            )
            env.verifier._manifest = manifest
            env.manifest = manifest
            add_uploaded(env)
            result = verify(env, mode=VerifyMode.QUICK)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert result.counts.unverified == 1
        assert result.manifest.verified == 0

    def test_manifest_permission_anomaly_rejects_quick(self, tmp_path, monkeypatch):
        """清单权限异常时 quick 拒绝信任并给出稳定 warning"""
        if os.name != "posix":
            pytest.skip("POSIX permission semantics are required")

        with make_env(tmp_path, monkeypatch) as env:
            # 先确认 quick 模式在权限异常时降级，且打开时会收紧权限
            manifest = make_manifest(tmp_path, env)
            manifest_path = manifest.db_path
            manifest.close()
            env.manifest = None
            os.chmod(manifest_path, 0o644)
            reopened = ManifestStore(manifest_path)
            env.verifier._manifest = reopened
            env.manifest = reopened
            add_uploaded(env)
            result = verify(env, mode=VerifyMode.QUICK)

            assert result.verdict is VerifyVerdict.INCOMPLETE
            assert result.counts.unverified == 1
            assert "manifest_permissions_untrusted" in result.warnings
            assert stat.S_IMODE(manifest_path.stat().st_mode) == 0o600


class TestBranches:
    """补充覆盖错误、媒体分类和大小写分支"""

    def test_hash_photo_read_error(self, tmp_path):
        """文件不存在时返回读取错误"""
        photo = PhotoFile(
            path=tmp_path / "missing.JPG",
            filename="missing.JPG",
            size=1,
            modification_time=0.0,
            modification_time_ns=0,
        )

        content_hash, detail = _hash_photo(photo)

        assert content_hash is None
        assert "read error" in detail

    def test_hash_photo_changed_during_read(self, tmp_path):
        """读取前后 stat 变化时返回 changed"""
        path = tmp_path / "IMG.JPG"
        path.write_bytes(b"data")
        photo = PhotoFile(
            path=path,
            filename="IMG.JPG",
            size=4,
            modification_time=0.0,
            modification_time_ns=0,
        )
        real = path.stat()
        before = SimpleNamespace(st_size=real.st_size, st_mtime_ns=real.st_mtime_ns)
        after = SimpleNamespace(
            st_size=real.st_size,
            st_mtime_ns=real.st_mtime_ns + 1,
        )

        with patch("pathlib.Path.stat", side_effect=[before, after]):
            content_hash, detail = _hash_photo(photo)

        assert content_hash is None
        assert detail == "file changed during scan"

    def test_scan_failure(self, tmp_path, monkeypatch):
        """扫描失败返回 error"""
        with make_env(tmp_path, monkeypatch) as env:
            monkeypatch.setattr(
                env.verifier._scanner,
                "scan_card",
                MagicMock(side_effect=OSError("scan")),
            )
            result = verify(env)

        assert result.verdict is VerifyVerdict.ERROR
        assert "card scan failed" in result.detail

    def test_online_without_ledger_client(self, tmp_path, monkeypatch):
        """在线模式缺少 ledger 客户端时返回 error"""
        with make_env(tmp_path, monkeypatch, offline=True) as env:
            result = verify(env, offline=False)

        assert result.verdict is VerifyVerdict.ERROR
        assert "ledger client" in result.detail

    def test_ledger_pull_generic_error(self, tmp_path, monkeypatch):
        """非 LedgerPullError 的拉取失败也返回 incomplete"""
        with make_env(tmp_path, monkeypatch) as env:
            assert env.ledger is not None
            env.ledger.pull.side_effect = RuntimeError("network")
            result = verify(env)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert "ledger pull failed" in result.detail

    def test_unsupported_and_videos_disabled_warnings(self, tmp_path, monkeypatch):
        """未知扩展名和关闭视频都产生警告"""
        with make_env(tmp_path, monkeypatch, videos_enabled=False) as env:
            dcf = env.card_root / "DCIM" / "100TEST"
            (dcf / "CLIP.MP4").write_bytes(b"video")
            (env.card_root / "NOTES.TXT").write_text("x", encoding="utf-8")
            add_uploaded(env)
            result = verify(env)

        assert "unsupported_present" in result.warnings
        assert "videos_disabled_by_config" in result.warnings
        assert result.media.video == 1

    def test_outbox_none_and_unreadable(self, tmp_path, monkeypatch):
        """outbox 未配置或不可读时返回 0"""
        with make_env(tmp_path, monkeypatch) as env:
            env.verifier._outbox_dir = None
            assert env.verifier._count_outbox() == 0
            env.verifier._outbox_dir = tmp_path / "outbox"
            monkeypatch.setattr(
                Path,
                "glob",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("x")),
            )
            assert env.verifier._count_outbox() == 0

    def test_lookup_remote_without_index_and_casefold(self, tmp_path, monkeypatch):
        """无远端索引返回 None；大小写不敏感时处理唯一/歧义匹配"""
        with make_env(tmp_path, monkeypatch) as env:
            verifier = env.verifier
            assert verifier._lookup_remote("x") is None

            verifier._case_sensitive = False
            verifier._set_remote_files(
                [
                    RemoteFile(path="A/IMG.JPG", size=1),
                ]
            )
            assert verifier._lookup_remote("a/img.jpg") is not None

            verifier._set_remote_files(
                [
                    RemoteFile(path="A/IMG.JPG", size=1),
                    RemoteFile(path="a/img.jpg", size=1),
                ]
            )
            assert verifier._lookup_remote("a/img.jpg") is None
            assert verifier._remote_ambiguous

    def test_media_counts_for_raw_heif_video(self, tmp_path, monkeypatch):
        """媒体分类统计 RAW、HEIF 和视频"""
        with make_env(tmp_path, monkeypatch) as env:
            dcf = env.card_root / "DCIM" / "100TEST"
            (dcf / "IMG.NEF").write_bytes(b"raw")
            (dcf / "IMG.HIF").write_bytes(b"heif")
            (dcf / "CLIP.MP4").write_bytes(b"video")
            result = verify(env)

        assert result.media.raw == 1
        assert result.media.heif == 1
        assert result.media.video == 1

    def test_quick_manifest_without_card_record(self, tmp_path, monkeypatch):
        """清单存在但没有卡片记录时 quick 不信任"""
        with make_env(tmp_path, monkeypatch) as env:
            manifest = ManifestStore(tmp_path / "manifest.db")
            env.verifier._manifest = manifest
            env.manifest = manifest
            result = verify(env, mode=VerifyMode.QUICK)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert "manifest_unreliable" in result.warnings

    def test_quick_capacity_mismatch(self, tmp_path, monkeypatch):
        """清单容量明显不一致时 quick 不信任"""
        with make_env(tmp_path, monkeypatch) as env:
            manifest = make_manifest(tmp_path, env)
            manifest.upsert_card(
                CardRecord(
                    card_id="card-1",
                    identity_source="linux_uuid",
                    reliable=True,
                    label=None,
                    total_bytes=999999,
                    initialized=True,
                    first_seen_ts="2026-12-01T00:00:00Z",
                    last_seen_ts="2026-12-01T00:00:00Z",
                )
            )
            env.verifier._manifest = manifest
            env.manifest = manifest
            result = verify(env, mode=VerifyMode.QUICK)

        assert result.verdict is VerifyVerdict.INCOMPLETE
        assert "manifest_unreliable" in result.warnings

    def test_offline_ignored_and_missing(self, tmp_path, monkeypatch):
        """离线时 ignored 与 present=0 的判定"""
        with make_env(tmp_path, monkeypatch, offline=True) as env:
            add_ignored(env)
            ignored = verify(env, offline=True)

            content_hash = add_uploaded(env)
            env.store._conn.execute(
                "UPDATE photos SET present = 0 WHERE hash = ?",
                (content_hash,),
            )
            env.store._conn.commit()
            missing = verify(env, offline=True)

        assert ignored.counts.ignored == 1
        assert ignored.verdict is VerifyVerdict.LIKELY_SAFE
        assert missing.counts.missing_on_nas == 1

    def test_online_size_unknown(self, tmp_path, monkeypatch):
        """账本缺少 size 时只校验存在并告警"""
        with make_env(tmp_path, monkeypatch) as env:
            dcf = env.card_root / "DCIM" / "100TEST"
            (dcf / "IMG_0001.JPG").unlink()
            content = b"photo-two"
            (dcf / "IMG_0002.JPG").write_bytes(content)
            content_hash = hashlib.sha256(content).hexdigest()
            env.store.apply_events(
                [
                    LedgerEvent(
                        event=EVENT_UPLOADED,
                        hash=content_hash,
                        rev=1,
                        host="host",
                        ts="2026-12-02T00:00:00Z",
                        name="2026-01/IMG_0002.JPG",
                        src="IMG_0002.JPG",
                        captured_local="2026-12-01T12:00:00",
                        captured_at_utc="2026-12-01T04:00:00Z",
                        utc_offset_minutes=480,
                        time_source="exif",
                        offset_source="exif_offset",
                    )
                ]
            )
            remote = env.remote_root / "2026-01" / "IMG_0002.JPG"
            remote.parent.mkdir(parents=True, exist_ok=True)
            remote.write_bytes(content)
            result = verify(env)

        assert result.counts.backed_up == 1
        assert "remote_size_not_checked" in result.warnings

    def test_source_changed_helpers(self, tmp_path, monkeypatch):
        """挂载点消失和 identify_card 异常都视为源卡变化"""
        with make_env(tmp_path, monkeypatch) as env:
            assert env.verifier._source_changed(
                tmp_path / "missing",
                env.identity,
            )
            monkeypatch.setattr(
                "nas_photosync.sync.card_verify.identify_card",
                lambda _path: (_ for _ in ()).throw(OSError("x")),
            )
            assert env.verifier._source_changed(env.card_root, env.identity)

    def test_location_index_skips_incomplete_rows(self, tmp_path, monkeypatch):
        """构建位置索引时跳过缺字段行"""
        with make_env(tmp_path, monkeypatch) as env:
            monkeypatch.setattr(
                env.store,
                "all_locations",
                lambda: [
                    {"hash": "", "name": "x"},
                    {"hash": "h", "name": ""},
                    {"hash": "h", "name": "ok"},
                ],
            )
            assert env.verifier._build_locations() == {"h": ["ok"]}


def test_media_counts_unknown_extension(tmp_path):
    """未知扩展名只计入总数，不归入照片分类"""
    photos = [
        PhotoFile(
            path=tmp_path / "x.xyz",
            filename="x.xyz",
            size=1,
            modification_time=0.0,
            modification_time_ns=0,
            kind="photo",
        )
    ]
    counts = _media_counts(photos)
    assert counts.total == 1
    assert counts.jpg == 0


def test_classify_without_locations(tmp_path, monkeypatch):
    """无位置时在线/离线分别返回 missing"""
    with make_env(tmp_path, monkeypatch) as env:
        offline = env.verifier._classify_offline(
            {"last_event": "uploaded", "present": None},
            (),
            {},
        )
        online = env.verifier._classify_online(
            {"last_event": "uploaded", "present": None},
            (),
            {},
        )
    assert offline.state is FileState.MISSING_ON_NAS
    assert online.state is FileState.MISSING_ON_NAS


def test_classify_ambiguous_remote_names(tmp_path, monkeypatch):
    """大小写不敏感后端出现歧义路径时返回 unknown"""
    with make_env(tmp_path, monkeypatch) as env:
        env.verifier._case_sensitive = False
        env.verifier._set_remote_files(
            [
                RemoteFile(path="A/IMG.JPG", size=1),
                RemoteFile(path="a/img.jpg", size=1),
            ]
        )
        classified = env.verifier._classify_online(
            {"last_event": "uploaded", "present": 1, "size": 1},
            ("a/img.jpg",),
            {},
        )
    assert classified.state is FileState.UNKNOWN


def test_classify_unknown_ledger_state(tmp_path, monkeypatch):
    """未知账本状态返回 unknown"""
    with make_env(tmp_path, monkeypatch) as env:
        content_hash = add_uploaded(env)
        env.store._conn.execute(
            "UPDATE photos SET state = 'weird' WHERE hash = ?",
            (content_hash,),
        )
        env.store._conn.commit()
        result = verify(env)
    assert result.verdict is VerifyVerdict.INCOMPLETE
    assert result.counts.unknown == 1


def test_lookup_remote_no_match(tmp_path, monkeypatch):
    """大小写不敏感查找无匹配时返回 None"""
    with make_env(tmp_path, monkeypatch) as env:
        env.verifier._case_sensitive = False
        env.verifier._set_remote_files([RemoteFile(path="A/IMG.JPG", size=1)])
        assert env.verifier._lookup_remote("b/other.jpg") is None


posix_only = pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX symlink semantics are required",
)


def _photo_for(path: Path) -> PhotoFile:
    """按当前文件状态构造 PhotoFile 快照"""
    info = path.lstat()
    return PhotoFile(
        path=path,
        filename=path.name,
        size=info.st_size,
        modification_time=info.st_mtime,
        modification_time_ns=info.st_mtime_ns,
        inode=info.st_ino,
        device=info.st_dev,
    )


def test_hash_photo_success_and_snapshot_mismatch(tmp_path: Path) -> None:
    """快照一致时返回哈希；快照不一致时归类为扫描期间变化"""
    path = tmp_path / "IMG.JPG"
    path.write_bytes(b"data")
    assert _hash_photo(_photo_for(path)) == (
        hashlib.sha256(b"data").hexdigest(),
        "",
    )

    photo = _photo_for(path)
    photo.inode = (photo.inode or 0) + 1
    assert _hash_photo(photo) == (None, "file changed during scan")


def test_hash_photo_detects_change_during_read(tmp_path: Path, monkeypatch) -> None:
    """读取期间 fstat 变化时拒绝哈希"""
    path = tmp_path / "IMG.JPG"
    path.write_bytes(b"data")
    photo = _photo_for(path)
    real_fstat = hashing_module.os.fstat
    calls = 0

    def fake_fstat(fd: int):
        nonlocal calls
        result = real_fstat(fd)
        if result.st_ino == photo.inode:
            calls += 1
            if calls == 3:
                return SimpleNamespace(
                    st_size=result.st_size,
                    st_mtime_ns=result.st_mtime_ns,
                    st_ino=result.st_ino + 1,
                    st_dev=result.st_dev,
                )
        return result

    monkeypatch.setattr(hashing_module.os, "fstat", fake_fstat)
    assert _hash_photo(photo) == (None, "file changed during scan")


def test_hash_photo_fstat_error_closes_fd(tmp_path: Path, monkeypatch) -> None:
    """fstat 失败时返回读取错误并关闭 fd"""
    path = tmp_path / "IMG.JPG"
    path.write_bytes(b"data")
    photo = _photo_for(path)
    real_fstat = hashing_module.os.fstat
    calls = 0

    def fake_fstat(fd: int):
        nonlocal calls
        result = real_fstat(fd)
        if result.st_ino == photo.inode:
            calls += 1
            if calls == 2:
                raise OSError("fstat failed")
        return result

    monkeypatch.setattr(hashing_module.os, "fstat", fake_fstat)
    content_hash, detail = _hash_photo(photo)
    assert content_hash is None
    assert "read error" in detail


@posix_only
def test_hash_photo_rejects_symlink(tmp_path: Path) -> None:
    """源路径为符号链接时返回读取错误且不读取目标"""
    real = tmp_path / "real.JPG"
    real.write_bytes(b"data")
    link = tmp_path / "link.JPG"
    link.symlink_to(real)

    content_hash, detail = _hash_photo(_photo_for(link))

    assert content_hash is None
    assert "read error" in detail
