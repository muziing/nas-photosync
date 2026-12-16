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
PROBE_SCRIPT = PROJECT_ROOT / "devtools" / "webdav_probe.py"
DEV_SCRIPTS_AVAILABLE = PROBE_SCRIPT.is_file()
requires_probe_script = pytest.mark.skipif(
    not DEV_SCRIPTS_AVAILABLE,
    reason="devtools 不随 sdist 分发",
)


class FakeWebDAVState:
    """内存 WebDAV 状态：文件字节与目录集合"""

    def __init__(self, *, honor_overwrite_f: bool = True) -> None:
        """初始化根目录与测试根目录"""
        self.lock = threading.Lock()
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = {"/", "/WebDAVTest"}
        self.honor_overwrite_f = honor_overwrite_f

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
            self._send_empty(
                200,
                {
                    "DAV": "1, 2",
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


def _run_probe(
    port: int,
    password_file: Path,
    *,
    large_mb: int = 0,
    scheme: str = "http",
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """执行探测脚本并返回结果"""
    return subprocess.run(
        [
            sys.executable,
            str(PROBE_SCRIPT),
            "--url",
            f"{scheme}://127.0.0.1:{port}",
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


def _write_password_file(path: Path) -> Path:
    """创建权限正确的测试密码文件"""
    path.write_text("secret\n", encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o600)
    return path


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
@pytest.mark.skipif(
    shutil.which("openssl") is None,
    reason="需要 openssl 生成测试自签证书",
)
def test_probe_self_signed_certificate_with_and_without_ca_file(
    tmp_path: Path,
) -> None:
    """自签证书应能在 ca_file 信任时通过，并在未信任时继续诊断"""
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
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if generated.returncode != 0:
        pytest.skip(f"无法生成测试证书: {generated.stderr}")

    state = FakeWebDAVState()
    server, thread = _start_server(state)
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(str(cert_path), str(key_path))
    server.socket = server_context.wrap_socket(server.socket, server_side=True)
    try:
        password_file = _write_password_file(tmp_path / "password.txt")
        trusted = _run_probe(
            server.server_address[1],
            password_file,
            scheme="https",
            extra_args=["--ca-file", str(cert_path)],
        )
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
    assert untrusted.returncode == 0, untrusted.stdout + untrusted.stderr
    assert "证书校验未通过" in untrusted.stdout
    assert "证书 SAN 匹配当前主机" in untrusted.stdout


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
