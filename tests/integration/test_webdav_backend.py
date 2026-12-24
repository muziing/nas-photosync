"""
WebDAV 后端集成、账本往返与 CLI/诊断整合测试

使用本地 fake WebDAV 服务端验证账本推送/严格拉取、audit --hash、对不支持
远端 shell 的命令提前拒绝、doctor 在线检查及 watch 预检。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from nas_photosync.app import watch
from nas_photosync.app.config import Config
from nas_photosync.app.doctor import DOCTOR_ERROR, DOCTOR_OK, run_doctor
from nas_photosync.app.services import backend_supports_remote_shell
from nas_photosync.cli import main
from nas_photosync.core.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso
from nas_photosync.ledger.client import (
    LedgerClient,
    LedgerPaths,
    LedgerPullError,
)
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.sync.import_nas import import_from_nas
from nas_photosync.target import (
    TargetCapabilities,
    TargetUnavailableError,
    TargetUnsupportedError,
)
from nas_photosync.target.webdav import WebDAVBackend, WebDAVConfig
from tests.target.webdav_fake import (
    PASSWORD,
    USERNAME,
    FakeWebDAVServer,
    FakeWebDAVState,
)


def _write_password(tmp_path: Path, password: str = PASSWORD) -> Path:
    """创建权限正确的密码文件"""
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "webdav.pass"
    path.write_text(password + "\n", encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o600)
    return path


def _webdav_config(
    tmp_path: Path,
    url: str,
    *,
    password: str = PASSWORD,
) -> Config:
    """构造指向 fake 服务端的完整 WebDAV 配置"""
    password_file = _write_password(tmp_path, password)
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["destination"].update(
        {
            "backend": "webdav",
            "photos_root": "/Photos",
            "ledger_root": "/Ledger",
            "webdav": {
                "url": url,
                "username": USERNAME,
                "password_file": str(password_file),
                "verify_tls": True,
                "ca_file": "",
                "tls_server_name": "",
                "allow_insecure_http": True,
                "auth": "auto",
                "case_sensitive": True,
                "use_env_proxy": False,
            },
        }
    )
    for name in ("state", "cache", "logs"):
        (tmp_path / name).mkdir(exist_ok=True)
    config._config["state"]["dir"] = str(tmp_path / "state")
    config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
    config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
    config._config["cache"]["dir"] = str(tmp_path / "cache")
    config._config["source"]["scan_roots"] = [str(tmp_path)]
    config._config["logging"]["file"] = str(tmp_path / "logs" / "app.log")
    config.save()
    return config


def _make_backend(tmp_path: Path, url: str) -> WebDAVBackend:
    """直接构造连接 fake 服务端的后端"""
    password_file = _write_password(tmp_path)
    config = WebDAVConfig(
        url=url,
        username=USERNAME,
        password=PASSWORD,
        allow_insecure_http=True,
    )
    assert password_file.is_file()
    return WebDAVBackend(config)


def _event() -> LedgerEvent:
    """构造一条合法上传事件"""
    return LedgerEvent(
        event=EVENT_UPLOADED,
        hash="a" * 64,
        rev=1,
        host="host-a",
        ts=utc_now_iso(),
        name="2026-12/a.JPG",
        size=4,
        src="a.JPG",
        captured_local="2026-12-01T17:12:30",
        captured_at_utc="2026-12-01T09:12:30Z",
        utc_offset_minutes=480,
        offset_source="exif_offset",
        time_source="exif",
    )


class TestWebDAVLedgerIntegration:
    """WebDAV 账本推送、严格拉取与边车校验"""

    def test_push_pull_strict_and_checksum_failure(self, tmp_path: Path) -> None:
        """推送到远端 mock 目录、严格拉取，损坏边车时拒绝"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = _make_backend(tmp_path, server.url)
            try:
                paths = LedgerPaths(
                    remote_root="/Ledger",
                    local_root=tmp_path / "local",
                    outbox_dir=tmp_path / "outbox",
                    host_id="host-a",
                    verify_segments=True,
                    segment_max_events=500,
                )
                store = LedgerStore(tmp_path / "cache.db")
                client = LedgerClient(backend, paths, store)
                pushed = client.append([_event()])
                assert len(pushed) == 1
                segment_path = f"/Ledger/{pushed[0]}"
                assert segment_path in state.files
                assert segment_path + ".sha256" in state.files
                assert not any(
                    path.endswith(".jsonl") and ".tmp." in path for path in state.files
                )
                listed = backend.list_files("/Ledger")
                assert len(listed) == 2
                assert {item.path for item in listed} == {
                    pushed[0],
                    pushed[0] + ".sha256",
                }
                assert [item.path for item in listed] == sorted(
                    item.path for item in listed
                )

                new_paths = LedgerPaths(
                    remote_root="/Ledger",
                    local_root=tmp_path / "local2",
                    outbox_dir=tmp_path / "outbox2",
                    host_id="host-b",
                    verify_segments=True,
                    segment_max_events=500,
                )
                new_store = LedgerStore(tmp_path / "cache2.db")
                new_client = LedgerClient(backend, new_paths, new_store)
                assert new_client.pull(strict=True) == 1
                new_store.close()
                store.close()

                state.files[segment_path + ".sha256"] = b"deadbeef\n"
                broken_paths = LedgerPaths(
                    remote_root="/Ledger",
                    local_root=tmp_path / "local3",
                    outbox_dir=tmp_path / "outbox3",
                    host_id="host-c",
                    verify_segments=True,
                    segment_max_events=500,
                )
                broken_store = LedgerStore(tmp_path / "cache3.db")
                broken_client = LedgerClient(backend, broken_paths, broken_store)
                with pytest.raises(LedgerPullError, match="checksum"):
                    broken_client.pull(strict=True)
                broken_store.close()
            finally:
                backend.close()


class TestWebDAVCLIAndDiagnostics:
    """audit、import 拒绝、doctor 与 watch 预检"""

    def test_audit_hash_streams_webdav_files(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """audit --hash 通过流式 GET 下载并计算哈希"""
        state = FakeWebDAVState()
        state.add_file("/Photos/2026-12/a.jpg", b"photo-data")
        with FakeWebDAVServer(state) as server:
            config = _webdav_config(tmp_path, server.url)
            code = main(
                [
                    "--config",
                    str(config.config_path),
                    "audit",
                    "--hash",
                ]
            )
            output = capsys.readouterr().out
            assert code == 0, output
            assert any(
                method == "GET" and path == "/Photos/2026-12/a.jpg"
                for method, path, _headers in state.requests
            )

    def test_audit_hash_adopt_downloads_once(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """WebDAV 下 audit --hash --adopt 单次下载并生成 adopted 事件"""
        state = FakeWebDAVState()
        state.add_file("/Photos/2026-12/a.jpg", b"photo-data")
        with FakeWebDAVServer(state) as server:
            config = _webdav_config(tmp_path, server.url)
            code = main(
                [
                    "--config",
                    str(config.config_path),
                    "audit",
                    "--hash",
                    "--adopt",
                ]
            )
            output = capsys.readouterr().out
            assert code == 0, output
            get_requests = [
                path for method, path, _headers in state.requests if method == "GET"
            ]
            assert get_requests == ["/Photos/2026-12/a.jpg"]
            ledger_files = [
                path
                for path in state.files
                if path.startswith("/Ledger/") and path.endswith(".jsonl")
            ]
            assert ledger_files
            events = [
                json.loads(line)
                for line in state.files[ledger_files[0]].decode().splitlines()
            ]
            assert events[0]["event"] == "adopted"
            assert events[0]["name"] == "2026-12/a.jpg"

    def test_ledger_import_from_nas_downloads_and_writes_ledger(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """WebDAV 下 ledger import --from-nas 流式下载并生成 adopted 事件"""
        state = FakeWebDAVState()
        state.add_file("/Photos/a.jpg", b"photo-a")
        state.add_file("/Photos/b.jpg", b"photo-b")
        with FakeWebDAVServer(state) as server:
            config = _webdav_config(tmp_path, server.url)
            code = main(
                [
                    "--config",
                    str(config.config_path),
                    "ledger",
                    "import",
                    "--from-nas",
                ]
            )
            output = capsys.readouterr().out
            assert code == 0, output
            get_paths = [
                path for method, path, _headers in state.requests if method == "GET"
            ]
            assert sorted(get_paths) == ["/Photos/a.jpg", "/Photos/b.jpg"]
            ledger_files = [
                path
                for path in state.files
                if path.startswith("/Ledger/") and path.endswith(".jsonl")
            ]
            assert ledger_files
            events = [
                json.loads(line)
                for line in state.files[ledger_files[0]].decode().splitlines()
            ]
            assert {event["name"] for event in events} == {"a.jpg", "b.jpg"}
            assert {event["event"] for event in events} == {"adopted"}

    def test_audit_hash_adopt_failure_returns_one(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """WebDAV 下 audit --hash --adopt 下载失败返回 1 且不写账本"""
        state = FakeWebDAVState()
        state.add_file("/Photos/a.jpg", b"photo-data")
        state.status_overrides[("GET", "/Photos/a.jpg")] = 403
        with FakeWebDAVServer(state) as server:
            config = _webdav_config(tmp_path, server.url)
            code = main(
                [
                    "--config",
                    str(config.config_path),
                    "audit",
                    "--hash",
                    "--adopt",
                ]
            )
            output = capsys.readouterr().out
            assert code == 1
            assert "Traceback" not in output
            assert not any(
                path.startswith("/Ledger/") and path.endswith(".jsonl")
                for path in state.files
            )

    def test_ledger_import_from_nas_permission_failure_writes_nothing(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """WebDAV 下载遇到 403 时明确失败且不写账本"""
        state = FakeWebDAVState()
        state.add_file("/Photos/a.jpg", b"photo-a")
        state.status_overrides[("GET", "/Photos/a.jpg")] = 403
        with FakeWebDAVServer(state) as server:
            config = _webdav_config(tmp_path, server.url)
            code = main(
                [
                    "--config",
                    str(config.config_path),
                    "ledger",
                    "import",
                    "--from-nas",
                ]
            )
            output = capsys.readouterr().out
            assert code == 1
            assert "Traceback" not in output
            assert not any(
                path.startswith("/Ledger/") and path.endswith(".jsonl")
                for path in state.files
            )

    def test_import_from_nas_client_scan_without_capabilities(self) -> None:
        """remote_shell=false 时共享导入入口走客户端扫描而非拒绝"""
        backend = MagicMock()
        backend.capabilities = TargetCapabilities(remote_shell=False)
        backend.list_files.return_value = []
        client = MagicMock()
        client.paths.segment_max_events = 500
        store = MagicMock()
        stats = import_from_nas(
            backend,
            client,
            store,
            "/Photos",
            "Asia/Shanghai",
            "host-a",
        )
        assert stats == {"hashes": 0, "events": 0, "segments": 0}
        backend.download_file.assert_not_called()

    def test_import_from_nas_accepts_backend_without_capabilities(self) -> None:
        """没有 capabilities 属性的旧测试替身仍按支持处理"""
        backend = MagicMock(spec=["hash_files", "run_exiftool"])
        backend.hash_files.return_value = {}
        backend.run_exiftool.return_value = "[]"
        client = MagicMock()
        client.paths.segment_max_events = 500
        store = MagicMock()
        stats = import_from_nas(
            backend,
            client,
            store,
            "/Photos",
            "Asia/Shanghai",
            "host-a",
        )
        assert stats["hashes"] == 0

    def test_backend_supports_remote_shell_helper(self) -> None:
        """辅助函数兼容 capability 缺失、支持与不支持三种情况"""
        assert backend_supports_remote_shell(object()) is True
        supported = MagicMock()
        supported.capabilities = TargetCapabilities(remote_shell=True)
        assert backend_supports_remote_shell(supported) is True
        unsupported = MagicMock()
        unsupported.capabilities = TargetCapabilities(remote_shell=False)
        assert backend_supports_remote_shell(unsupported) is False

    def test_doctor_online_reports_webdav_connection(
        self,
        tmp_path: Path,
    ) -> None:
        """doctor 在线检查 WebDAV 可达与认证错误原因"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            config = _webdav_config(tmp_path, server.url)
            report = run_doctor(config, online=True)
            checks = {check["name"]: check for check in report["checks"]}
            assert checks["destination_connection"]["status"] == DOCTOR_OK
            assert checks["destination_connection"]["detail"] == "reachable"

            bad_config = _webdav_config(tmp_path / "bad", server.url, password="wrong")
            bad_report = run_doctor(bad_config, online=True)
            bad_checks = {check["name"]: check for check in bad_report["checks"]}
            assert bad_checks["destination_connection"]["status"] == DOCTOR_ERROR
            assert "401" in bad_checks["destination_connection"]["detail"]
            assert PASSWORD not in bad_checks["destination_connection"]["detail"]

    def test_cli_catches_target_unsupported_error(
        self,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """CLI 顶层捕获目标端不支持错误并输出可读信息"""
        monkeypatch.setattr(
            "nas_photosync.cli.parser.cmd_doctor",
            lambda _args: (_ for _ in ()).throw(
                TargetUnsupportedError("not supported here")
            ),
        )
        assert main(["doctor", "--offline"]) == 2
        captured = capsys.readouterr()
        assert "not supported here" in captured.err
        assert "Traceback" not in captured.err + captured.out

    def test_cli_catches_target_error(
        self,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """CLI 顶层捕获其他目标端错误并返回 1"""
        monkeypatch.setattr(
            "nas_photosync.cli.parser.cmd_doctor",
            lambda _args: (_ for _ in ()).throw(TargetUnavailableError("network down")),
        )
        assert main(["doctor", "--offline"]) == 1
        captured = capsys.readouterr()
        assert "network down" in captured.err
        assert "Traceback" not in captured.err + captured.out

    def test_watch_preflight_validates_webdav_config(self, tmp_path: Path) -> None:
        """watch 预检在缺少有效 WebDAV 配置时拒绝启动"""
        with FakeWebDAVServer(FakeWebDAVState()) as server:
            config = _webdav_config(tmp_path, server.url)
            assert watch._preflight(config) is True
            config._config["destination"]["webdav"]["password_file"] = str(
                tmp_path / "missing"
            )
            assert watch._preflight(config) is False
