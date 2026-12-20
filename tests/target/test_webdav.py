"""
WebDAV 目标后端配置辅助与骨架测试

覆盖可选依赖加载、密码文件校验、URL 规范化、CA 文件校验、能力声明与
Phase 1 的协议方法占位行为。
"""

from __future__ import annotations

import errno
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
        assert backend.temp_dir == ".temp"
        assert backend.remote_sync_available is False
        assert backend.check_known_host() is True
        assert backend.run_script("echo hi", 5) is None
        assert backend.run_sync(["a"]) is None
        assert backend.sync_paths(["a"]) is None
        with pytest.raises(TargetUnsupportedError, match="shell"):
            backend.run_shell("echo hi")
        with pytest.raises(TargetUnsupportedError, match="remote exiftool"):
            backend.run_exiftool("/photos", 5)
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
