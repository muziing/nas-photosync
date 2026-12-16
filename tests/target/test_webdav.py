"""
WebDAV 目标后端配置辅助与骨架测试

覆盖可选依赖加载、密码文件校验、URL 规范化、CA 文件校验、能力声明与
Phase 1 的协议方法占位行为。
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from nas_photosync.target import TargetUnsupportedError
from nas_photosync.target.webdav import (
    WebDAVBackend,
    WebDAVConfig,
    WebDAVExtraMissingError,
    httpx_available,
    load_httpx,
    load_password_file,
    normalize_webdav_url,
    validate_ca_file,
)


def _make_config(tmp_path: Path, **overrides: object) -> WebDAVConfig:
    """构造测试用 WebDAV 配置"""
    password_file = tmp_path / "webdav.pass"
    password_file.write_text("secret\n", encoding="utf-8")
    if os.name != "nt":
        password_file.chmod(0o600)
    values: dict[str, object] = {
        "url": "https://nas.example.test:5006",
        "username": "tester",
        "password": load_password_file(str(password_file)),
    }
    values.update(overrides)
    return WebDAVConfig(**values)  # type: ignore[arg-type]


class TestOptionalDependency:
    """httpx 可选依赖加载"""

    def test_load_httpx_success(self) -> None:
        """已安装 httpx 时返回模块"""
        module = load_httpx()
        assert getattr(module, "__name__", "") == "httpx"
        assert httpx_available() is True

    def test_load_httpx_missing(self, monkeypatch) -> None:
        """缺失 httpx 时给出带安装提示的错误"""

        def missing(name: str):
            raise ImportError("No module named 'httpx'")

        monkeypatch.setattr(
            "nas_photosync.target.webdav.importlib.import_module", missing
        )
        with pytest.raises(WebDAVExtraMissingError, match="nas-photosync\\[webdav\\]"):
            load_httpx()
        assert httpx_available() is False


class TestPasswordFile:
    """密码文件校验"""

    def test_valid_file_strips_one_newline(self, tmp_path: Path) -> None:
        """读取有效密码文件并去掉末尾换行"""
        path = tmp_path / "password"
        path.write_text("secret-pass\n", encoding="utf-8")
        if os.name != "nt":
            path.chmod(0o600)
        assert load_password_file(str(path)) == "secret-pass"

    def test_crlf_and_no_trailing_newline(self, tmp_path: Path) -> None:
        """兼容 CRLF 与没有末尾换行的密码文件"""
        crlf = tmp_path / "crlf"
        crlf.write_text("secret-pass\r\n", encoding="utf-8")
        plain = tmp_path / "plain"
        plain.write_text("secret-pass", encoding="utf-8")
        if os.name != "nt":
            crlf.chmod(0o600)
            plain.chmod(0o600)
        assert load_password_file(str(crlf)) == "secret-pass"
        assert load_password_file(str(plain)) == "secret-pass"

    @pytest.mark.skipif(os.name == "nt", reason="POSIX 权限检查仅适用于 POSIX")
    def test_rejects_world_readable_file(self, tmp_path: Path) -> None:
        """POSIX 下权限过宽直接报错并要求 chmod 600"""
        path = tmp_path / "password"
        path.write_text("secret\n", encoding="utf-8")
        path.chmod(0o644)
        with pytest.raises(ValueError, match="chmod 600"):
            load_password_file(str(path))

    def test_windows_skips_permission_check(self, tmp_path: Path, monkeypatch) -> None:
        """Windows 跳过 POSIX 权限位检查"""
        path = tmp_path / "password"
        path.write_text("secret\n", encoding="utf-8")
        if os.name != "nt":
            path.chmod(0o644)
        monkeypatch.setattr("nas_photosync.target.webdav.sys.platform", "win32")
        assert load_password_file(str(path)) == "secret"

    def test_invalid_password_files(self, tmp_path: Path) -> None:
        """空路径、缺失、空文件与多行文件均报错"""
        with pytest.raises(ValueError, match="required"):
            load_password_file("  ")
        with pytest.raises(ValueError, match="does not exist"):
            load_password_file(str(tmp_path / "missing"))
        empty = tmp_path / "empty"
        empty.write_text("", encoding="utf-8")
        multi = tmp_path / "multi"
        multi.write_text("one\ntwo\n", encoding="utf-8")
        if os.name != "nt":
            empty.chmod(0o600)
            multi.chmod(0o600)
        with pytest.raises(ValueError, match="empty"):
            load_password_file(str(empty))
        with pytest.raises(ValueError, match="single line"):
            load_password_file(str(multi))

    def test_stat_and_read_errors(self, tmp_path: Path, monkeypatch) -> None:
        """stat 或读取失败转换为清晰的配置错误"""
        path = tmp_path / "password"
        path.write_text("secret\n", encoding="utf-8")
        if os.name != "nt":
            path.chmod(0o600)
        with (
            patch.object(Path, "is_file", return_value=True),
            patch.object(Path, "stat", side_effect=OSError("stat failed")),
        ):
            with pytest.raises(ValueError, match="cannot stat password file"):
                load_password_file(str(path))
        with patch.object(Path, "open", side_effect=OSError("read failed")):
            with pytest.raises(ValueError, match="cannot read password file"):
                load_password_file(str(path))


class TestNormalizeUrl:
    """WebDAV URL 校验与规范化"""

    def test_valid_https_urls(self) -> None:
        """有效 HTTPS URL 去掉末尾斜杠并保留路径前缀"""
        assert (
            normalize_webdav_url(
                "https://nas.example.test:5006/", allow_insecure_http=False
            )
            == "https://nas.example.test:5006"
        )
        assert (
            normalize_webdav_url(
                "https://nas.example.test/dav//", allow_insecure_http=False
            )
            == "https://nas.example.test/dav"
        )

    def test_http_requires_explicit_allow(self) -> None:
        """HTTP 默认拒绝，显式允许后可用"""
        with pytest.raises(ValueError, match="allow_insecure_http"):
            normalize_webdav_url(
                "http://nas.example.test:5005", allow_insecure_http=False
            )
        assert (
            normalize_webdav_url(
                "http://nas.example.test:5005/", allow_insecure_http=True
            )
            == "http://nas.example.test:5005"
        )

    def test_rejects_invalid_urls(self) -> None:
        """各种非法 URL 形式给出明确错误"""
        cases = [
            ("", "required"),
            ("ftp://nas.example.test", "http:// or https://"),
            ("https://", "no host"),
            ("https://user:pass@nas.example.test", "must not include credentials"),
            ("https://nas.example.test?x=1", "query"),
            ("https://nas.example.test#frag", "query"),
            ("https://nas.example.test/../evil", "segments"),
            ("https://nas.example.test:bad", "invalid"),
            ("https://[bad", "invalid"),
        ]
        for url, match in cases:
            with pytest.raises(ValueError, match=match):
                normalize_webdav_url(url, allow_insecure_http=False)


class TestValidateCaFile:
    """CA 文件校验"""

    def test_empty_returns_empty_string(self) -> None:
        """未配置 ca_file 时返回空字符串"""
        assert validate_ca_file("") == ""

    def test_valid_file_returns_expanded_path(self, tmp_path: Path) -> None:
        """可读非空文件返回展开后的路径"""
        ca_file = tmp_path / "ca.pem"
        ca_file.write_text("CERT\n", encoding="utf-8")
        assert validate_ca_file(str(ca_file)) == str(ca_file)

    def test_invalid_ca_files(self, tmp_path: Path, monkeypatch) -> None:
        """缺失、空文件与读取失败均报错"""
        with pytest.raises(ValueError, match="does not exist"):
            validate_ca_file(str(tmp_path / "missing.pem"))
        empty = tmp_path / "empty.pem"
        empty.write_text("", encoding="utf-8")
        with pytest.raises(ValueError, match="empty"):
            validate_ca_file(str(empty))
        ca_file = tmp_path / "ca.pem"
        ca_file.write_text("CERT\n", encoding="utf-8")
        with patch.object(Path, "open", side_effect=OSError("denied")):
            with pytest.raises(ValueError, match="cannot read ca_file"):
                validate_ca_file(str(ca_file))


class TestWebDAVConfigAndBackend:
    """配置模型与后端骨架"""

    def test_password_not_in_repr(self, tmp_path: Path) -> None:
        """配置 repr 不泄露密码"""
        config = _make_config(tmp_path)
        assert "secret" not in repr(config)

    def test_backend_capabilities_and_noop_methods(self, tmp_path: Path) -> None:
        """能力声明与无副作用方法符合设计"""
        config = _make_config(tmp_path, case_sensitive=False)
        backend = WebDAVBackend(config)
        caps = backend.capabilities
        assert caps.atomic_no_overwrite is True
        assert caps.atomic_replace is True
        assert caps.remote_hash is False
        assert caps.remote_fsync is False
        assert caps.recursive_list is True
        assert caps.mtime is True
        assert caps.remote_shell is False
        assert caps.case_sensitive is False
        assert backend.temp_dir == ".temp"
        assert backend.remote_sync_available is False
        assert backend.check_known_host() is True
        assert backend.run_script("echo hi", 5) is None
        assert backend.run_sync(["a"]) is None
        assert backend.sync_paths(["a"]) is None
        with pytest.raises(TargetUnsupportedError, match="shell"):
            backend.run_shell("echo hi")
        with pytest.raises(TargetUnsupportedError, match="SFTP"):
            backend.run_sftp_batch(["ls"], 5)

    def test_backend_rejects_missing_dependency(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """构造后端时缺失 httpx 抛出明确错误"""

        def missing() -> object:
            raise WebDAVExtraMissingError("missing extra")

        monkeypatch.setattr("nas_photosync.target.webdav.load_httpx", missing)
        with pytest.raises(WebDAVExtraMissingError):
            WebDAVBackend(_make_config(tmp_path))

    def test_pending_protocol_methods_raise(self, tmp_path: Path) -> None:
        """Phase 1 尚未实现的协议方法统一抛出 NotImplementedError"""
        backend = WebDAVBackend(_make_config(tmp_path))
        calls = [
            lambda: backend.ensure_dir("/photos"),
            lambda: backend.list_files("/photos"),
            lambda: backend.read_text("/photos/a"),
            lambda: backend.write_text_atomic("/photos/a", "x"),
            lambda: backend.delete_file("/photos/a"),
            lambda: backend.exists("/photos/a"),
            lambda: backend.hash_files("/photos"),
            lambda: backend.test_connection(),
            lambda: backend.probe_writable("/photos"),
            lambda: backend.upload(Path("a"), "/photos/a", 10),
            lambda: backend.upload_many([(Path("a"), "/photos/a")], 10),
            lambda: backend.place_no_overwrite("/photos/.temp/a", "/photos/a"),
            lambda: backend.remote_size("/photos/a"),
            lambda: backend.sha256("/photos/a"),
            lambda: backend.remove_temp_files(["a"]),
            lambda: backend.remove_temp_chunk(["'a'"]),
            lambda: backend.cleanup_stale_temp("/photos/.temp", 1),
            lambda: backend.file_exists("/photos/a"),
            lambda: backend.upload_one_sftp(Path("a"), "/photos/a", 10),
        ]
        for call in calls:
            with pytest.raises(NotImplementedError):
                call()
