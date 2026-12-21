"""
账本路径穿越与主机标识安全测试

覆盖集中路径校验、远端列表中的越界路径、本地镜像/outbox 符号链接越界、
伪造 SFTP/WebDAV 列表以及 host_id 配置与文件校验。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

import nas_photosync.ledger.client as ledger_module
from nas_photosync.core.events import EVENT_IGNORED, LedgerEvent
from nas_photosync.core.filenames import InvalidHostIdError, validate_host_id
from nas_photosync.ledger.client import (
    LedgerClient,
    LedgerPathError,
    LedgerPaths,
    LedgerPullError,
    load_or_create_host_id,
    validate_ledger_relative_path,
)
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.target.contracts import RemoteFile
from nas_photosync.target.local import LocalBackend
from nas_photosync.target.webdav import WebDAVBackend, WebDAVConfig
from tests.target.webdav_fake import (
    PASSWORD,
    USERNAME,
    FakeWebDAVServer,
    FakeWebDAVState,
)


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
        host="host-1",
        ts="2026-12-01T00:00:00Z",
        size=1,
        src="ignored.jpg",
    )


def _content() -> str:
    """返回合法事件 JSONL 文本"""
    return _event().to_json() + "\n"


def _sha256(text: str) -> str:
    """计算文本 SHA-256"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class _ListBackend(LocalBackend):
    """返回可伪造列表条目的本地后端"""

    def __init__(self, root: Path, entries: list[RemoteFile]) -> None:
        """保存伪造的远端列表"""
        super().__init__(root)
        self._entries = entries

    def list_files(self, remote_dir: str, suffix: str = "") -> list[RemoteFile]:
        """忽略真实目录内容，直接返回注入条目"""
        del remote_dir, suffix
        return list(self._entries)


def _make_client(
    tmp_path: Path,
    *,
    host_id: str = "host-1",
    backend: LocalBackend | None = None,
    verify_segments: bool = False,
) -> tuple[LocalBackend, LedgerPaths, LedgerStore, LedgerClient]:
    """构造隔离的账本客户端"""
    actual_backend = backend or LocalBackend(tmp_path / "nas")
    paths = LedgerPaths(
        remote_root="/ledger",
        local_root=tmp_path / "mirror",
        outbox_dir=tmp_path / "outbox",
        host_id=host_id,
        verify_segments=verify_segments,
    )
    store = LedgerStore(tmp_path / "cache.db")
    client = LedgerClient(actual_backend, paths, store)
    return actual_backend, paths, store, client


def _write_remote_segment(
    tmp_path: Path, relative: str = "host-1/seg.jsonl", content: str | None = None
) -> str:
    """在本地模拟 NAS 的账本目录写入段并返回内容"""
    text = content if content is not None else _content()
    path = tmp_path / "nas" / "ledger" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_exact(path, text)
    _write_exact(path.with_name(path.name + ".sha256"), _sha256(text) + "\n")
    return text


class TestLedgerPathValidation:
    """集中路径校验测试"""

    @pytest.mark.parametrize(
        "relative",
        [
            "",
            "host-1/seg\x00.jsonl",
            "host-1/bad\nname.jsonl",
            "host-1/bad\tname.jsonl",
            "host-1/\ud800.jsonl",
            "/host-1/seg.jsonl",
            "host-1\\seg.jsonl",
            "host-1",
            "host-1/sub/seg.jsonl",
            "host 1/seg.jsonl",
            "host-1/",
            "host-1/..",
            "host-1/seg.txt",
            "host-1/.jsonl",
            "../seg.jsonl",
            "host-1/" + "a" * 300 + ".jsonl",
            "host-1/bad:name.jsonl",
            "host-1/bad*name.jsonl",
            "host-1/bad?name.jsonl",
            "host-1/photo[1].jsonl",
            "host-1/trailing.space.jsonl ",
            "host-1/trailing.dot.jsonl.",
            "host-1/CON.jsonl",
            "host-1/...",
        ],
    )
    def test_rejects_unsafe_or_non_canonical_paths(self, relative: str) -> None:
        """拒绝绝对路径、穿越、控制字符、反斜杠与不符合结构的结果"""
        with pytest.raises(LedgerPathError):
            validate_ledger_relative_path(relative)

    def test_accepts_segment_at_255_utf8_bytes(self) -> None:
        """段名恰好 255 UTF-8 字节时仍允许"""
        segment = "a" * 249 + ".jsonl"
        assert len(segment.encode("utf-8")) == 255
        relative = f"host-1/{segment}"
        assert validate_ledger_relative_path(relative) == relative

    @pytest.mark.parametrize(
        "relative", ["host-1/seg.jsonl", "host-a/20261201T000000Z-abcd.jsonl"]
    )
    def test_accepts_canonical_segment_paths(self, relative: str) -> None:
        """合法主机目录与 .jsonl 段通过校验"""
        assert validate_ledger_relative_path(relative) == relative

    def test_remote_and_local_path_reject_traversal(self, tmp_path: Path) -> None:
        """remote_path/local_path/outbox_path 拒绝非法相对路径与文件名"""
        _, _, store, client = _make_client(tmp_path)
        try:
            with pytest.raises(LedgerPathError):
                client.remote_path("../evil.jsonl")
            with pytest.raises(LedgerPathError):
                client.local_path("../evil.jsonl")
            with pytest.raises(LedgerPathError):
                client.outbox_path("../evil.jsonl")
            with pytest.raises(LedgerPathError):
                client.outbox_path("seg.txt")
            valid_outbox = client.outbox_path("seg.jsonl")
            assert valid_outbox == tmp_path / "outbox" / "host-1" / "seg.jsonl"
        finally:
            store.close()

    def test_ledger_paths_rejects_invalid_host_id(self, tmp_path: Path) -> None:
        """LedgerPaths 构造时校验 host_id，拒绝路径穿越"""
        with pytest.raises(InvalidHostIdError):
            LedgerPaths(
                remote_root="/ledger",
                local_root=tmp_path / "mirror",
                outbox_dir=tmp_path / "outbox",
                host_id="../evil",
            )


class TestRemoteListRejection:
    """远端列表越界与伪造输入测试"""

    def test_normal_pull_rejects_malicious_remote_items(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """普通 pull 拒绝越界/非 jsonl 项，仍可应用合法段且不写越界文件"""
        content = _write_remote_segment(tmp_path)
        entries = [
            RemoteFile(path="../escaped.jsonl", size=1),
            RemoteFile(path="/abs/escaped.jsonl", size=1),
            RemoteFile(path="host-1/../../escaped.jsonl", size=1),
            RemoteFile(path="host-1/bad\nname.jsonl", size=1),
            RemoteFile(path="host-1/bad.txt", size=1),
            RemoteFile(path="host-1/seg.jsonl", size=len(content)),
        ]
        backend = _ListBackend(tmp_path / "nas", entries)
        _, paths, store, client = _make_client(tmp_path, backend=backend)
        try:
            with caplog.at_level("ERROR"):
                applied = client.pull()
            assert applied == 1
            assert HASH in store.processed_hashes()
            assert (paths.local_root / "host-1" / "seg.jsonl").is_file()
            assert not (tmp_path / "escaped.jsonl").exists()
            assert not (paths.local_root.parent / "escaped.jsonl").exists()
            assert "Rejected unsafe remote ledger path" in caplog.text
        finally:
            store.close()

    def test_strict_pull_rejects_malicious_remote_item_read_only(
        self, tmp_path: Path
    ) -> None:
        """严格只读拉取遇到越界条目立即失败，且不创建远端/本地越界文件"""
        backend = _ListBackend(
            tmp_path / "nas", [RemoteFile(path="../evil.jsonl", size=1)]
        )
        (tmp_path / "nas" / "ledger").mkdir(parents=True)
        _, paths, store, client = _make_client(tmp_path, backend=backend)
        ensure_calls: list[str] = []
        original_ensure = backend.ensure_dir
        backend.ensure_dir = lambda path: ensure_calls.append(path)  # type: ignore[method-assign]
        try:
            with pytest.raises(LedgerPullError, match="invalid remote ledger path"):
                client.pull(strict=True, read_only=True)
            assert ensure_calls == []
            assert not (tmp_path / "evil.jsonl").exists()
            assert not any(paths.local_root.rglob("*.jsonl"))
        finally:
            backend.ensure_dir = original_ensure  # type: ignore[method-assign]
            store.close()

    def test_strict_pull_rejects_newline_webdav_path(self, tmp_path: Path) -> None:
        """WebDAV 返回含换行文件名时严格拉取拒绝且不写本地镜像"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            state.add_file("/Ledger/host-a/bad\nname.jsonl", _content().encode())
            backend = WebDAVBackend(
                WebDAVConfig(
                    url=server.url,
                    username=USERNAME,
                    password=PASSWORD,
                    allow_insecure_http=True,
                )
            )
            paths = LedgerPaths(
                remote_root="/Ledger",
                local_root=tmp_path / "mirror",
                outbox_dir=tmp_path / "outbox",
                host_id="host-a",
                verify_segments=False,
            )
            store = LedgerStore(tmp_path / "cache.db")
            client = LedgerClient(backend, paths, store)
            try:
                with pytest.raises(LedgerPullError, match="invalid remote ledger path"):
                    client.pull(strict=True, read_only=True)
                assert not any(paths.local_root.rglob("*.jsonl"))
            finally:
                store.close()
                backend.close()

    def test_local_backend_rejects_out_of_root_path(self, tmp_path: Path) -> None:
        """LocalBackend 拒绝解析后越出 root 的路径"""
        backend = LocalBackend(tmp_path / "nas")
        outside = tmp_path / "outside.txt"
        _write_exact(outside, "keep")
        with pytest.raises(ValueError, match="escapes"):
            backend.read_text("/../outside.txt")
        with pytest.raises(ValueError, match="escapes"):
            backend.write_text_atomic("/../outside.txt", "overwritten")
        assert outside.read_text(encoding="utf-8") == "keep"


class TestLocalMirrorAndOutboxContainment:
    """本地镜像、临时文件与 outbox 包含性测试"""

    def test_pull_skips_local_mirror_symlink_escape(self, tmp_path: Path) -> None:
        """本地镜像中指向外部的符号链接被拒绝且外部文件不被修改"""
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        _write_remote_segment(tmp_path)
        outside = tmp_path / "outside.jsonl"
        _write_exact(outside, "keep")
        _, paths, store, client = _make_client(tmp_path)
        try:
            mirror_dir = paths.local_root / "host-1"
            mirror_dir.mkdir(parents=True)
            (mirror_dir / "seg.jsonl").symlink_to(outside)
            assert client.pull(force=True) == 0
            assert outside.read_text(encoding="utf-8") == "keep"
        finally:
            store.close()

    def test_pull_ignores_preset_temp_symlink(self, tmp_path: Path) -> None:
        """旧式可预测临时路径被预置符号链接时不影响随机临时文件写入"""
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        _write_remote_segment(tmp_path)
        outside = tmp_path / "outside.tmp"
        _write_exact(outside, "keep")
        _, paths, store, client = _make_client(tmp_path)
        try:
            mirror_dir = paths.local_root / "host-1"
            mirror_dir.mkdir(parents=True)
            tmp_link = mirror_dir / f"seg.jsonl.tmp.{os.getpid()}"
            tmp_link.symlink_to(outside)
            assert client.pull() == 1
            assert outside.read_text(encoding="utf-8") == "keep"
            assert (mirror_dir / "seg.jsonl").is_file()
        finally:
            store.close()

    def test_pull_handles_local_write_oserror(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """普通拉取遇到本地写入/替换 OSError 时告警并跳过，不抛出异常"""
        _write_remote_segment(tmp_path)
        _, paths, store, client = _make_client(tmp_path)
        try:
            monkeypatch.setattr(
                ledger_module.os,
                "replace",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk full")),
            )
            assert client.pull() == 0
            assert not list(paths.local_root.rglob("*.jsonl"))
            assert not list(paths.local_root.rglob("*.tmp.*"))
        finally:
            store.close()

    def test_strict_pull_wraps_local_write_oserror(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """严格拉取遇到本地写入/替换 OSError 时转换为 LedgerPullError"""
        _write_remote_segment(tmp_path)
        _, paths, store, client = _make_client(tmp_path)
        try:
            monkeypatch.setattr(
                ledger_module.os,
                "replace",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk full")),
            )
            with pytest.raises(
                LedgerPullError, match="cannot write local ledger segment"
            ):
                client.pull(strict=True, read_only=True)
            assert not list(paths.local_root.rglob("*.jsonl"))
        finally:
            store.close()

    def test_remove_temp_file_ignores_unlink_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """清理失败写入的临时文件失败时只记录日志，不抛出异常"""
        _, _, store, client = _make_client(tmp_path)
        try:
            monkeypatch.setattr(
                Path,
                "unlink",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("locked")),
            )
            self._call_remove(client, tmp_path / "stuck.tmp")
        finally:
            store.close()

    @staticmethod
    def _call_remove(client: LedgerClient, path: Path) -> None:
        """调用静态临时文件清理辅助方法"""
        client._remove_temp_file(path)

    def test_strict_pull_ignores_preset_temp_symlink(self, tmp_path: Path) -> None:
        """严格拉取的随机临时文件不会写穿预置的旧式临时文件符号链接"""
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        _write_remote_segment(tmp_path)
        outside = tmp_path / "outside.tmp"
        _write_exact(outside, "keep")
        _, paths, store, client = _make_client(tmp_path)
        try:
            mirror_dir = paths.local_root / "host-1"
            mirror_dir.mkdir(parents=True)
            tmp_link = mirror_dir / f"seg.jsonl.tmp.{os.getpid()}"
            tmp_link.symlink_to(outside)
            assert client.pull(strict=True, read_only=True) == 1
            assert outside.read_text(encoding="utf-8") == "keep"
            assert (mirror_dir / "seg.jsonl").is_file()
        finally:
            store.close()

    def test_strict_pull_rejects_unsafe_local_mirror_segment(
        self, tmp_path: Path
    ) -> None:
        """严格拉取前校验本地镜像段，拒绝嵌套或越界段"""
        _, paths, store, client = _make_client(tmp_path)
        try:
            nested = paths.local_root / "host-1" / "sub" / "seg.jsonl"
            nested.parent.mkdir(parents=True)
            _write_exact(nested, _content())
            with pytest.raises(LedgerPullError, match="invalid local mirror segment"):
                client.pull(strict=True, read_only=True)
        finally:
            store.close()

    def test_strict_pull_rejects_local_path_containment_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """严格拉取中本地路径包含性失败转换为 LedgerPullError"""
        _write_remote_segment(tmp_path)
        _, _, store, client = _make_client(tmp_path)
        try:

            def broken_local_path(_relative: str) -> Path:
                """模拟本地路径解析越界"""
                raise LedgerPathError("escape")

            monkeypatch.setattr(client, "local_path", broken_local_path)
            with pytest.raises(LedgerPullError, match="invalid local mirror path"):
                client.pull(strict=True, read_only=True)
        finally:
            store.close()

    def test_strict_pull_exists_error_is_wrapped(self, tmp_path: Path) -> None:
        """检查远端根失败时转换为 LedgerPullError"""

        class _ExistsFailBackend(LocalBackend):
            """exists 始终失败的本地后端"""

            def exists(self, remote_path: str) -> bool:
                """模拟远端根探测失败"""
                del remote_path
                raise OSError("down")

        backend = _ExistsFailBackend(tmp_path / "nas")
        _, _, store, client = _make_client(tmp_path, backend=backend)
        try:
            with pytest.raises(LedgerPullError, match="cannot inspect ledger root"):
                client.pull(strict=True, read_only=True)
        finally:
            store.close()

    def test_apply_local_mirror_skips_unsafe_segment(self, tmp_path: Path) -> None:
        """本地镜像回放跳过非规范路径段"""
        _, paths, store, client = _make_client(tmp_path)
        try:
            nested = paths.local_root / "host-1" / "sub" / "seg.jsonl"
            nested.parent.mkdir(parents=True)
            _write_exact(nested, _content())
            assert client._apply_local_mirror() == 0
            assert store.count() == 0
        finally:
            store.close()

    def test_flush_outbox_rejects_symlinked_host_directory(
        self, tmp_path: Path
    ) -> None:
        """outbox 主机目录指向外部时拒绝 flush，且不移动外部文件"""
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        outside = tmp_path / "outside-outbox"
        outside.mkdir()
        _, _, store, client = _make_client(tmp_path)
        try:
            (tmp_path / "outbox" / "host-1").symlink_to(outside)
            assert client.flush_outbox() == 0
            assert list(outside.iterdir()) == []
        finally:
            store.close()

    @pytest.mark.skipif(
        os.name != "posix",
        reason="POSIX filesystem is required for control-character file names",
    )
    def test_flush_outbox_ignores_invalid_segment_name(self, tmp_path: Path) -> None:
        """outbox 中包含控制字符的段名被忽略"""
        _, _, store, client = _make_client(tmp_path)
        try:
            host_outbox = tmp_path / "outbox" / "host-1"
            host_outbox.mkdir(parents=True)
            _write_exact(host_outbox / "bad\nname.jsonl", _content())
            assert client.flush_outbox() == 0
        finally:
            store.close()

    def test_push_file_rejects_path_outside_outbox(self, tmp_path: Path) -> None:
        """_push_file 拒绝 outbox 之外的本地源文件"""
        _, _, store, client = _make_client(tmp_path)
        try:
            outside = tmp_path / "outside.jsonl"
            _write_exact(outside, _content())
            with pytest.raises(LedgerPathError):
                client._push_file(outside, "host-1/seg.jsonl")
            assert outside.exists()
            assert not (tmp_path / "nas" / "ledger").exists()
        finally:
            store.close()

    def test_known_host_ids_ignores_invalid_directory_names(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """本地镜像目录名不合法时忽略并记录告警"""
        _, paths, store, client = _make_client(tmp_path)
        try:
            (paths.local_root / "bad name").mkdir(parents=True)
            (paths.local_root / "good-host").mkdir()
            (paths.local_root / ".hidden").mkdir()
            with caplog.at_level("WARNING"):
                assert client.known_host_ids() == {"good-host"}
            assert "invalid host_id" in caplog.text
        finally:
            store.close()


class TestHostIdValidation:
    """host_id 校验测试"""

    def test_configured_invalid_host_id_raises(self, tmp_path: Path) -> None:
        """配置中显式指定的非法 host_id 直接报错"""
        with pytest.raises(InvalidHostIdError, match="host_id"):
            load_or_create_host_id(tmp_path / "ledger", "../evil")

    def test_invalid_host_id_file_is_regenerated_with_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """本地 host_id 文件内容非法时重新生成并告警"""
        host_file = tmp_path / "host_id"
        _write_exact(host_file, "../evil\n")
        with caplog.at_level("WARNING"):
            value = load_or_create_host_id(tmp_path / "ledger")
        assert validate_host_id(value) == value
        assert host_file.read_text(encoding="utf-8").strip() == value
        assert "Invalid host_id in" in caplog.text
        assert "not migrated automatically" in caplog.text

    def test_empty_host_id_file_logs_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """本地 host_id 文件存在但为空时也记录告警并重新生成"""
        host_file = tmp_path / "host_id"
        _write_exact(host_file, "  \n")
        with caplog.at_level("WARNING"):
            value = load_or_create_host_id(tmp_path / "ledger")
        assert validate_host_id(value) == value
        assert host_file.read_text(encoding="utf-8").strip() == value
        assert "Empty host_id file" in caplog.text

    def test_unreadable_host_id_file_is_regenerated(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """host_id 文件不是合法 UTF-8 时重新生成并告警"""
        host_file = tmp_path / "host_id"
        host_file.write_bytes(b"\xff\xfe\n")
        with caplog.at_level("WARNING"):
            value = load_or_create_host_id(tmp_path / "ledger")
        assert validate_host_id(value) == value
        assert "Failed to read host_id file" in caplog.text

    def test_generated_host_id_sanitizes_hostname(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """主机名包含非法字符或超长时收敛为合法 host_id 前缀"""
        monkeypatch.setattr(ledger_module.platform, "node", lambda: " bad host! " * 10)
        with caplog.at_level("WARNING"):
            value = load_or_create_host_id(tmp_path / "ledger")
        assert validate_host_id(value) == value
        assert len(value) <= 64
        assert value.startswith("bad-host-")
        assert "not a safe host_id prefix" in caplog.text

    def test_generated_host_id_falls_back_to_unknown(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """主机名规范化后为空时使用 unknown 前缀"""
        monkeypatch.setattr(ledger_module.platform, "node", lambda: "!!!")
        value = load_or_create_host_id(tmp_path / "ledger")
        assert value.startswith("unknown-")
        assert validate_host_id(value) == value
