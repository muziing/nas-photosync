"""
WebDAV 实机探测脚本的基础测试

用内存 fake WebDAV 服务端验证探测脚本能够：
- 与 Basic 认证协商；
- 完成 PROPFIND/MKCOL/PUT/HEAD/GET/DELETE/MOVE 探测；
- 清理自己创建的探测目录；
- 在服务端忽略 MOVE Overwrite: F 时报告 FAIL；
- 拒绝权限过宽的密码文件。

真实 NAS 验收仍由 `docs/dev/test-plans/` 中的实机步骤完成，这里不访问真实 NAS。
"""

from __future__ import annotations

import os
import shutil
import ssl
import subprocess
import sys
import threading
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PROBE_SCRIPT = PROJECT_ROOT / "devtools" / "probes" / "webdav_probe.py"
DEV_SCRIPTS_AVAILABLE = PROBE_SCRIPT.is_file()
requires_probe_script = pytest.mark.skipif(
    not DEV_SCRIPTS_AVAILABLE,
    reason="devtools 不随 sdist 分发",
)


class FakeWebDAVState:
    """内存 WebDAV 状态：文件字节与目录集合"""

    def __init__(
        self,
        *,
        honor_overwrite_f: bool = True,
        malicious_header: bool = False,
    ) -> None:
        """初始化根目录与测试根目录"""
        self.lock = threading.Lock()
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = {"/", "/WebDAVTest"}
        self.honor_overwrite_f = honor_overwrite_f
        self.malicious_header = malicious_header
        self.request_count = 0

    def normalize(self, raw_path: str) -> str:
        """把 URL 路径解码并规范化为无尾斜杠的绝对路径"""
        decoded = unquote(raw_path)
        if not decoded.startswith("/"):
            decoded = "/" + decoded
        trimmed = decoded.rstrip("/")
        return trimmed or "/"

    def exists(self, path: str) -> bool:
        """判断文件或目录是否存在"""
        return path in self.files or path in self.dirs


def _make_handler(state: FakeWebDAVState):
    """生成绑定到共享状态的 HTTP 请求处理器"""

    class FakeWebDAVHandler(BaseHTTPRequestHandler):
        """最小 WebDAV 处理器，仅覆盖探测脚本使用的行为"""

        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            """禁用默认访问日志，保持测试输出干净"""
            del format, args

        def _send_empty(
            self, status: int, headers: dict[str, str] | None = None
        ) -> None:
            """发送空响应体"""
            self.send_response(status)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _send_bytes(
            self, status: int, body: bytes, headers: dict[str, str] | None = None
        ) -> None:
            """发送带响应体的响应"""
            self.send_response(status)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _authorized(self) -> bool:
            """校验 Basic 认证"""
            with state.lock:
                state.request_count += 1
            header = self.headers.get("Authorization", "")
            if header == "Basic dGVzdGVyOnNlY3JldA==":
                return True
            self._send_empty(401, {"WWW-Authenticate": 'Basic realm="fake-webdav"'})
            return False

        def _path(self) -> str:
            """当前请求目标对应的规范化路径"""
            return state.normalize(self.path)

        def do_OPTIONS(self) -> None:
            """OPTIONS 返回 DAV 与 Allow 头"""
            if not self._authorized():
                return
            dav_header = "1\x1b[31mFAKE\x1b[0m" if state.malicious_header else "1, 2"
            self._send_empty(
                200,
                {
                    "DAV": dav_header,
                    "Allow": "OPTIONS, PROPFIND, MKCOL, PUT, GET, HEAD, DELETE, MOVE",
                },
            )

        def do_PROPFIND(self) -> None:
            """按 Depth 返回 207 multistatus XML"""
            if not self._authorized():
                return
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length:
                self.rfile.read(length)
            path = self._path()
            with state.lock:
                if not state.exists(path):
                    self._send_empty(404)
                    return
                depth = self.headers.get("Depth", "infinity")
                targets = [path]
                if path in state.dirs and depth in {"1", "infinity"}:
                    prefix = "/" if path == "/" else path + "/"
                    for file_path in sorted(state.files):
                        if (
                            file_path.startswith(prefix)
                            and "/" not in file_path[len(prefix) :]
                        ):
                            targets.append(file_path)
                    for dir_path in sorted(state.dirs):
                        if dir_path == path:
                            continue
                        if (
                            dir_path.startswith(prefix)
                            and "/" not in dir_path[len(prefix) :]
                        ):
                            targets.append(dir_path)
                xml_body = _multistatus_xml(state, targets)
            self._send_bytes(207, xml_body, {"Content-Type": "application/xml"})

        def do_MKCOL(self) -> None:
            """创建单层集合"""
            if not self._authorized():
                return
            raw = self._path()
            with state.lock:
                if raw in state.dirs or raw in state.files:
                    self._send_empty(405)
                    return
                parent = raw.rsplit("/", 1)[0] or "/"
                if parent not in state.dirs:
                    self._send_empty(409)
                    return
                state.dirs.add(raw)
            self._send_empty(201)

        def do_PUT(self) -> None:
            """写入文件内容"""
            if not self._authorized():
                return
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(length)
            path = self._path()
            with state.lock:
                parent = path.rsplit("/", 1)[0] or "/"
                if parent not in state.dirs:
                    self._send_empty(409)
                    return
                state.files[path] = body
            self._send_empty(201)

        def do_GET(self) -> None:
            """返回文件内容"""
            if not self._authorized():
                return
            path = self._path()
            with state.lock:
                content = state.files.get(path)
            if content is None:
                self._send_empty(404)
                return
            self._send_bytes(200, content)

        def do_HEAD(self) -> None:
            """返回文件元信息"""
            if not self._authorized():
                return
            path = self._path()
            with state.lock:
                content = state.files.get(path)
            if content is None:
                self._send_empty(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()

        def do_DELETE(self) -> None:
            """递归删除目标文件或目录"""
            if not self._authorized():
                return
            path = self._path()
            with state.lock:
                if path in state.files:
                    del state.files[path]
                elif path in state.dirs:
                    prefix = path + "/"
                    for file_path in [
                        item for item in state.files if item.startswith(prefix)
                    ]:
                        del state.files[file_path]
                    for dir_path in [
                        item
                        for item in state.dirs
                        if item == path or item.startswith(prefix)
                    ]:
                        state.dirs.discard(dir_path)
                else:
                    self._send_empty(404)
                    return
            self._send_empty(204)

        def do_MOVE(self) -> None:
            """处理文件 MOVE 与 Overwrite 头"""
            if not self._authorized():
                return
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length:
                self.rfile.read(length)
            source = self._path()
            destination_header = self.headers.get("Destination", "")
            destination = state.normalize(urlsplit(destination_header).path)
            overwrite = self.headers.get("Overwrite", "T").upper()
            with state.lock:
                if source not in state.files:
                    self._send_empty(404)
                    return
                if destination in state.files or destination in state.dirs:
                    if overwrite == "F" and state.honor_overwrite_f:
                        self._send_empty(412)
                        return
                parent = destination.rsplit("/", 1)[0] or "/"
                if parent not in state.dirs:
                    self._send_empty(409)
                    return
                state.files[destination] = state.files.pop(source)
            self._send_empty(201)

    return FakeWebDAVHandler


def _multistatus_xml(state: FakeWebDAVState, targets: list[str]) -> bytes:
    """构造最小 PROPFIND multistatus 响应"""
    root = ET.Element("D:multistatus", {"xmlns:D": "DAV:"})
    for path in targets:
        response = ET.SubElement(root, "D:response")
        href = path if path == "/" else path + ("/" if path in state.dirs else "")
        ET.SubElement(response, "D:href").text = href
        propstat = ET.SubElement(response, "D:propstat")
        prop = ET.SubElement(propstat, "D:prop")
        resource_type = ET.SubElement(prop, "D:resourcetype")
        if path in state.dirs:
            ET.SubElement(resource_type, "D:collection")
        else:
            ET.SubElement(prop, "D:getcontentlength").text = str(len(state.files[path]))
            ET.SubElement(
                prop, "D:getlastmodified"
            ).text = "Wed, 16 Dec 2026 00:00:00 GMT"
        ET.SubElement(propstat, "D:status").text = "HTTP/1.1 200 OK"
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _start_server(
    state: FakeWebDAVState,
) -> tuple[ThreadingHTTPServer, threading.Thread]:
    """启动后台 fake WebDAV 服务"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _run_probe_script(
    url: str,
    password_file: Path,
    *,
    large_mb: int = 0,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """以给定 URL 执行探测脚本并返回结果"""
    return subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(PROBE_SCRIPT),
            "--url",
            url,
            "--username",
            "tester",
            "--password-file",
            str(password_file),
            "--test-root",
            "/WebDAVTest",
            "--large-mb",
            str(large_mb),
            "--timeout",
            "10",
            *(extra_args or []),
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=60,
    )


def test_probe_script_command_forces_utf8(monkeypatch, tmp_path: Path) -> None:
    """探测脚本子进程命令必须显式启用 Python UTF-8 模式"""
    recorded: dict[str, object] = {}

    def fake_run(
        command: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        """记录命令参数并返回成功结果"""
        recorded["command"] = command
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    _run_probe_script("http://127.0.0.1:1", tmp_path / "password")
    assert recorded["command"][:3] == [sys.executable, "-X", "utf8"]


def _run_probe(
    port: int,
    password_file: Path,
    *,
    large_mb: int = 0,
    scheme: str = "http",
    extra_args: list[str] | None = None,
    allow_insecure_http: bool = True,
    include_http_flag: bool = True,
) -> subprocess.CompletedProcess[str]:
    """执行探测脚本并返回结果"""
    args = list(extra_args or [])
    if scheme == "http" and include_http_flag and allow_insecure_http:
        args.append("--allow-insecure-http")
    return _run_probe_script(
        f"{scheme}://127.0.0.1:{port}",
        password_file,
        large_mb=large_mb,
        extra_args=args,
    )


def _write_password_file(path: Path) -> Path:
    """创建权限正确的测试密码文件"""
    path.write_text("secret\n", encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o600)
    return path


def _generate_self_signed_cert(
    tmp_path: Path,
    *,
    common_name: str = "127.0.0.1",
    san: str = "IP:127.0.0.1",
) -> tuple[Path, Path] | None:
    """生成测试自签证书；缺少 openssl 或失败时返回 None"""
    if shutil.which("openssl") is None:
        return None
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
            f"/CN={common_name}",
            "-addext",
            f"subjectAltName={san}",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if generated.returncode != 0:
        return None
    return cert_path, key_path


def _wrap_server_tls(
    server: ThreadingHTTPServer, cert_path: Path, key_path: Path
) -> None:
    """把已启动的 HTTP 服务包装为 TLS"""
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(str(cert_path), str(key_path))
    server.socket = server_context.wrap_socket(server.socket, server_side=True)


@requires_probe_script
def test_probe_script_against_compliant_fake_server(tmp_path: Path) -> None:
    """探测脚本应在合规 fake 服务端上通过并清理探测目录"""
    state = FakeWebDAVState()
    server, thread = _start_server(state)
    try:
        password_file = _write_password_file(tmp_path / "password.txt")
        result = _run_probe(server.server_address[1], password_file, large_mb=1)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "MOVE Overwrite: F" in result.stdout
    assert "原文件内容未被覆盖" in result.stdout
    assert "大文件 GET" in result.stdout
    assert "下载内容 SHA-256 一致" in result.stdout
    assert "探测目录与临时文件已清理干净" in result.stdout
    remaining = [
        path
        for path in [*state.files, *state.dirs]
        if path.startswith("/WebDAVTest/.nasphotosync-probe-")
    ]
    assert remaining == []
    assert "/WebDAVTest" in state.dirs


@requires_probe_script
def test_probe_detects_server_ignoring_overwrite_f(tmp_path: Path) -> None:
    """服务端忽略 Overwrite: F 时探测脚本必须报告 FAIL"""
    state = FakeWebDAVState(honor_overwrite_f=False)
    server, thread = _start_server(state)
    try:
        password_file = _write_password_file(tmp_path / "password.txt")
        result = _run_probe(server.server_address[1], password_file)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert result.returncode == 1
    assert "危险：服务端返回" in result.stdout
    remaining = [
        path
        for path in [*state.files, *state.dirs]
        if path.startswith("/WebDAVTest/.nasphotosync-probe-")
    ]
    assert remaining == []


@requires_probe_script
def test_probe_rejects_plain_http_without_explicit_flag(tmp_path: Path) -> None:
    """HTTP 默认拒绝发送凭据且不发起任何请求"""
    state = FakeWebDAVState()
    server, thread = _start_server(state)
    try:
        password_file = _write_password_file(tmp_path / "password.txt")
        result = _run_probe(
            server.server_address[1],
            password_file,
            scheme="http",
            allow_insecure_http=False,
            include_http_flag=False,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "[FAIL] 传输安全" in result.stdout
    assert "--allow-insecure-http" in result.stdout
    assert "拒绝发送" in result.stdout
    assert state.request_count == 0
    assert state.files == {}


@requires_probe_script
def test_probe_allows_plain_http_with_explicit_flag(tmp_path: Path) -> None:
    """显式 --allow-insecure-http 才允许明文探测并产生告警"""
    state = FakeWebDAVState()
    server, thread = _start_server(state)
    try:
        password_file = _write_password_file(tmp_path / "password.txt")
        result = _run_probe(
            server.server_address[1],
            password_file,
            scheme="http",
            allow_insecure_http=True,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "[WARN] 传输安全" in result.stdout
    assert "--allow-insecure-http" in result.stdout
    assert state.request_count > 0


@requires_probe_script
@pytest.mark.skipif(
    shutil.which("openssl") is None,
    reason="需要 openssl 生成测试自签证书",
)
def test_probe_self_signed_certificate_with_and_without_ca_file(
    tmp_path: Path,
) -> None:
    """自签证书信任时通过；未信任时必须 FAIL 且不发送任何 HTTP 凭据"""
    generated = _generate_self_signed_cert(tmp_path)
    if generated is None:
        pytest.skip("无法生成测试证书")
    cert_path, key_path = generated

    state = FakeWebDAVState()
    server, thread = _start_server(state)
    _wrap_server_tls(server, cert_path, key_path)
    try:
        password_file = _write_password_file(tmp_path / "password.txt")
        trusted = _run_probe(
            server.server_address[1],
            password_file,
            scheme="https",
            extra_args=["--ca-file", str(cert_path)],
        )
        state.request_count = 0
        untrusted = _run_probe(
            server.server_address[1],
            password_file,
            scheme="https",
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert trusted.returncode == 0, trusted.stdout + trusted.stderr
    assert "证书校验通过" in trusted.stdout
    assert "证书 SAN 匹配当前访问主机" in trusted.stdout
    assert untrusted.returncode == 1, untrusted.stdout + untrusted.stderr
    assert "[FAIL] TLS" in untrusted.stdout
    assert "证书校验未通过" in untrusted.stdout
    assert "不会向未验证的连接发送凭据" in untrusted.stdout
    assert "证书 SAN 匹配当前主机" in untrusted.stdout
    assert state.request_count == 0


@requires_probe_script
@pytest.mark.skipif(
    shutil.which("openssl") is None,
    reason="需要 openssl 生成测试自签证书",
)
def test_probe_tls_server_name_overrides_certificate_hostname(
    tmp_path: Path,
) -> None:
    """URL 用 IP 而证书 SAN 为主机名时，--tls-server-name 可完成校验与探测"""
    generated = _generate_self_signed_cert(
        tmp_path,
        common_name="localhost",
        san="DNS:localhost",
    )
    if generated is None:
        pytest.skip("无法生成测试证书")
    cert_path, key_path = generated

    state = FakeWebDAVState()
    server, thread = _start_server(state)
    _wrap_server_tls(server, cert_path, key_path)
    try:
        password_file = _write_password_file(tmp_path / "password.txt")
        without_override = _run_probe(
            server.server_address[1],
            password_file,
            scheme="https",
            extra_args=["--ca-file", str(cert_path)],
        )
        requests_without_override = state.request_count
        with_override = _run_probe(
            server.server_address[1],
            password_file,
            scheme="https",
            extra_args=[
                "--ca-file",
                str(cert_path),
                "--tls-server-name",
                "localhost",
            ],
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert without_override.returncode == 1
    assert "[FAIL] TLS" in without_override.stdout
    assert requests_without_override == 0
    assert with_override.returncode == 0, with_override.stdout + with_override.stderr
    assert "TLS 校验/SNI 主机名（--tls-server-name）: localhost" in with_override.stdout
    assert "证书 SAN 匹配 --tls-server-name 指定的主机名: localhost" in (
        with_override.stdout
    )
    assert "证书校验通过" in with_override.stdout
    assert state.request_count > 0


@requires_probe_script
def test_probe_help_mentions_tls_server_name(tmp_path: Path) -> None:
    """帮助输出包含 --tls-server-name 选项说明"""
    result = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(PROBE_SCRIPT),
            "--help",
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=30,
    )
    assert result.returncode == 0
    assert "--tls-server-name" in result.stdout


@requires_probe_script
@pytest.mark.skipif(
    shutil.which("openssl") is None,
    reason="需要 openssl 生成测试自签证书",
)
def test_probe_insecure_flag_allows_self_signed_with_warning(
    tmp_path: Path,
) -> None:
    """显式 --insecure 才允许跳过证书校验，并产生告警"""
    generated = _generate_self_signed_cert(tmp_path)
    if generated is None:
        pytest.skip("无法生成测试证书")
    cert_path, key_path = generated

    state = FakeWebDAVState()
    server, thread = _start_server(state)
    _wrap_server_tls(server, cert_path, key_path)
    try:
        password_file = _write_password_file(tmp_path / "password.txt")
        result = _run_probe(
            server.server_address[1],
            password_file,
            scheme="https",
            extra_args=["--insecure"],
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "[WARN] TLS" in result.stdout
    assert "已显式使用 --insecure" in result.stdout
    assert state.request_count > 0


@requires_probe_script
@pytest.mark.parametrize(
    "url",
    [
        "https://user:topsecret@127.0.0.1:1",
        "https://user:topsecret",
        "https://user:pass@127.0.0.1:bad:topsecret",
        "ftp://user:topsecret@127.0.0.1",
        "https://user:topsecret@127.0.0.1:bad",
        "https://user:topsecret@[bad",
    ],
)
def test_probe_errors_redact_url_credentials(tmp_path: Path, url: str) -> None:
    """错误 URL 输出不泄露凭据或底层解析异常文本"""
    password_file = _write_password_file(tmp_path / "password.txt")
    result = _run_probe_script(url, password_file)

    combined = result.stdout + result.stderr
    assert result.returncode == 1, combined
    assert "topsecret" not in combined
    assert "user:topsecret" not in combined
    assert url not in combined
    assert "Port could not" not in combined


@requires_probe_script
def test_probe_escapes_control_characters_in_server_headers(
    tmp_path: Path,
) -> None:
    """服务端响应头中的控制字符在打印前必须转义"""
    state = FakeWebDAVState(malicious_header=True)
    server, thread = _start_server(state)
    try:
        password_file = _write_password_file(tmp_path / "password.txt")
        result = _run_probe(server.server_address[1], password_file)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "\x1b" not in result.stdout
    assert r"\x1b[31mFAKE" in result.stdout


@requires_probe_script
@pytest.mark.skipif(os.name == "nt", reason="POSIX 权限检查仅适用于 POSIX")
def test_probe_rejects_world_readable_password_file(tmp_path: Path) -> None:
    """POSIX 下权限过宽的密码文件必须被拒绝"""
    password_file = tmp_path / "password.txt"
    password_file.write_text("secret\n", encoding="utf-8")
    password_file.chmod(0o644)

    result = _run_probe(1, password_file)

    assert result.returncode == 2
    assert "chmod 600" in result.stderr


@requires_probe_script
@pytest.mark.skipif(os.name == "nt", reason="POSIX 符号链接测试")
def test_probe_rejects_symlink_password_file(tmp_path: Path) -> None:
    """密码文件是符号链接时拒绝读取"""
    target = tmp_path / "real-password.txt"
    target.write_text("secret\n", encoding="utf-8")
    target.chmod(0o600)
    link = tmp_path / "password-link.txt"
    link.symlink_to(target)

    result = _run_probe(1, link)

    assert result.returncode == 2
    assert "密码文件不能是符号链接" in result.stderr


@requires_probe_script
@pytest.mark.skipif(os.name == "nt", reason="POSIX 符号链接测试")
def test_probe_rejects_password_parent_symlink(tmp_path: Path) -> None:
    """密码文件父目录是符号链接时拒绝读取"""
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    password = real_dir / "password.txt"
    password.write_text("secret\n", encoding="utf-8")
    password.chmod(0o600)
    link_dir = tmp_path / "linked"
    link_dir.symlink_to(real_dir, target_is_directory=True)

    result = _run_probe(1, link_dir / "password.txt")

    assert result.returncode == 2
    assert "密码文件路径不能包含符号链接" in result.stderr


@requires_probe_script
@pytest.mark.skipif(os.name == "nt", reason="FIFO 仅 POSIX")
def test_probe_rejects_fifo_password_file_without_blocking(tmp_path: Path) -> None:
    """密码文件是 FIFO 时非阻塞打开并拒绝，不挂起进程"""
    fifo = tmp_path / "password.fifo"
    os.mkfifo(fifo)

    result = _run_probe(1, fifo)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "不是普通文件" in result.stderr
