"""WebDAV 目标后端配置辅助与骨架测试

覆盖可选依赖加载、密码文件校验、URL 规范化、CA 文件校验、能力声明与
Phase 1 的协议方法占位行为。"""

from __future__ import annotations

import errno
import hashlib
import os
import ssl
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest

from nas_photosync.target.contracts import (
    TARGET_UNKNOWN,
    TARGET_UNWRITABLE,
    TARGET_WRITABLE,
    TargetAuthError,
    TargetNotFoundError,
    TargetPermissionError,
    TargetUnavailableError,
    TargetUnsupportedError,
)
from nas_photosync.target.uploader import UploadEngine, UploadItem
from nas_photosync.target.webdav import (
    WebDAVBackend,
    WebDAVConfig,
    WebDAVExtraMissingError,
    _content_length,
    _encode_remote_path,
    _is_tls_error,
    _map_http_status,
    _parse_dav_xml,
    _parse_http_date,
    httpx_available,
    load_httpx,
    load_password_file,
    normalize_remote_path,
    normalize_webdav_url,
    validate_ca_file,
)
from tests.target.webdav_fake import (
    PASSWORD,
    USERNAME,
    FakeWebDAVServer,
    FakeWebDAVState,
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
        # 使用二进制写入，避免 Windows 文本模式把已有的 \r\n 再转换成 \r\r\n
        crlf.write_bytes(b"secret-pass\r\n")
        plain = tmp_path / "plain"
        plain.write_bytes(b"secret-pass")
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

    def test_open_and_read_errors(self, tmp_path: Path) -> None:
        """安全打开或读取失败转换为清晰的配置错误"""
        path = tmp_path / "password"
        path.write_text("secret\n", encoding="utf-8")
        if os.name != "nt":
            path.chmod(0o600)
        with patch(
            "nas_photosync.target.webdav.open_regular_file",
            side_effect=OSError("open failed"),
        ):
            with pytest.raises(ValueError, match="cannot read password file"):
                load_password_file(str(path))
        with patch(
            "nas_photosync.target.webdav.os.fdopen",
            side_effect=OSError("read failed"),
        ):
            with pytest.raises(ValueError, match="cannot read password file"):
                load_password_file(str(path))

    def test_directory_is_not_a_password_file(self, tmp_path: Path) -> None:
        """目录路径按“不存在或不是普通文件”拒绝"""
        with pytest.raises(ValueError, match="does not exist or is not a regular file"):
            load_password_file(str(tmp_path))

    def test_fstat_error_is_reported(self, tmp_path: Path) -> None:
        """打开后 fstat 失败转换为配置错误"""
        path = tmp_path / "password"
        path.write_text("secret\n", encoding="utf-8")
        if os.name != "nt":
            path.chmod(0o600)
        real_fstat = os.fstat
        calls = {"count": 0}

        def flaky_fstat(fd: int):
            """首次调用放行给 open_regular_file，第二次模拟失败"""
            calls["count"] += 1
            if calls["count"] == 1:
                return real_fstat(fd)
            raise OSError("fstat failed")

        with patch("nas_photosync.target.webdav.os.fstat", side_effect=flaky_fstat):
            with pytest.raises(ValueError, match="cannot read password file"):
                load_password_file(str(path))

    def test_invalid_utf8_content_is_rejected(self, tmp_path: Path) -> None:
        """非 UTF-8 密码文件报错且不泄露内容"""
        path = tmp_path / "password"
        path.write_bytes(b"\xff\xfe")
        if os.name != "nt":
            path.chmod(0o600)
        with pytest.raises(ValueError, match="cannot read password file"):
            load_password_file(str(path))

    @pytest.mark.skipif(os.name == "nt", reason="POSIX 符号链接测试")
    def test_rejects_symlink(self, tmp_path: Path) -> None:
        """符号链接密码文件直接拒绝，不跟随到目标文件"""
        target = tmp_path / "real-password"
        target.write_text("secret\n", encoding="utf-8")
        target.chmod(0o600)
        link = tmp_path / "password-link"
        link.symlink_to(target)
        with pytest.raises(ValueError, match="password file must not be a symlink"):
            load_password_file(str(link))

    def test_rejects_eloop_symlink_error(self, tmp_path: Path, monkeypatch) -> None:
        """O_NOFOLLOW 的 ELOOP 错误映射为固定的符号链接文案"""
        path = tmp_path / "password"
        path.write_text("secret\n", encoding="utf-8")

        def raise_eloop(*args, **kwargs):
            """模拟 Linux O_NOFOLLOW 打开符号链接时的 ELOOP"""
            raise OSError(errno.ELOOP, "Too many levels of symbolic links")

        monkeypatch.setattr(
            "nas_photosync.target.webdav.open_regular_file", raise_eloop
        )
        with pytest.raises(ValueError, match="password file must not be a symlink"):
            load_password_file(str(path))

    @pytest.mark.skipif(os.name == "nt", reason="POSIX 父级符号链接测试")
    def test_rejects_symlink_parent_directory(self, tmp_path: Path) -> None:
        """密码文件位于符号链接父目录时拒绝"""
        real_dir = tmp_path / "real"
        real_dir.mkdir()
        password = real_dir / "password"
        password.write_text("secret\n", encoding="utf-8")
        password.chmod(0o600)
        link_dir = tmp_path / "linked"
        link_dir.symlink_to(real_dir, target_is_directory=True)
        with pytest.raises(ValueError, match="password file must not be a symlink"):
            load_password_file(str(link_dir / "password"))

    @pytest.mark.skipif(os.name == "nt", reason="POSIX 属主检查")
    def test_rejects_wrong_owner(self, tmp_path: Path, monkeypatch) -> None:
        """POSIX 下属主不是当前用户时拒绝读取"""
        path = tmp_path / "password"
        path.write_text("secret\n", encoding="utf-8")
        path.chmod(0o600)
        monkeypatch.setattr(
            "nas_photosync.target.webdav.os.geteuid", lambda: os.getuid() + 1
        )
        with pytest.raises(ValueError, match="owned by uid"):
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

    @pytest.mark.parametrize(
        "url",
        [
            "https://user:topsecret@nas.example.test:bad",
            "https://user:topsecret",
            "https://user:pass@nas.example.test:bad:topsecret",
            "ftp://user:topsecret@nas.example.test",
            "https://user:topsecret@nas.example.test/../evil",
            "https://user:topsecret@",
            "https://user:topsecret@[bad",
        ],
    )
    def test_error_messages_do_not_echo_credentials(self, url: str) -> None:
        """非法 URL 的错误信息使用固定文案，不包含凭据或底层异常文本"""
        with pytest.raises(ValueError) as excinfo:
            normalize_webdav_url(url, allow_insecure_http=False)
        message = str(excinfo.value)
        assert "topsecret" not in message
        assert "user:topsecret" not in message
        assert url not in message
        assert "Port could not" not in message
        assert excinfo.value.__cause__ is None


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
        assert backend.check_known_host() is True
        assert backend.sync_paths(["a"]) is None
        with pytest.raises(TargetUnsupportedError, match="remote exiftool"):
            backend.run_exiftool("/photos", 5)
        for legacy in (
            "temp_dir",
            "remote_sync_available",
            "run_script",
            "run_sync",
            "run_shell",
            "run_sftp_batch",
            "upload_one_sftp",
            "remove_temp_chunk",
            "file_exists",
        ):
            assert not hasattr(backend, legacy)

    def test_backend_rejects_missing_dependency(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """构造后端时缺失 httpx 抛出明确错误"""

        def missing() -> object:
            raise WebDAVExtraMissingError("missing extra")

        monkeypatch.setattr("nas_photosync.target.webdav.load_httpx", missing)
        with pytest.raises(WebDAVExtraMissingError):
            WebDAVBackend(_make_config(tmp_path))

    def test_backend_close_releases_client(self, tmp_path: Path) -> None:
        """close() 委托给内部客户端"""
        backend = WebDAVBackend(_make_config(tmp_path))
        with patch.object(backend._client, "close") as close:
            backend.close()
        close.assert_called_once()


def test_password_file_permission_error_directory_detection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """打开失败且路径是目录或 is_dir 失败时给出对应错误"""
    path = tmp_path / "password"
    path.write_text("secret\n", encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o600)

    def deny_open(*args, **kwargs):
        """模拟权限拒绝"""
        raise OSError(errno.EACCES, "permission denied")

    with patch("nas_photosync.target.webdav.open_regular_file", deny_open):
        with pytest.raises(ValueError, match="does not exist or is not a regular file"):
            load_password_file(str(tmp_path))

        real_is_dir = Path.is_dir

        def broken_is_dir(self: Path) -> bool:
            """模拟 is_dir 失败"""
            if self == path:
                raise OSError("stat failed")
            return real_is_dir(self)

        monkeypatch.setattr(Path, "is_dir", broken_is_dir)
        with pytest.raises(ValueError, match="cannot read password file"):
            load_password_file(str(path))


SHOULD_SKIP_OPENSSL = (
    os.name == "nt"
    or subprocess.run(
        ["sh", "-c", "command -v openssl"],
        capture_output=True,
        check=False,
    ).returncode
    != 0
)


@dataclass
class StubResponse:
    """用于直接注入后端内部方法的轻量响应对象"""

    status_code: int
    content: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """补齐预检查需要的响应头访问方法"""
        self.headers = {key.lower(): value for key, value in self.headers.items()}


@pytest.fixture
def make_backend(tmp_path: Path) -> Callable[..., WebDAVBackend]:
    """构造连接 fake 服务端的 WebDAV 后端工厂，测试结束时关闭连接"""
    created: list[WebDAVBackend] = []

    def factory(
        server: FakeWebDAVServer,
        *,
        suffix: str = "",
        username: str = USERNAME,
        password: str = PASSWORD,
        **overrides: object,
    ) -> WebDAVBackend:
        """创建指向指定 fake 服务端的后端"""
        password_file = tmp_path / f"password-{len(created)}.txt"
        password_file.write_text(password + "\n", encoding="utf-8")
        if os.name != "nt":
            password_file.chmod(0o600)
        values: dict[str, object] = {
            "url": server.url + suffix,
            "username": username,
            "password": load_password_file(str(password_file)),
            "allow_insecure_http": True,
        }
        values.update(overrides)
        backend = WebDAVBackend(WebDAVConfig(**values))  # type: ignore[arg-type]
        created.append(backend)
        return backend

    yield factory
    for backend in created:
        backend.close()


def _sha256(content: bytes) -> str:
    """计算测试内容 SHA-256"""
    return hashlib.sha256(content).hexdigest()


class TestPathAndDateHelpers:
    """路径规范化、URL 编码与 HTTP 日期解析"""

    def test_normalize_remote_path(self) -> None:
        """相对路径自动补斜杠，重复斜杠合并"""
        assert normalize_remote_path("Photos//2026-12/") == "/Photos/2026-12"
        assert normalize_remote_path("/") == "/"

    @pytest.mark.parametrize(
        ("raw", "match"),
        [
            ("", "must not be empty"),
            ("/Photos/\x00a", "NUL"),
            ("/Photos/../etc", "\\.\\."),
            ("/Photos/./a", "\\."),
        ],
    )
    def test_normalize_remote_path_rejects(self, raw: str, match: str) -> None:
        """空路径、NUL 与路径穿越均拒绝"""
        with pytest.raises(ValueError, match=match):
            normalize_remote_path(raw)

    def test_encode_remote_path(self) -> None:
        """逐段 UTF-8 URL 编码保留斜杠"""
        assert _encode_remote_path("/") == "/"
        assert (
            _encode_remote_path("/Photos/中文 空间 #1.txt")
            == "/Photos/%E4%B8%AD%E6%96%87%20%E7%A9%BA%E9%97%B4%20%231.txt"
        )

    def test_parse_http_date(self) -> None:
        """HTTP-date 解析成功/缺失/非法/朴素时间"""
        assert _parse_http_date("Wed, 16 Dec 2026 00:00:00 GMT") is not None
        assert _parse_http_date(None) is None
        assert _parse_http_date("   ") is None
        assert _parse_http_date("not-a-date") is None
        assert _parse_http_date("Wed, 16 Dec 2026 00:00:00") is not None

    def test_parse_http_date_none_result(self, monkeypatch) -> None:
        """解析函数返回 None 时保持缺失"""
        monkeypatch.setattr(
            "nas_photosync.target.webdav.parsedate_to_datetime",
            lambda _value: None,
        )
        assert _parse_http_date("Wed, 16 Dec 2026 00:00:00 GMT") is None


class TestXmlAndErrors:
    """DAV XML 解析与 HTTP 状态映射"""

    def test_parse_dav_xml_properties_and_privileges(self) -> None:
        """解析大小、mtime、集合与权限属性"""
        xml = b"""<?xml version="1.0"?>
        <D:multistatus xmlns:D="DAV:">
          <D:sync-token>token</D:sync-token>
          <D:response>
            <D:href>/Photos/</D:href>
            <D:propstat>
              <D:unknown-child/>
              <D:prop>
                <D:resourcetype><D:collection/><D:other/></D:resourcetype>
                <D:getcontentlength>bad</D:getcontentlength>
              </D:prop>
              <D:status>HTTP/1.1 200 OK</D:status>
            </D:propstat>
          </D:response>
          <D:response>
            <D:href>/Photos/a.jpg</D:href>
            <D:propstat>
              <D:status>HTTP/1.1 200 OK</D:status>
              <D:prop>
                <D:resourcetype/>
                <D:getcontentlength>12</D:getcontentlength>
                <D:getlastmodified>Wed, 16 Dec 2026 00:00:00 GMT</D:getlastmodified>
                <D:unknown/>
              </D:prop>
            </D:propstat>
            <D:propstat>
              <D:prop><D:getcontentlength>99</D:getcontentlength></D:prop>
              <D:status>HTTP/1.1 404 Not Found</D:status>
            </D:propstat>
            <D:propstat>
              <D:status>HTTP/1.1 403 Forbidden</D:status>
            </D:propstat>
            <D:unknown-child/>
          </D:response>
          <D:response>
            <D:href>/Photos/privilege</D:href>
            <D:propstat>
              <D:prop>
                <D:current-user-privilege-set>
                  <D:privilege><D:read/></D:privilege>
                  <D:privilege/>
                  <D:privilege><D:write-content/></D:privilege>
                </D:current-user-privilege-set>
              </D:prop>
            </D:propstat>
          </D:response>
          <D:response>
            <D:prop><D:resourcetype/></D:prop>
          </D:response>
          <D:response>
            <D:href>   </D:href>
          </D:response>
        </D:multistatus>"""
        entries = _parse_dav_xml(xml)
        assert len(entries) == 3
        assert entries[0].is_collection is True
        assert entries[0].has_size is False
        assert entries[1].size == 12
        assert entries[1].has_size is True
        assert entries[1].mtime is not None
        assert entries[2].has_privilege_set is True
        assert entries[2].privileges == frozenset({"read", "write-content"})

    def test_parse_dav_xml_invalid_mtime_and_negative_size(self) -> None:
        """非法 mtime 与负大小均降级"""
        xml = b"""<D:multistatus xmlns:D="DAV:">
        <D:response>
          <D:href>/a</D:href>
          <D:propstat>
            <D:prop>
              <D:getcontentlength>-5</D:getcontentlength>
              <D:getlastmodified>bad</D:getlastmodified>
            </D:prop>
          </D:propstat>
        </D:response></D:multistatus>"""
        entry = _parse_dav_xml(xml)[0]
        assert entry.has_size is False
        assert entry.mtime is None

    def test_parse_dav_xml_malformed(self) -> None:
        """畸形 XML 抛出明确错误"""
        with pytest.raises(TargetUnavailableError, match="malformed XML"):
            _parse_dav_xml(b"<not-xml")

    def test_parse_dav_xml_unexpected_root(self) -> None:
        """非 multistatus 根元素不被当作空目录"""
        with pytest.raises(TargetUnavailableError, match="unexpected XML root"):
            _parse_dav_xml(b"<D:foo xmlns:D='DAV:'/>")

    def test_map_http_status(self) -> None:
        """各关键状态码映射到对应异常类型"""
        assert isinstance(_map_http_status(401, "GET", "/a"), TargetAuthError)
        assert isinstance(_map_http_status(403, "GET", "/a"), TargetPermissionError)
        not_found = _map_http_status(404, "GET", "/a")
        assert isinstance(not_found, TargetUnavailableError)
        assert "404" in str(not_found)
        assert isinstance(_map_http_status(405, "MOVE", "/a"), TargetUnsupportedError)
        assert isinstance(_map_http_status(501, "MOVE", "/a"), TargetUnsupportedError)
        for status, match in [
            (302, "redirect"),
            (400, "rejected"),
            (409, "rejected"),
            (413, "too large"),
            (507, "insufficient storage"),
            (500, "server error"),
            (418, "HTTP 418"),
        ]:
            error = _map_http_status(status, "GET", "/a")
            assert isinstance(error, TargetUnavailableError)
            assert match in str(error)

    def test_is_tls_error(self) -> None:
        """TLS 错误与普通网络错误区分"""
        assert _is_tls_error(ssl.SSLError("boom")) is True
        assert _is_tls_error(RuntimeError("certificate verify failed")) is True
        inner = ssl.SSLError("inner")
        outer = RuntimeError("connect failed")
        outer.__cause__ = inner
        assert _is_tls_error(outer) is True
        assert _is_tls_error(RuntimeError("connection refused")) is False
        loop = RuntimeError("plain")
        loop.__cause__ = loop
        assert _is_tls_error(loop) is False


class TestClientAuthAndTransport:
    """认证协商、路径前缀、重定向与错误映射"""

    def test_auto_basic_auth_and_prefix_path(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """auto 模式首次 401 后选择 Basic 并缓存"""
        state = FakeWebDAVState(prefix="/dav")
        state.add_file("/dav/Photos/中文 空间 #1.jpg", b"data")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server, suffix="/dav")
            files = backend.list_files("/Photos")
            assert [item.path for item in files] == ["中文 空间 #1.jpg"]
            assert backend._client._auth_kind == "basic"
            assert any(
                method == "PROPFIND" and raw == "/dav/Photos"
                for method, raw in state.raw_requests
            )
            assert backend._client._auth is not None

    def test_url_encoding_in_raw_request(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """特殊字符路径按段编码后发出"""
        state = FakeWebDAVState()
        state.add_file("/Photos/中文 空间 #1.jpg", b"data")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            assert backend.read_text("/Photos/中文 空间 #1.jpg") == "data"
            encoded = [raw for method, raw in state.raw_requests if method == "GET"]
            assert encoded
            assert "%E4%B8%AD%E6%96%87%20%E7%A9%BA%E9%97%B4%20%231.jpg" in encoded[0]

    def test_explicit_basic_and_digest(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """显式 basic/digest 直接工作"""
        state = FakeWebDAVState(auth_scheme="basic")
        state.add_file("/Photos/a.txt", b"ok")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server, auth="basic")
            assert backend.read_text("/Photos/a.txt") == "ok"

        digest_state = FakeWebDAVState(auth_scheme="digest")
        digest_state.add_file("/Photos/a.txt", b"ok")
        with FakeWebDAVServer(digest_state) as server:
            backend = make_backend(server, auth="digest")
            assert backend.read_text("/Photos/a.txt") == "ok"

    def test_auto_digest_negotiation(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """auto 模式遇到 Digest 挑战选择 DigestAuth"""
        state = FakeWebDAVState(auth_scheme="digest")
        state.add_file("/Photos/a.txt", b"ok")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server, auth="auto")
            assert backend.read_text("/Photos/a.txt") == "ok"
            assert backend._client._auth_kind == "digest"

    def test_auto_unknown_auth_scheme(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """auto 模式遇到不支持的挑战抛出认证错误"""
        state = FakeWebDAVState(auth_scheme="unknown")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server, auth="auto")
            with pytest.raises(TargetAuthError, match="no supported scheme"):
                backend.exists("/Photos")

    def test_no_auth_server_allows_auto(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """服务端不要求认证时 auto 保持无认证也可用"""
        state = FakeWebDAVState(auth_scheme="none")
        state.add_file("/Photos/a.txt", b"ok")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server, auth="auto")
            assert backend.read_text("/Photos/a.txt") == "ok"
            assert backend._client._auth is None

    def test_wrong_password_maps_to_auth_error(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """错误密码返回 401 映射为 TargetAuthError"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server, password="wrong")
            with pytest.raises(TargetAuthError, match="HTTP 401"):
                backend.ensure_dir("/Photos")

    def test_redirect_is_rejected(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """3xx 不跟随并给出修正 URL 的提示"""
        state = FakeWebDAVState()
        state.redirect = True
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            with pytest.raises(TargetUnavailableError, match="redirect"):
                backend.exists("/Photos")

    def test_connection_failure_maps_to_unavailable(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """连接失败映射为 TargetUnavailableError"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            port = server.port
        # 服务已关闭，连接被拒绝
        config = WebDAVConfig(
            url=f"http://127.0.0.1:{port}",
            username=USERNAME,
            password=PASSWORD,
            allow_insecure_http=True,
        )
        backend = WebDAVBackend(config)
        try:
            with pytest.raises(TargetUnavailableError, match="failed"):
                backend.exists("/Photos")
        finally:
            backend.close()

    def test_ca_file_parse_error(self, tmp_path: Path) -> None:
        """ca_file 无法解析时构造后端给出清晰错误"""
        ca_file = tmp_path / "bad.pem"
        ca_file.write_text("NOT A CERT\n", encoding="utf-8")
        config = WebDAVConfig(
            url="https://127.0.0.1:1",
            username=USERNAME,
            password=PASSWORD,
            ca_file=str(ca_file),
        )
        with pytest.raises(ValueError, match="failed to load WebDAV ca_file"):
            WebDAVBackend(config)

    def test_missing_httpx_at_backend_construction(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """构造后端时延迟加载失败给出 extra 提示"""
        config = WebDAVConfig(
            url="http://127.0.0.1:1",
            username=USERNAME,
            password=PASSWORD,
            allow_insecure_http=True,
        )

        def missing() -> object:
            raise WebDAVExtraMissingError("missing")

        monkeypatch.setattr("nas_photosync.target.webdav.load_httpx", missing)
        with pytest.raises(WebDAVExtraMissingError, match="missing"):
            WebDAVBackend(config)

    def test_use_env_proxy_and_sni_extensions(self, tmp_path: Path) -> None:
        """use_env_proxy 与 tls_server_name 传入底层 httpx 客户端/扩展"""
        config = WebDAVConfig(
            url="https://127.0.0.1:1",
            username=USERNAME,
            password=PASSWORD,
            tls_server_name="nas-host",
            use_env_proxy=True,
        )
        backend = WebDAVBackend(config)
        try:
            assert backend._client._client._trust_env is True  # type: ignore[attr-defined]
            assert backend._client._extensions() == {"sni_hostname": "nas-host"}
        finally:
            backend.close()

    def test_timeout_exception_mapping(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """请求与流式下载超时映射为 TargetUnavailableError"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)

            def raise_timeout(*args: object, **kwargs: object) -> object:
                raise httpx.ReadTimeout("slow")

            with patch.object(
                backend._client._client, "stream", side_effect=raise_timeout
            ):
                with pytest.raises(TargetUnavailableError, match="timed out"):
                    backend.exists("/Photos")
            with patch.object(
                backend._client._client, "stream", side_effect=raise_timeout
            ):
                with pytest.raises(TargetUnavailableError, match="timed out"):
                    list(backend._client.iter_content("/Photos/a"))

            with patch.object(
                backend._client._client, "stream", side_effect=raise_timeout
            ):
                with pytest.raises(TargetUnavailableError, match="timed out"):
                    backend.ensure_dir("/Photos")
            with patch.object(
                backend._client._client,
                "stream",
                side_effect=TimeoutError("native timeout"),
            ):
                with pytest.raises(TargetUnavailableError, match="timed out"):
                    backend.ensure_dir("/Another")

            class TimeoutStream:
                """模拟解压/读取阶段抛出原生 TimeoutError 的流"""

                def __enter__(self) -> Any:
                    """返回带失败迭代器的伪响应"""
                    response = StubResponse(200)
                    response.iter_bytes = self.iter_bytes  # type: ignore[attr-defined]
                    return response

                def __exit__(self, *exc_info: object) -> None:
                    """退出上下文"""
                    return None

                def iter_bytes(self, _chunk_size: int) -> Any:
                    """迭代时抛出 TimeoutError"""
                    raise TimeoutError("read timeout")

            with patch.object(
                backend._client._client,
                "stream",
                side_effect=lambda *a, **k: TimeoutStream(),
            ):
                with pytest.raises(TargetUnavailableError, match="timed out"):
                    list(backend._client.iter_content("/Photos/a"))

    def test_tls_exception_mapping(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """TLS 异常映射为 TargetAuthError"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)

            def raise_tls(*args: object, **kwargs: object) -> object:
                raise httpx.ConnectError("certificate verify failed")

            with patch.object(backend._client._client, "stream", side_effect=raise_tls):
                with pytest.raises(TargetAuthError, match="TLS verification"):
                    backend.exists("/Photos")

            with patch.object(backend._client._client, "stream", side_effect=raise_tls):
                with pytest.raises(TargetAuthError, match="TLS verification"):
                    list(backend._client.iter_content("/Photos/a"))

            with patch.object(backend._client._client, "stream", side_effect=raise_tls):
                with pytest.raises(TargetAuthError, match="TLS verification"):
                    backend.ensure_dir("/Photos")
            with patch.object(
                backend._client._client,
                "stream",
                side_effect=httpx.ConnectError("network down"),
            ):
                with pytest.raises(TargetUnavailableError, match="failed"):
                    backend.ensure_dir("/Another")

    @pytest.mark.skipif(SHOULD_SKIP_OPENSSL, reason="需要 openssl 生成测试证书")
    def test_tls_untrusted_trusted_and_server_name(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """自签证书默认拒绝，ca_file 信任，tls_server_name 覆盖 SAN"""
        cert_path = tmp_path / "cert.pem"
        key_path = tmp_path / "key.pem"
        generated = subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-keyout",
                str(key_path),
                "-out",
                str(cert_path),
                "-days",
                "1",
                "-nodes",
                "-subj",
                "/CN=nas-host",
                "-addext",
                "subjectAltName=DNS:nas-host",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        if generated.returncode != 0:
            pytest.skip(f"无法生成测试证书: {generated.stderr}")

        state = FakeWebDAVState()
        state.add_file("/Photos/a.txt", b"ok")
        server = FakeWebDAVServer(state)
        server.wrap_tls(str(cert_path), str(key_path))
        with server:
            https_url = f"https://127.0.0.1:{server.port}"
            untrusted = WebDAVBackend(
                WebDAVConfig(
                    url=https_url,
                    username=USERNAME,
                    password=PASSWORD,
                )
            )
            try:
                with pytest.raises(TargetAuthError):
                    untrusted.exists("/Photos/a.txt")
            finally:
                untrusted.close()

            trusted = WebDAVBackend(
                WebDAVConfig(
                    url=https_url,
                    username=USERNAME,
                    password=PASSWORD,
                    ca_file=str(cert_path),
                    tls_server_name="nas-host",
                )
            )
            try:
                assert trusted.read_text("/Photos/a.txt") == "ok"
            finally:
                trusted.close()

            wrong_name = WebDAVBackend(
                WebDAVConfig(
                    url=https_url,
                    username=USERNAME,
                    password=PASSWORD,
                    ca_file=str(cert_path),
                )
            )
            try:
                with pytest.raises(TargetAuthError):
                    wrong_name.exists("/Photos/a.txt")
            finally:
                wrong_name.close()

            insecure = WebDAVBackend(
                WebDAVConfig(
                    url=https_url,
                    username=USERNAME,
                    password=PASSWORD,
                    verify_tls=False,
                )
            )
            try:
                assert insecure.read_text("/Photos/a.txt") == "ok"
            finally:
                insecure.close()


class TestReadAndDirectoryOperations:
    """ensure_dir、exists、list_files、读写信件与删除"""

    def test_ensure_dir_recursive_cached_and_405(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """递归 MKCOL、405 视为存在并缓存已确认目录"""
        state = FakeWebDAVState(prefix="/dav")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server, suffix="/dav")
            backend.ensure_dir("/")
            assert "/dav/Photos/2026-12" not in state.dirs
            backend.ensure_dir("/Photos/2026-12")
            assert "/dav/Photos/2026-12" in state.dirs
            count = len(state.requests)
            backend.ensure_dir("/Photos/2026-12")
            assert len(state.requests) == count
            backend.ensure_dir("/Photos")  # 已缓存或返回 405 均应成功
            assert len(state.requests) == count
            # 新后端对已存在目录收到 405 同样成功
            another = make_backend(server, suffix="/dav")
            another.ensure_dir("/Photos/2026-12")
            assert any(
                method == "MKCOL" and path == "/dav/Photos/2026-12"
                for method, path, _headers in state.requests
            )

    def test_ensure_dir_error_mapping(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """MKCOL 错误按状态码映射"""
        state = FakeWebDAVState()
        state.method_status_overrides["MKCOL"] = 403
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            with pytest.raises(TargetPermissionError):
                backend.ensure_dir("/Photos")

    def test_exists_variants(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """exists 区分 200/207、404、405/501 回退 HEAD 与错误"""
        state = FakeWebDAVState()
        state.add_file("/Photos/a.txt", b"ok")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            assert backend.exists("/Photos/a.txt") is True
            assert backend.exists("/Photos/missing") is False

            state.status_overrides[("PROPFIND", "/Photos/a.txt")] = 405
            assert backend.exists("/Photos/a.txt") is True
            state.status_overrides[("PROPFIND", "/Photos/missing")] = 501
            assert backend.exists("/Photos/missing") is False
            state.status_overrides[("PROPFIND", "/Photos/a.txt")] = 405
            state.status_overrides[("HEAD", "/Photos/a.txt")] = 403
            with pytest.raises(TargetPermissionError):
                backend.exists("/Photos/a.txt")
            del state.status_overrides[("PROPFIND", "/Photos/a.txt")]
            del state.status_overrides[("HEAD", "/Photos/a.txt")]
            state.status_overrides[("PROPFIND", "/Photos/a.txt")] = 403
            with pytest.raises(TargetPermissionError):
                backend.exists("/Photos/a.txt")
            state.status_overrides[("PROPFIND", "/Photos/a.txt")] = 401
            with pytest.raises(TargetAuthError):
                backend.exists("/Photos/a.txt")

    def test_list_files_recursive_filters_and_href_styles(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """递归列目录跳过 .temp，支持后缀过滤与多种 href 风格"""
        for style in (
            "encoded_absolute",
            "decoded_absolute",
            "absolute_url",
            "relative",
        ):
            state = FakeWebDAVState()
            state.href_style = style
            state.add_file("/Photos/a.jpg", b"a")
            state.add_file("/Photos/sub/b.jsonl", b"b")
            state.add_file("/Photos/.temp/hidden.jpg", b"h")
            state.add_file("/Photos/sub/.temp/nested.txt", b"n")
            with FakeWebDAVServer(state) as server:
                backend = make_backend(server)
                all_files = backend.list_files("/Photos")
                assert [item.path for item in all_files] == [
                    "a.jpg",
                    "sub/.temp/nested.txt",
                    "sub/b.jsonl",
                ]
                jsonl = backend.list_files("/Photos", suffix=".jsonl")
                assert [item.path for item in jsonl] == ["sub/b.jsonl"]

    def test_list_files_404_nested_404_and_errors(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """根 404 返回空，嵌套 404 跳过，其他错误与畸形 XML 抛出"""
        state = FakeWebDAVState()
        state.add_file("/Photos/a.jpg", b"a")
        state.add_dir("/Photos/sub")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            assert backend.list_files("/Missing") == []
            state.status_overrides[("PROPFIND", "/Photos/sub")] = 404
            assert [item.path for item in backend.list_files("/Photos")] == ["a.jpg"]
            del state.status_overrides[("PROPFIND", "/Photos/sub")]
            state.status_overrides[("PROPFIND", "/Photos")] = 500
            with pytest.raises(TargetUnavailableError):
                backend.list_files("/Photos")
            del state.status_overrides[("PROPFIND", "/Photos")]
            state.malformed_propfind = True
            with pytest.raises(TargetUnavailableError, match="malformed XML"):
                backend.list_files("/Photos")
            state.malformed_propfind = False
            state.unexpected_propfind_root = True
            with pytest.raises(TargetUnavailableError, match="unexpected XML"):
                backend.list_files("/Photos")

    def test_list_files_handles_missing_props_and_bad_hrefs(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """缺失 size/mtime 降级，非法/越界 href 给出明确错误"""
        state = FakeWebDAVState(prefix="/dav")
        state.omit_size = True
        state.omit_mtime = True
        state.add_file("/dav/Photos/a.jpg", b"abc")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server, suffix="/dav")
            files = backend.list_files("/Photos")
            assert files[0].size == 0
            assert files[0].mtime is None

        backend = WebDAVBackend(
            WebDAVConfig(
                url="http://127.0.0.1:1/dav",
                username=USERNAME,
                password=PASSWORD,
                allow_insecure_http=True,
            )
        )
        try:
            assert backend._remote_path_from_href("/dav", "/Photos") == "/"
            assert (
                backend._remote_path_from_href("./a.jpg", "/Photos") == "/Photos/a.jpg"
            )
            with pytest.raises(TargetUnavailableError, match="escapes"):
                backend._remote_path_from_href("/outside/a.jpg", "/Photos")
            with pytest.raises(TargetUnavailableError, match="invalid"):
                backend._remote_path_from_href("/dav/../evil", "/Photos")
        finally:
            backend.close()

    def test_list_files_duplicate_directory_entry(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """重复返回同一目录时只遍历一次"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            root_xml = b"""<D:multistatus xmlns:D="DAV:">
            <D:response><D:href>/Photos/</D:href>
              <D:propstat><D:prop><D:resourcetype><D:collection/></D:resourcetype>
              </D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat>
            </D:response>
            <D:response><D:href>/Photos/sub/</D:href>
              <D:propstat><D:prop><D:resourcetype><D:collection/></D:resourcetype>
              </D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat>
            </D:response>
            <D:response><D:href>/Photos/sub/</D:href>
              <D:propstat><D:prop><D:resourcetype><D:collection/></D:resourcetype>
              </D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat>
            </D:response></D:multistatus>"""
            sub_xml = b"""<D:multistatus xmlns:D="DAV:">
            <D:response><D:href>/Photos/sub/</D:href>
              <D:propstat><D:prop><D:resourcetype><D:collection/></D:resourcetype>
              </D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat>
            </D:response>
            <D:response><D:href>/Photos/sub/a.jpg</D:href>
              <D:propstat><D:prop><D:resourcetype/>
              <D:getcontentlength>1</D:getcontentlength></D:prop>
              <D:status>HTTP/1.1 200 OK</D:status></D:propstat>
            </D:response></D:multistatus>"""
            with patch.object(
                backend,
                "_propfind",
                side_effect=[StubResponse(207, root_xml), StubResponse(207, sub_xml)],
            ) as propfind:
                files = backend.list_files("/Photos")
            assert [item.path for item in files] == ["sub/a.jpg"]
            assert propfind.call_count == 2

    def test_list_files_rejects_outside_path(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """PROPFIND 返回越出当前目录的路径时中止"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            bad_xml = b"""<D:multistatus xmlns:D="DAV:">
            <D:response><D:href>/other/a.jpg</D:href>
            <D:propstat><D:prop><D:resourcetype/>
            <D:getcontentlength>1</D:getcontentlength></D:prop>
            <D:status>HTTP/1.1 200 OK</D:status></D:propstat>
            </D:response></D:multistatus>"""
            with patch.object(
                backend,
                "_propfind",
                return_value=StubResponse(207, bad_xml),
            ):
                with pytest.raises(TargetUnavailableError, match="outside"):
                    backend.list_files("/Photos")

    def test_read_text_success_invalid_utf8_and_errors(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """读取 UTF-8 文本、拒绝非法编码并按状态映射错误"""
        state = FakeWebDAVState()
        state.add_file("/Ledger/a.jsonl", "内容\n".encode())
        state.add_file("/Ledger/bad.jsonl", b"\xff\xfe")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            assert backend.read_text("/Ledger/a.jsonl") == "内容\n"
            with pytest.raises(TargetUnavailableError, match="invalid UTF-8"):
                backend.read_text("/Ledger/bad.jsonl")
            with pytest.raises(TargetUnavailableError, match="404"):
                backend.read_text("/Ledger/missing.jsonl")
            state.status_overrides[("GET", "/Ledger/a.jsonl")] = 403
            with pytest.raises(TargetPermissionError):
                backend.read_text("/Ledger/a.jsonl")

    def test_write_text_atomic_success_and_cleanup(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """PUT 临时文件 + MOVE Overwrite: T；失败清理临时文件"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            backend.ensure_dir("/Ledger/host-a")
            backend.write_text_atomic("/Ledger/host-a/seg.jsonl", "hello\n")
            assert state.files["/Ledger/host-a/seg.jsonl"] == b"hello\n"
            assert not [path for path in state.files if ".tmp." in path]
            move_headers = [
                headers for method, _path, headers in state.requests if method == "MOVE"
            ][-1]
            assert move_headers["Overwrite"] == "T"
            assert move_headers["Destination"].startswith("http://")
            assert move_headers["Destination"].endswith("/Ledger/host-a/seg.jsonl")

            # 根目录下的文件父目录为 "/"，不需要创建目录
            backend.write_text_atomic("/root.jsonl", "root\n")
            assert state.files["/root.jsonl"] == b"root\n"

            # PUT 失败时不应留下临时文件
            state.method_status_overrides["PUT"] = 500
            with pytest.raises(TargetUnavailableError):
                backend.write_text_atomic("/Ledger/host-a/fail.jsonl", "x")
            assert "/Ledger/host-a/fail.jsonl" not in state.files
            del state.method_status_overrides["PUT"]

            # MOVE 失败时清理已写入的临时文件
            state.method_status_overrides["MOVE"] = 500
            before = set(state.files)
            with pytest.raises(TargetUnavailableError):
                backend.write_text_atomic("/Ledger/host-a/fail2.jsonl", "x")
            assert set(state.files) == before
            del state.method_status_overrides["MOVE"]

    def test_delete_file_variants(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """DELETE 成功、404 视为成功、403/405 明确失败"""
        state = FakeWebDAVState()
        state.add_file("/Photos/a.txt", b"ok")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            backend.delete_file("/Photos/a.txt")
            assert "/Photos/a.txt" not in state.files
            backend.delete_file("/Photos/missing")
            state.method_status_overrides["DELETE"] = 403
            with pytest.raises(TargetPermissionError):
                backend.delete_file("/Photos/missing")
            state.method_status_overrides["DELETE"] = 405
            with pytest.raises(TargetUnsupportedError):
                backend.delete_file("/Photos/missing")


class TestHashConnectionAndPrivileges:
    """hash_files、test_connection 与 probe_writable"""

    def test_hash_files_filtering_and_streaming(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """按扩展名/时间/大小过滤后流式下载计算哈希"""
        state = FakeWebDAVState()
        old_time = time.time() - 10000
        state.add_file("/Photos/a.jpg", b"A" * 5, mtime=time.time())
        state.add_file("/Photos/b.jpg", b"B" * 50, mtime=old_time)
        state.add_file("/Photos/large.jpg", b"L" * 100, mtime=time.time())
        state.add_file("/Photos/c.txt", b"C", mtime=time.time())
        state.add_file("/Photos/.temp/tmp.jpg", b"T", mtime=time.time())
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            hashes = backend.hash_files(
                "/Photos",
                nice=10,
                ionice_class=2,
                extensions=[".JPG"],
                since=time.time() - 100,
                max_size=10,
            )
            assert hashes == {"a.jpg": _sha256(b"A" * 5)}
            assert backend.sha256("/Photos/c.txt") == _sha256(b"C")

    def test_hash_files_skip_404_and_abort_errors(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """单文件 404 跳过；5xx/403/断连必须中止"""
        state = FakeWebDAVState()
        state.add_file("/Photos/a.jpg", b"a")
        state.add_file("/Photos/b.jpg", b"b")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            state.status_overrides[("GET", "/Photos/a.jpg")] = 404
            assert backend.hash_files("/Photos") == {"b.jpg": _sha256(b"b")}
            del state.status_overrides[("GET", "/Photos/a.jpg")]
            state.status_overrides[("GET", "/Photos/a.jpg")] = 403
            with pytest.raises(TargetPermissionError):
                backend.hash_files("/Photos")
            state.status_overrides[("GET", "/Photos/a.jpg")] = 500
            with pytest.raises(TargetUnavailableError):
                backend.hash_files("/Photos")
            del state.status_overrides[("GET", "/Photos/a.jpg")]
            state.fail_get_after["/Photos/a.jpg"] = 0
            with pytest.raises(TargetUnavailableError):
                backend.hash_files("/Photos")

    def test_sha256_failures_return_none(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """sha256 在缺失/错误/非法路径时返回 None"""
        state = FakeWebDAVState()
        state.add_file("/Photos/a.jpg", b"a")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            assert backend.sha256("/Photos/missing") is None
            state.status_overrides[("GET", "/Photos/a.jpg")] = 500
            assert backend.sha256("/Photos/a.jpg") is None
            assert backend.sha256("/Photos/../evil") is None

    def test_test_connection_variants(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """test_connection 成功/认证失败/畸形 XML/非成功状态"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            assert backend.test_connection() is True
            assert backend.last_connection_error is None

            wrong = make_backend(server, password="wrong")
            assert wrong.test_connection() is False
            assert wrong.last_connection_error is not None
            assert "401" in wrong.last_connection_error

            state.malformed_propfind = True
            assert backend.test_connection() is False
            assert backend.last_connection_error is not None
            assert "malformed XML" in backend.last_connection_error
            state.malformed_propfind = False

            state.status_overrides[("PROPFIND", "/")] = 403
            assert backend.test_connection() is False
            assert backend.last_connection_error is not None
            assert "403" in backend.last_connection_error
            del state.status_overrides[("PROPFIND", "/")]

    def test_probe_writable_variants(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """权限集推断 writable/unwritable/unknown 及祖先回退"""
        state = FakeWebDAVState()
        state.add_dir("/Photos")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)

            state.privilege_set = ["read", "write"]
            assert backend.probe_writable("/Photos/missing/new") == TARGET_WRITABLE

            state.privilege_set = ["read"]
            assert backend.probe_writable("/Photos") == TARGET_UNWRITABLE
            state.privilege_set = []
            assert backend.probe_writable("/Photos") == TARGET_UNWRITABLE

            state.privilege_set = None
            assert backend.probe_writable("/Photos") == TARGET_UNKNOWN
            state.privilege_set = ["read", "write"]
            state.privilege_propstat_error = True
            assert backend.probe_writable("/Photos") == TARGET_UNKNOWN
            state.privilege_propstat_error = False

            state.status_overrides[("PROPFIND", "/")] = 404
            assert backend.probe_writable("/") == TARGET_UNKNOWN
            del state.status_overrides[("PROPFIND", "/")]

            state.status_overrides[("PROPFIND", "/Photos")] = 500
            assert backend.probe_writable("/Photos") == TARGET_UNKNOWN
            del state.status_overrides[("PROPFIND", "/Photos")]

            state.malformed_propfind = True
            assert backend.probe_writable("/Photos") == TARGET_UNKNOWN
            state.malformed_propfind = False

            with patch.object(
                backend,
                "_propfind",
                side_effect=TargetUnavailableError("boom"),
            ):
                assert backend.probe_writable("/Photos") == TARGET_UNKNOWN

            xml = b"""<D:multistatus xmlns:D="DAV:">
            <D:response><D:href>../evil</D:href>
            <D:propstat><D:prop><D:current-user-privilege-set>
            <D:privilege><D:write/></D:privilege>
            </D:current-user-privilege-set></D:prop></D:propstat>
            </D:response>
            <D:response><D:href>/Other</D:href>
            <D:propstat><D:prop><D:current-user-privilege-set>
            <D:privilege><D:write/></D:privilege>
            </D:current-user-privilege-set></D:prop></D:propstat>
            </D:response></D:multistatus>"""
            with patch.object(
                backend,
                "_propfind",
                return_value=StubResponse(207, xml),
            ):
                assert backend.probe_writable("/Photos") == TARGET_UNKNOWN


class TestUploadAndPlace:
    """流式上传、不覆盖放置与上传引擎集成"""

    def test_upload_streams_content_with_length(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """上传显式携带 Content-Length 且内容完整"""
        state = FakeWebDAVState()
        state.add_dir("/Photos/.temp")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            local = tmp_path / "big.bin"
            content = b"0123456789" * 200_000
            local.write_bytes(content)
            ok, error = backend.upload(local, "/Photos/.temp/big.bin", 10)
            assert ok is True
            assert error is None
            assert state.files["/Photos/.temp/big.bin"] == content
            put_headers = [
                headers for method, _path, headers in state.requests if method == "PUT"
            ][0]
            assert put_headers["Content-Length"] == str(len(content))

    def test_upload_failures_and_cleanup(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """上传 413、超时、缺失本地文件与非法路径返回结构化失败"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            local = tmp_path / "a.bin"
            local.write_bytes(b"payload")
            state.put_limit = 2
            ok, error = backend.upload(local, "/Photos/.temp/a.bin", 10)
            assert ok is False
            assert error is not None and "413" in error
            assert any(method == "DELETE" for method, _p, _h in state.requests)
            state.put_limit = None

            ok, error = backend.upload(local, "/Photos/.temp/a.bin", 0)
            assert ok is False
            assert error is not None and "timeout" in error.lower()

            ok, error = backend.upload(
                tmp_path / "missing.bin", "/Photos/.temp/a.bin", 10
            )
            assert ok is False and error is not None
            ok, error = backend.upload(local, "/Photos/../evil", 10)
            assert ok is False and error is not None

    def test_upload_many(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """upload_many 顺序上传并在首错停止"""
        state = FakeWebDAVState()
        state.add_dir("/Photos/.temp")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            first = tmp_path / "a.bin"
            second = tmp_path / "b.bin"
            first.write_bytes(b"a")
            second.write_bytes(b"bb")
            ok, error = backend.upload_many(
                [(first, "/Photos/.temp/a.bin"), (second, "/Photos/.temp/b.bin")],
                10,
            )
            assert (ok, error) == (True, None)
            assert state.files["/Photos/.temp/a.bin"] == b"a"
            assert state.files["/Photos/.temp/b.bin"] == b"bb"

            missing = tmp_path / "missing.bin"
            ok, error = backend.upload_many(
                [(first, "/Photos/.temp/c.bin"), (missing, "/Photos/.temp/d.bin")],
                10,
            )
            assert ok is False and error is not None
            assert "/Photos/.temp/c.bin" in state.files
            assert backend.upload_many([], 10) == (True, None)

    def test_place_no_overwrite_outcomes(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """新放置、已存在、412 竞态、错误与预检查异常"""
        state = FakeWebDAVState()
        state.add_dir("/Photos/.temp")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            local = tmp_path / "a.bin"
            local.write_bytes(b"new")
            assert backend.upload(local, "/Photos/.temp/a.bin", 10)[0] is True
            status, error = backend.place_no_overwrite(
                "/Photos/.temp/a.bin", "/Photos/a.bin"
            )
            assert (status, error) == ("new", None)
            assert state.files["/Photos/a.bin"] == b"new"
            assert "/Photos/.temp/a.bin" not in state.files

            state.add_file("/Photos/existing.bin", b"old")
            before = len(state.requests)
            status, error = backend.place_no_overwrite(
                "/Photos/.temp/a.bin", "/Photos/existing.bin"
            )
            assert (status, error) == ("exists", None)
            assert state.files["/Photos/existing.bin"] == b"old"
            assert not any(
                method == "MOVE" for method, _path, _headers in state.requests[before:]
            )

            state.method_status_overrides["MOVE"] = 412
            status, error = backend.place_no_overwrite(
                "/Photos/.temp/a.bin", "/Photos/race.bin"
            )
            assert (status, error) == ("exists", None)
            del state.method_status_overrides["MOVE"]

            state.method_status_overrides["MOVE"] = 405
            status, error = backend.place_no_overwrite(
                "/Photos/.temp/a.bin", "/Photos/race.bin"
            )
            assert status == "error" and error is not None and "not supported" in error
            state.method_status_overrides["MOVE"] = 500
            status, error = backend.place_no_overwrite(
                "/Photos/.temp/a.bin", "/Photos/race.bin"
            )
            assert status == "error" and error is not None and "500" in error
            del state.method_status_overrides["MOVE"]

            with patch.object(
                backend, "exists", side_effect=TargetUnavailableError("check failed")
            ):
                status, error = backend.place_no_overwrite(
                    "/Photos/.temp/a.bin", "/Photos/race.bin"
                )
            assert status == "error" and error == "check failed"

            with patch.object(
                backend._client,
                "request",
                side_effect=TargetUnavailableError("MOVE timed out"),
            ):
                status, error = backend.place_no_overwrite(
                    "/Photos/.temp/a.bin", "/Photos/race.bin"
                )
            assert status == "error" and error == "MOVE timed out"

            status, error = backend.place_no_overwrite(
                "/Photos/../bad", "/Photos/race.bin"
            )
            assert status == "error" and error is not None

    def test_place_timeout_after_success_is_new(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """MOVE 实际成功但响应超时，探测后按 new 处理并传递超时"""
        state = FakeWebDAVState()
        state.add_file("/Photos/.temp/a.bin", b"new")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            original = backend._client.request
            move_timeouts: list[object] = []

            def fake_request(method, remote_path, **kwargs):
                """真实执行 MOVE 后模拟响应超时"""
                if method == "MOVE":
                    move_timeouts.append(kwargs.get("timeout"))
                    original(method, remote_path, **kwargs)
                    raise TargetUnavailableError("MOVE timed out")
                return original(method, remote_path, **kwargs)

            with patch.object(backend._client, "request", side_effect=fake_request):
                status, error = backend.place_no_overwrite(
                    "/Photos/.temp/a.bin",
                    "/Photos/a.bin",
                    timeout=12.5,
                )
            assert (status, error) == ("new", None)
            assert state.files["/Photos/a.bin"] == b"new"
            assert "/Photos/.temp/a.bin" not in state.files
            assert move_timeouts == [12.5]

    def test_place_uncertain_probe_quadrants(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """MOVE 不确定后按最终/临时状态分类 retry、exists 与 error"""
        state = FakeWebDAVState()
        state.add_file("/Photos/.temp/retry.bin", b"new")
        state.add_file("/Photos/.temp/exists.bin", b"new")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            original = backend._client.request

            def fake_request(method, remote_path, **kwargs):
                """MOVE 前失败；exists 场景模拟并发目标出现"""
                if method == "MOVE":
                    if remote_path.endswith("/exists.bin"):
                        state.add_file("/Photos/exists.bin", b"concurrent")
                    raise TargetUnavailableError("MOVE timed out")
                return original(method, remote_path, **kwargs)

            with patch.object(backend._client, "request", side_effect=fake_request):
                status, error = backend.place_no_overwrite(
                    "/Photos/.temp/retry.bin", "/Photos/retry.bin"
                )
                assert status == "retry"
                assert error == "MOVE timed out"
                assert "/Photos/.temp/retry.bin" in state.files
                assert "/Photos/retry.bin" not in state.files

                status, error = backend.place_no_overwrite(
                    "/Photos/.temp/exists.bin", "/Photos/exists.bin"
                )
                assert (status, error) == ("exists", None)
                assert state.files["/Photos/exists.bin"] == b"concurrent"
                assert "/Photos/.temp/exists.bin" in state.files

                status, error = backend.place_no_overwrite(
                    "/Photos/.temp/missing.bin", "/Photos/missing.bin"
                )
                assert status == "error"
                assert error == "MOVE timed out"

    def test_place_5xx_probe_retry_and_probe_failure(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """503 经探测返回 retry；探测失败返回 error 且不猜测成功"""
        state = FakeWebDAVState()
        state.add_file("/Photos/.temp/a.bin", b"new")
        state.method_status_overrides["MOVE"] = 503
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            status, error = backend.place_no_overwrite(
                "/Photos/.temp/a.bin", "/Photos/a.bin"
            )
            assert status == "retry"
            assert error is not None and "503" in error

            del state.method_status_overrides["MOVE"]
            original_request = backend._client.request

            def fail_move(method, remote_path, **kwargs):
                """模拟 MOVE 超时"""
                if method == "MOVE":
                    raise TargetUnavailableError("MOVE timed out")
                return original_request(method, remote_path, **kwargs)

            with (
                patch.object(backend._client, "request", side_effect=fail_move),
                patch.object(
                    backend,
                    "_exists_with_timeout",
                    side_effect=[
                        False,
                        TargetUnavailableError("probe failed"),
                    ],
                ),
            ):
                status, error = backend.place_no_overwrite(
                    "/Photos/.temp/a.bin", "/Photos/a.bin"
                )
            assert status == "error"
            assert error is not None
            assert "MOVE timed out" in error
            assert "无法确认" in error

    def test_place_move_auth_error_does_not_probe(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """MOVE 明确认证错误时直接返回 error，不探测不重试"""
        state = FakeWebDAVState()
        state.add_file("/Photos/.temp/a.bin", b"new")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            original = backend._client.request

            def fail_auth(method, remote_path, **kwargs):
                """MOVE 时抛出认证错误"""
                if method == "MOVE":
                    raise TargetAuthError("auth expired")
                return original(method, remote_path, **kwargs)

            with patch.object(backend._client, "request", side_effect=fail_auth):
                status, error = backend.place_no_overwrite(
                    "/Photos/.temp/a.bin", "/Photos/a.bin"
                )
            assert status == "error"
            assert error == "auth expired"

    def test_upload_engine_integration(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """UploadEngine 首次上传、hash 校验、冲突复用与哈希后缀"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            first = tmp_path / "first.JPG"
            first_content = b"first-photo"
            first.write_bytes(first_content)
            engine = UploadEngine(
                backend,
                "/Photos",
                verify_mode="size",
                host_id="host-a",
                run_id="run1",
            )
            item = UploadItem(
                local_path=first,
                remote_name="2026-12/first.JPG",
                size=len(first_content),
                content_hash=_sha256(first_content),
                expected_size=len(first_content),
                expected_mtime_ns=first.stat().st_mtime_ns,
            )
            outcomes = engine.upload_files_batch_detailed([item])
            assert len(outcomes) == 1
            assert outcomes[0].success is True
            assert outcomes[0].verification == "size"
            assert state.files["/Photos/2026-12/first.JPG"] == first_content
            assert not any(path.startswith("/Photos/.temp/") for path in state.files)

            # 相同内容重试：复用最终文件，不重复下载以外的覆盖
            engine_hash = UploadEngine(
                backend,
                "/Photos",
                verify_mode="hash",
                host_id="host-a",
                run_id="run2",
            )
            reused = engine_hash.upload_files_batch_detailed([item])[0]
            assert reused.success is True
            assert reused.existing is True
            assert reused.verification == "hash"

            # 同名不同内容：生成哈希后缀，原文件保持不变
            second = tmp_path / "second.JPG"
            second_content = b"second-photo-different"
            second.write_bytes(second_content)
            conflict = UploadItem(
                local_path=second,
                remote_name="2026-12/first.JPG",
                size=len(second_content),
                content_hash=_sha256(second_content),
                expected_size=len(second_content),
                expected_mtime_ns=second.stat().st_mtime_ns,
            )
            outcome = engine_hash.upload_files_batch_detailed([conflict])[0]
            assert outcome.success is True
            assert outcome.remote_name == (
                f"2026-12/first__{_sha256(second_content)[:8]}.JPG"
            )
            assert state.files["/Photos/2026-12/first.JPG"] == first_content

    def test_upload_engine_server_ignores_overwrite_f(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """服务端忽略 Overwrite: F 时预检查仍阻止覆盖已有文件"""
        state = FakeWebDAVState(honor_overwrite_f=False)
        state.add_file("/Photos/2026-12/a.JPG", b"existing")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            local = tmp_path / "a.JPG"
            content = b"different-content"
            local.write_bytes(content)
            engine = UploadEngine(
                backend,
                "/Photos",
                verify_mode="size",
                host_id="host-a",
                run_id="run1",
            )
            item = UploadItem(
                local_path=local,
                remote_name="2026-12/a.JPG",
                size=len(content),
                content_hash=_sha256(content),
                expected_size=len(content),
                expected_mtime_ns=local.stat().st_mtime_ns,
            )
            outcome = engine.upload_files_batch_detailed([item])[0]
            assert outcome.success is True
            assert state.files["/Photos/2026-12/a.JPG"] == b"existing"
            assert outcome.remote_name != "2026-12/a.JPG"

    def test_upload_engine_move_timeout_marks_failure(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """MOVE 超时返回 error 且不覆盖最终路径"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            local = tmp_path / "a.JPG"
            content = b"photo"
            local.write_bytes(content)
            original_request = backend._client.request

            def fail_move(method: str, remote_path: str, **kwargs: Any) -> Any:
                if method == "MOVE":
                    raise TargetUnavailableError("WebDAV MOVE timed out")
                return original_request(method, remote_path, **kwargs)

            backend._client.request = fail_move  # type: ignore[method-assign]
            engine = UploadEngine(
                backend,
                "/Photos",
                verify_mode="size",
                host_id="host-a",
                run_id="run1",
            )
            item = UploadItem(
                local_path=local,
                remote_name="a.JPG",
                size=len(content),
                content_hash=_sha256(content),
                expected_size=len(content),
                expected_mtime_ns=local.stat().st_mtime_ns,
            )
            outcome = engine.upload_files_batch_detailed([item])[0]
            assert outcome.success is False
            assert outcome.error is not None
            assert "timed out" in outcome.error
            assert "/Photos/a.JPG" not in state.files
            assert not any(path.startswith("/Photos/.temp/") for path in state.files)


class TestRemoteSizeAndTempCleanup:
    """remote_size、临时文件删除与过期清理"""

    def test_remote_size_variants(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """HEAD、PROPFIND 回退、缺失/非法/错误处理"""
        state = FakeWebDAVState()
        state.add_file("/Photos/a.bin", b"12345")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            assert backend.remote_size("/Photos/a.bin") == 5
            assert backend.remote_size("/Photos/missing") is None

            state.status_overrides[("HEAD", "/Photos/a.bin")] = 500
            assert backend.remote_size("/Photos/a.bin") is None
            del state.status_overrides[("HEAD", "/Photos/a.bin")]

            state.omit_head_content_length = True
            assert backend.remote_size("/Photos/a.bin") == 5
            state.omit_size = True
            assert backend.remote_size("/Photos/a.bin") is None
            state.omit_size = False

            state.status_overrides[("HEAD", "/Photos/a.bin")] = 405
            assert backend.remote_size("/Photos/a.bin") == 5
            del state.status_overrides[("HEAD", "/Photos/a.bin")]
            state.status_overrides[("PROPFIND", "/Photos/a.bin")] = 404
            assert backend.remote_size("/Photos/a.bin") is None
            del state.status_overrides[("PROPFIND", "/Photos/a.bin")]

            state.malformed_propfind = True
            state.omit_head_content_length = True
            assert backend.remote_size("/Photos/a.bin") is None
            state.malformed_propfind = False
            other_xml = b"""<D:multistatus xmlns:D="DAV:">
            <D:response><D:href>/Other</D:href>
              <D:propstat><D:prop><D:resourcetype/>
              <D:getcontentlength>5</D:getcontentlength></D:prop>
              <D:status>HTTP/1.1 200 OK</D:status></D:propstat>
            </D:response></D:multistatus>"""
            with patch.object(
                backend,
                "_propfind",
                return_value=StubResponse(207, other_xml),
            ):
                assert backend.remote_size("/Photos/a.bin") is None
            assert backend.remote_size("/Photos/../bad") is None

    def test_parse_size_text(self) -> None:
        """Content-Length 文本解析"""
        assert WebDAVBackend._parse_size_text(None) is None
        assert WebDAVBackend._parse_size_text("") is None
        assert WebDAVBackend._parse_size_text("abc") is None
        assert WebDAVBackend._parse_size_text("-1") is None
        assert WebDAVBackend._parse_size_text(" 12 ") == 12

    def test_remove_temp_files_filters_and_errors(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """仅删除合法 basename，404/错误不计数"""
        state = FakeWebDAVState()
        state.add_file("/Photos/.temp/a.jpg", b"a")
        state.add_file("/Photos/.temp/b.jpg", b"b")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            removed = backend.remove_temp_files(
                [
                    "a.jpg",
                    "..",
                    ".",
                    "",
                    "sub/b.jpg",
                    "sub\\b.jpg",
                    "nul\x00name",
                    "missing.jpg",
                    "b.jpg",
                ],
                temp_dir="/Photos/.temp",
            )
            assert removed == 2
            assert "/Photos/.temp/a.jpg" not in state.files
            assert "/Photos/.temp/b.jpg" not in state.files

            state.add_file("/Photos/.temp/c.jpg", b"c")
            state.status_overrides[("DELETE", "/Photos/.temp/c.jpg")] = 403
            assert backend.remove_temp_files(["c.jpg"], temp_dir="/Photos/.temp") == 0
            with patch.object(
                backend._client,
                "request",
                side_effect=TargetUnavailableError("boom"),
            ):
                assert (
                    backend.remove_temp_files(["a.jpg"], temp_dir="/Photos/.temp") == 0
                )

    def test_cleanup_stale_temp_variants(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """过期清理只删除可解析 mtime 的旧直接子文件"""
        state = FakeWebDAVState()
        old = time.time() - 48 * 3600
        recent = time.time()
        state.add_file("/Photos/.temp/old.jpg", b"old", mtime=old)
        state.add_file("/Photos/.temp/recent.jpg", b"recent", mtime=recent)
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            assert backend.cleanup_stale_temp("/Photos/.temp", 0) == 0
            assert backend.cleanup_stale_temp("/Missing/.temp", 1) == 0
            assert backend.cleanup_stale_temp("/Photos/.temp", 1) == 1
            assert "/Photos/.temp/old.jpg" not in state.files
            assert "/Photos/.temp/recent.jpg" in state.files

            state.status_overrides[("PROPFIND", "/Photos/.temp")] = 403
            assert backend.cleanup_stale_temp("/Photos/.temp", 1) == 0
            del state.status_overrides[("PROPFIND", "/Photos/.temp")]

            state.malformed_propfind = True
            assert backend.cleanup_stale_temp("/Photos/.temp", 1) == 0
            state.malformed_propfind = False
            assert backend.cleanup_stale_temp("/Photos/../bad", 1) == 0

            state.add_file("/Photos/.temp/fail.jpg", b"x", mtime=old)
            state.status_overrides[("DELETE", "/Photos/.temp/fail.jpg")] = 403
            assert backend.cleanup_stale_temp("/Photos/.temp", 1) == 0
            del state.status_overrides[("DELETE", "/Photos/.temp/fail.jpg")]

            state.omit_mtime = True
            assert backend.cleanup_stale_temp("/Photos/.temp", 1) == 0

    def test_cleanup_stale_temp_custom_entries(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """跳过集合、非直接子路径与非法 href"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            old = time.time() - 200_000
            from email.utils import formatdate

            date_text = formatdate(old, usegmt=True)
            xml = f"""<D:multistatus xmlns:D="DAV:">
            <D:response><D:href>/Photos/.temp/</D:href>
              <D:propstat><D:prop><D:resourcetype><D:collection/></D:resourcetype>
              </D:prop></D:propstat></D:response>
            <D:response><D:href>/Photos/.temp</D:href>
              <D:propstat><D:prop><D:resourcetype/>
              <D:getlastmodified>{date_text}</D:getlastmodified></D:prop></D:propstat>
            </D:response>
            <D:response><D:href>/Photos/.temp/nested/file.jpg</D:href>
              <D:propstat><D:prop><D:resourcetype/>
              <D:getlastmodified>{date_text}</D:getlastmodified></D:prop></D:propstat>
            </D:response>
            <D:response><D:href>/Photos/.temp/../bad.jpg</D:href>
              <D:propstat><D:prop><D:resourcetype/>
              <D:getlastmodified>{date_text}</D:getlastmodified></D:prop></D:propstat>
            </D:response>
            <D:response><D:href>/Photos/.temp/old.jpg</D:href>
              <D:propstat><D:prop><D:resourcetype/>
              <D:getlastmodified>{date_text}</D:getlastmodified></D:prop></D:propstat>
            </D:response></D:multistatus>""".encode()
            state.add_file("/Photos/.temp/old.jpg", b"old", mtime=old)
            with patch.object(
                backend,
                "_propfind",
                return_value=StubResponse(207, xml),
            ):
                assert backend.cleanup_stale_temp("/Photos/.temp", 1) == 1


class TestNoopUploadInterface:
    """兼容接口与无副作用方法"""

    def test_sync_paths_and_best_effort_delete(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """sync_paths 为无操作；清理删除失败只记录日志"""
        state = FakeWebDAVState()
        state.add_dir("/Photos/.temp")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            backend.sync_paths(["a"])
            assert backend.check_known_host() is True
            assert backend.capabilities.remote_shell is False

            with patch.object(
                backend,
                "delete_file",
                side_effect=TargetUnavailableError("cleanup failed"),
            ):
                backend._delete_best_effort("/Photos/.temp/a.bin")


class TestWebDAVDownloadFile:
    """流式下载到本地文件测试"""

    def test_download_success(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """成功下载写入本地文件并返回字节数"""
        state = FakeWebDAVState()
        state.add_file("/Photos/a.jpg", b"photo-data")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            destination = tmp_path / "downloads" / "a.jpg"
            assert backend.download_file("/Photos/a.jpg", destination) == 10
            assert destination.read_bytes() == b"photo-data"
            assert any(method == "GET" for method, _path, _headers in state.requests)

    def test_download_error_mapping_and_local_error(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """404/403/5xx 与本地写入错误正确传播，且兼容无 close 迭代器"""
        state = FakeWebDAVState()
        state.add_file("/Photos/a.jpg", b"abc")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            destination = tmp_path / "a.jpg"
            with pytest.raises(TargetNotFoundError):
                backend.download_file("/Photos/missing", destination)

            state.status_overrides[("GET", "/Photos/a.jpg")] = 403
            with pytest.raises(TargetPermissionError):
                backend.download_file("/Photos/a.jpg", destination)

            state.status_overrides[("GET", "/Photos/a.jpg")] = 500
            with pytest.raises(TargetUnavailableError):
                backend.download_file("/Photos/a.jpg", destination)

            directory = tmp_path / "as-dir"
            directory.mkdir()
            with pytest.raises(OSError):
                backend.download_file("/Photos/a.jpg", directory)

            monkeypatch.setattr(
                backend._client,
                "iter_content",
                lambda _path: iter([b"abc"]),
            )
            assert backend.download_file("/Photos/a.jpg", destination) == 3


class TestBase64AndStreamHelpers:
    """上传块读取和基础响应辅助"""

    def test_iter_upload_chunks_timeout(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """超时预算在流式块读取时生效"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            local = tmp_path / "a.bin"
            local.write_bytes(b"abc")
            with pytest.raises(TimeoutError):
                list(backend._iter_upload_chunks(local, 0.0))


class TestUploadSourceSecurity:
    """WebDAV 上传源文件符号链接与上传期变化检测"""

    @pytest.mark.skipif(os.name != "posix", reason="POSIX symlink semantics")
    def test_upload_rejects_symlink_source(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """符号链接源文件被拒绝且不写穿目标"""
        state = FakeWebDAVState()
        state.add_dir("/Photos/.temp")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            real = tmp_path / "real.bin"
            real.write_bytes(b"data")
            link = tmp_path / "link.bin"
            link.symlink_to(real)
            ok, error = backend.upload(link, "/Photos/.temp/a.bin", 10)
        assert ok is False and error is not None
        assert "/Photos/.temp/a.bin" not in state.files
        assert real.read_bytes() == b"data"

    def test_upload_detects_source_changed_during_stream(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
        monkeypatch,
    ) -> None:
        """从校验 fd 读取后若文件元数据变化则删除远端临时文件并失败"""
        state = FakeWebDAVState()
        state.add_dir("/Photos/.temp")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            local = tmp_path / "a.bin"
            local.write_bytes(b"payload")
            original = backend._iter_fd_chunks

            def mutating(fd: int, deadline: float):
                yield from original(fd, deadline)
                info = local.stat()
                os.utime(local, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))

            monkeypatch.setattr(backend, "_iter_fd_chunks", mutating)
            ok, error = backend.upload(local, "/Photos/.temp/a.bin", 10)
        assert ok is False
        assert "Local file changed during upload" in (error or "")
        assert "/Photos/.temp/a.bin" not in state.files

    def test_upload_fstat_failure_cleans_remote_temp(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
        monkeypatch,
    ) -> None:
        """打开源 fd 后 fstat 失败返回错误并清理远端临时文件"""
        state = FakeWebDAVState()
        state.add_dir("/Photos/.temp")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            local = tmp_path / "a.bin"
            local.write_bytes(b"payload")
            import nas_photosync.target.webdav as webdav_module

            real_fstat = webdav_module.os.fstat
            calls = 0

            def fail_second_fstat(fd: int):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise OSError("fstat failed")
                return real_fstat(fd)

            monkeypatch.setattr(webdav_module.os, "fstat", fail_second_fstat)
            ok, error = backend.upload(local, "/Photos/.temp/a.bin", 10)
        assert ok is False
        assert "fstat failed" in (error or "")
        assert "/Photos/.temp/a.bin" not in state.files


class TestWebDAVResourceLimits:
    """WebDAV 不可信响应大小、深度、条目与 XML 放大防护"""

    @staticmethod
    def _context(response: Any):
        """构造只有上下文协议的伪响应"""

        class Context:
            """最小上下文包装"""

            def __enter__(self) -> Any:
                """返回伪响应"""
                return response

            def __exit__(self, *exc_info: object) -> None:
                """退出上下文"""
                return None

        return Context()

    def test_parse_dav_xml_size_dtd_depth_elements_and_entries(
        self, monkeypatch, caplog
    ) -> None:
        """XML 字节上限、DTD/实体拒绝、深度/元素/条目上限均安全失败"""
        import logging

        import nas_photosync.target.webdav as webdav_module

        base = (
            b'<D:multistatus xmlns:D="DAV:">'
            b"<D:response><D:href>/a</D:href></D:response>"
            b"<D:response><D:href>/b</D:href></D:response>"
            b"</D:multistatus>"
        )
        with caplog.at_level(logging.ERROR):
            monkeypatch.setattr(webdav_module, "MAX_PROPFIND_XML_BYTES", 10)
            with pytest.raises(TargetUnavailableError, match="size limit"):
                _parse_dav_xml(base)
        assert "exceeds size limit" in caplog.text
        caplog.clear()

        monkeypatch.setattr(webdav_module, "MAX_PROPFIND_XML_BYTES", len(base) + 100)
        for payload, match in [
            (
                b'<!DOCTYPE x [<!ENTITY a "b">]><D:multistatus xmlns:D="DAV:"/>',
                "DTD",
            ),
            (
                b'<D:multistatus xmlns:D="DAV:"><!ENTITY a "b"/></D:multistatus>',
                "DTD",
            ),
        ]:
            with caplog.at_level(logging.ERROR):
                with pytest.raises(TargetUnavailableError, match=match):
                    _parse_dav_xml(payload)

        monkeypatch.setattr(webdav_module, "MAX_XML_DEPTH", 1)
        with pytest.raises(TargetUnavailableError, match="nesting depth"):
            _parse_dav_xml(base)

        monkeypatch.setattr(webdav_module, "MAX_XML_DEPTH", 100)
        monkeypatch.setattr(webdav_module, "MAX_XML_ELEMENTS", 1)
        with pytest.raises(TargetUnavailableError, match="element count"):
            _parse_dav_xml(base)

        monkeypatch.setattr(webdav_module, "MAX_XML_ELEMENTS", 1000)
        monkeypatch.setattr(webdav_module, "MAX_PROPFIND_ENTRIES", 1)
        with pytest.raises(TargetUnavailableError, match="too many entries"):
            _parse_dav_xml(base)

        assert _content_length(StubResponse(200)) is None
        assert (
            _content_length(StubResponse(200, headers={"Content-Length": "bad"}))
            is None
        )
        assert (
            _content_length(StubResponse(200, headers={"Content-Length": "12"})) == 12
        )

    def test_list_files_depth_and_total_entry_limits(
        self,
        make_backend: Callable[..., WebDAVBackend],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """目录遍历深度与总条目数超过上限时安全失败并记录英文日志"""
        import logging

        import nas_photosync.target.webdav as webdav_module

        state = FakeWebDAVState()
        state.add_file("/Photos/sub/a.jpg", b"a")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            monkeypatch.setattr(webdav_module, "MAX_PROPFIND_DEPTH", 0)
            with caplog.at_level(logging.ERROR):
                with pytest.raises(TargetUnavailableError, match="maximum depth"):
                    backend.list_files("/Photos")
            assert "exceeded maximum depth" in caplog.text
            caplog.clear()

            monkeypatch.setattr(webdav_module, "MAX_PROPFIND_DEPTH", 64)
            monkeypatch.setattr(webdav_module, "MAX_LISTED_ENTRIES", 1)
            with caplog.at_level(logging.ERROR):
                with pytest.raises(TargetUnavailableError, match="maximum entry count"):
                    backend.list_files("/Photos")
            assert "exceeded maximum entry count" in caplog.text

    def test_propfind_response_size_limit_in_client_and_xml(
        self,
        make_backend: Callable[..., WebDAVBackend],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """PROPFIND 流式读取按 Content-Length 与累计字节上限拒绝超大响应"""
        import logging

        import nas_photosync.target.webdav as webdav_module

        state = FakeWebDAVState()
        state.add_dir("/Photos")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            monkeypatch.setattr(webdav_module, "MAX_PROPFIND_XML_BYTES", 10)
            with caplog.at_level(logging.ERROR):
                with pytest.raises(TargetUnavailableError, match="exceeds size limit"):
                    backend.list_files("/Photos")
            assert "exceeds size limit" in caplog.text
            caplog.clear()

            monkeypatch.setattr(webdav_module, "MAX_PROPFIND_XML_BYTES", 1024)

            class ChunkedResponse:
                """无 Content-Length 且持续产出超大块的伪响应"""

                status_code = 207
                headers: dict[str, str] = {}

                def iter_bytes(self) -> Any:
                    """产出两个超过上限的小块"""
                    yield b"12345"
                    yield b"67890"

            with patch.object(
                backend._client._client,
                "stream",
                return_value=self._context(ChunkedResponse()),
            ):
                monkeypatch.setattr(webdav_module, "MAX_PROPFIND_XML_BYTES", 3)
                with caplog.at_level(logging.ERROR):
                    with pytest.raises(
                        TargetUnavailableError, match="exceeds size limit"
                    ):
                        backend.exists("/Photos")
            assert "exceeds size limit" in caplog.text

            monkeypatch.setattr(webdav_module, "MAX_PROPFIND_XML_BYTES", 1024)
            monkeypatch.setattr(webdav_module, "MAX_TEXT_RESPONSE_BYTES", 1024)
            response = backend._client.request(
                "PROPFIND",
                "/Photos",
                headers={"Depth": "0"},
                content=b"",
                max_response_bytes=1024,
            )
            assert response.close() is None

    def test_propfind_native_timeout_maps_to_unavailable(
        self, make_backend: Callable[..., WebDAVBackend]
    ) -> None:
        """有界 PROPFIND 流式读取阶段的原生 TimeoutError 映射为不可用"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            with patch.object(
                backend._client._client,
                "stream",
                side_effect=TimeoutError("socket timeout"),
            ):
                with pytest.raises(TargetUnavailableError, match="timed out"):
                    backend.exists("/Photos")

    def test_read_text_and_download_size_limits(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """账本文本与下载临时文件实际字节超过上限时安全失败"""
        import logging

        import nas_photosync.target.webdav as webdav_module

        state = FakeWebDAVState()
        state.add_file("/Ledger/a.jsonl", b"0123456789")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            monkeypatch.setattr(webdav_module, "MAX_TEXT_RESPONSE_BYTES", 4)
            with caplog.at_level(logging.ERROR):
                with pytest.raises(TargetUnavailableError, match="text response limit"):
                    backend.read_text("/Ledger/a.jsonl")
            assert "text response limit" in caplog.text
            caplog.clear()

            monkeypatch.setattr(webdav_module, "MAX_TEXT_RESPONSE_BYTES", 1024)
            with patch.object(
                backend._client, "iter_content", return_value=iter([b"ok"])
            ):
                assert backend.read_text("/Ledger/a.jsonl") == "ok"
            monkeypatch.setattr(webdav_module, "MAX_DOWNLOAD_BYTES", 4)
            destination = tmp_path / "a.bin"
            with caplog.at_level(logging.ERROR):
                with pytest.raises(TargetUnavailableError, match="exceeds size limit"):
                    backend.download_file("/Ledger/a.jsonl", destination)
            assert "exceeds size limit" in caplog.text
            caplog.clear()

            monkeypatch.setattr(webdav_module, "MAX_DOWNLOAD_BYTES", 1024)
            with caplog.at_level(logging.ERROR):
                with pytest.raises(
                    TargetUnavailableError, match="exceeded download size limit"
                ):
                    backend.download_file("/Ledger/a.jsonl", destination, max_bytes=4)
            assert "exceeded download size limit" in caplog.text
            assert destination.read_bytes() == b""

            class StreamingResponse:
                """无 Content-Length 且分块超过 max_bytes 的伪响应"""

                status_code = 200
                headers: dict[str, str] = {}

                def iter_bytes(self, _chunk_size: int) -> Any:
                    """产出一个超限块"""
                    yield b"ab"
                    yield b"cd"

            with patch.object(
                backend._client._client,
                "stream",
                return_value=self._context(StreamingResponse()),
            ):
                with caplog.at_level(logging.ERROR):
                    with pytest.raises(
                        TargetUnavailableError, match="exceeds size limit"
                    ):
                        list(
                            backend._client.iter_content("/Ledger/a.jsonl", max_bytes=3)
                        )
            assert "exceeds size limit" in caplog.text


class TestWebDAVRequestHardening:
    """非流式请求有界读取、解压防护与 XML 编码绕过"""

    def test_non_streaming_request_is_bounded_and_rejects_compression(
        self, make_backend: Callable[..., WebDAVBackend], monkeypatch, caplog
    ) -> None:
        """MKCOL/PUT/MOVE/DELETE 等默认走流式有界读取并拒绝压缩响应"""
        import logging

        import nas_photosync.target.webdav as webdav_module

        state = FakeWebDAVState()
        state.add_dir("/Photos")
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)

            class LargeResponse:
                status_code = 201
                headers = {"content-length": "10"}

                def iter_raw(self):
                    yield b"0123456789"

            with patch.object(
                backend._client._client,
                "stream",
                return_value=TestWebDAVResourceLimits._context(LargeResponse()),
            ):
                monkeypatch.setattr(webdav_module, "MAX_DEFAULT_RESPONSE_BYTES", 4)
                with caplog.at_level(logging.ERROR):
                    with pytest.raises(TargetUnavailableError, match="size limit"):
                        backend._client.request("MKCOL", "/Photos/new")
            assert "exceeds size limit" in caplog.text
            caplog.clear()

            class CompressedResponse:
                status_code = 201
                headers = {"content-encoding": "gzip"}

                def iter_raw(self):
                    yield b"compressed"

            with patch.object(
                backend._client._client,
                "stream",
                return_value=TestWebDAVResourceLimits._context(CompressedResponse()),
            ):
                with caplog.at_level(logging.ERROR):
                    with pytest.raises(
                        TargetUnavailableError, match="content encoding"
                    ):
                        backend._client.request("DELETE", "/Photos/x")
            assert "content encoding" in caplog.text

            assert backend._client._client.headers["accept-encoding"] == "identity"

    def test_xml_rejects_utf16_bom_and_non_utf8_declarations(
        self, monkeypatch, caplog
    ) -> None:
        """UTF-16/UTF-32、BOM、NUL 与非 UTF-8 声明在 DTD 检测前拒绝"""
        import logging

        base = (
            '<D:multistatus xmlns:D="DAV:">'
            "<D:response><D:href>/a</D:href></D:response>"
            "</D:multistatus>"
        )
        malicious = (
            '<?xml version="1.0" encoding="UTF-16"?>'
            '<!DOCTYPE x [<!ENTITY a "b">]>' + base
        )
        payloads = [
            (malicious.encode("utf-16"), "UTF-8"),
            (base.encode("utf-16le"), "NUL"),
            (base.encode("utf-16be"), "NUL"),
            (("\ufeff" + base).encode("utf-8"), "UTF-8"),  # UTF-8 BOM
            (
                ('<?xml version="1.0" encoding="ISO-8859-1"?>' + base).encode("utf-8"),
                "UTF-8",
            ),
            (b"\xff\xfe\x00", "UTF-8"),
            (b"\xff", "UTF-8"),
        ]
        for payload, match in payloads:
            with caplog.at_level(logging.ERROR):
                with pytest.raises(TargetUnavailableError, match=match):
                    _parse_dav_xml(payload)
        # 合法 UTF-8 声明仍可解析
        assert (
            len(
                _parse_dav_xml(f'<?xml version="1.0" encoding="UTF-8"?>{base}'.encode())
            )
            == 1
        )


def test_webdav_read_text_uses_smaller_sidecar_limit(
    make_backend: Callable[..., WebDAVBackend], monkeypatch, caplog
) -> None:
    """WebDAV `.sha256` 边车读取使用更小的 4 KiB 上限"""
    import logging

    import nas_photosync.target.webdav as webdav_module

    state = FakeWebDAVState()
    state.add_file("/Ledger/seg.jsonl.sha256", b"0123456789")
    with FakeWebDAVServer(state) as server:
        backend = make_backend(server)
        monkeypatch.setattr(webdav_module, "MAX_TEXT_RESPONSE_BYTES", 1024)
        monkeypatch.setattr(webdav_module, "MAX_SIDECAR_RESPONSE_BYTES", 4)
        with caplog.at_level(logging.ERROR):
            with pytest.raises(TargetUnavailableError, match="text response limit"):
                backend.read_text("/Ledger/seg.jsonl.sha256")
        assert "text response limit" in caplog.text


class TestWebDAVGetEncodingAndHead:
    """GET 流解压防护与 HEAD 大小语义"""

    def test_get_stream_rejects_non_identity_content_encoding(
        self,
        tmp_path: Path,
        make_backend: Callable[..., WebDAVBackend],
        caplog,
    ) -> None:
        """所有 GET 流拒绝 gzip 等非 identity 编码而不自动解压"""
        import logging

        state = FakeWebDAVState()
        state.add_file("/Photos/a.txt", b"hello")
        state.content_encoding = "gzip"
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            with caplog.at_level(logging.ERROR):
                with pytest.raises(TargetUnavailableError, match="content encoding"):
                    list(backend._client.iter_content("/Photos/a.txt"))
            assert "unsupported content encoding" in caplog.text
            with pytest.raises(TargetUnavailableError, match="content encoding"):
                backend.read_text("/Photos/a.txt")
            with pytest.raises(TargetUnavailableError, match="content encoding"):
                backend.download_file("/Photos/a.txt", tmp_path / "a.txt")
            assert backend.sha256("/Photos/a.txt") is None

    def test_get_stream_prefers_iter_raw_without_decompression(
        self, make_backend: Callable[..., WebDAVBackend]
    ) -> None:
        """GET 流优先使用 iter_raw 读取原始字节，不调用自动解压的 iter_bytes"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)

            class RawOnlyResponse:
                status_code = 200
                headers: dict[str, str] = {}

                def iter_raw(self, _chunk_size: int | None = None):
                    """产出一个原始字节块"""
                    yield b"raw-bytes"

                def iter_bytes(self, _chunk_size: int | None = None):
                    """不应被调用"""
                    raise AssertionError("iter_bytes must not be used")

            with patch.object(
                backend._client._client,
                "stream",
                return_value=TestWebDAVResourceLimits._context(RawOnlyResponse()),
            ):
                assert list(backend._client.iter_content("/Photos/a.txt")) == [
                    b"raw-bytes"
                ]

    def test_head_ignores_response_size_limit_for_large_file(
        self,
        make_backend: Callable[..., WebDAVBackend],
    ) -> None:
        """超过 64 KiB 默认响应上限的文件 HEAD/remote_size/exists 仍正常"""
        import nas_photosync.target.webdav as webdav_module

        size = webdav_module.MAX_DEFAULT_RESPONSE_BYTES + 1
        state = FakeWebDAVState()
        state.add_file("/Photos/big.bin", b"x" * size)
        with FakeWebDAVServer(state) as server:
            backend = make_backend(server)
            assert backend.remote_size("/Photos/big.bin") == size
            assert backend.exists("/Photos/big.bin") is True
            state.status_overrides[("PROPFIND", "/Photos/big.bin")] = 405
            assert backend.exists("/Photos/big.bin") is True
            head = backend._client.request("HEAD", "/Photos/big.bin")
            assert head.status_code == 200
            assert head.content == b""
            assert head.headers.get("content-length") == str(size)
