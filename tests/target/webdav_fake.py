"""
测试用内存 WebDAV 服务端

仅用于 ``tests/target/test_webdav_protocol.py`` 与上传引擎集成测试。基于标准库
``http.server`` 实现 Basic/Digest 挑战、PROPFIND/MKCOL/PUT/GET/HEAD/DELETE/MOVE、
可注入状态码/畸形 XML/断连以及 Overwrite: F 行为开关，不访问真实 NAS。
"""

from __future__ import annotations

import base64
import threading
import time
import xml.etree.ElementTree as ET
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import PurePosixPath
from urllib.parse import quote, unquote, urlsplit

USERNAME = "tester"
PASSWORD = "secret"
DAV_NS = "DAV:"

EXPECTED_BASIC = "Basic " + base64.b64encode(f"{USERNAME}:{PASSWORD}".encode()).decode(
    "ascii"
)


class FakeWebDAVState:
    """fake 服务端共享状态与可注入行为"""

    def __init__(
        self,
        *,
        auth_scheme: str = "basic",
        honor_overwrite_f: bool = True,
        prefix: str = "",
    ) -> None:
        """初始化根目录、认证方式与行为开关"""
        self.lock = threading.Lock()
        self.auth_scheme = auth_scheme
        self.honor_overwrite_f = honor_overwrite_f
        self.prefix = prefix.rstrip("/")
        self.files: dict[str, bytes] = {}
        self.mtimes: dict[str, float] = {}
        self.dirs: set[str] = {"/"}
        if self.prefix:
            self.dirs.add(self.prefix)
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self.raw_requests: list[tuple[str, str]] = []
        self.status_overrides: dict[tuple[str, str], int] = {}
        self.method_status_overrides: dict[str, int] = {}
        self.redirect = False
        self.malformed_propfind = False
        self.unexpected_propfind_root = False
        self.omit_size = False
        self.omit_mtime = False
        self.invalid_mtime = False
        self.href_style = "encoded_absolute"
        self.privilege_set: list[str] | None = ["read", "write"]
        self.privilege_propstat_error = False
        self.omit_head_content_length = False
        self.put_limit: int | None = None
        self.fail_get_after: dict[str, int] = {}
        self.honor_auth = True
        self.content_encoding: str | None = None

    def normalize(self, raw_path: str) -> str:
        """把 URL 路径解码并规范化为无末尾斜杠的绝对路径"""
        decoded = unquote(raw_path)
        if not decoded.startswith("/"):
            decoded = "/" + decoded
        trimmed = decoded.rstrip("/")
        return trimmed or "/"

    def add_dir(self, path: str) -> None:
        """登记一个目录及其全部父目录"""
        normalized = self.normalize(path)
        current = ""
        for part in [item for item in normalized.split("/") if item]:
            current += "/" + part
            self.dirs.add(current)

    def add_file(
        self, path: str, content: bytes, *, mtime: float | None = None
    ) -> None:
        """写入文件并自动创建父目录"""
        normalized = self.normalize(path)
        parent = normalized.rsplit("/", 1)[0] or "/"
        self.add_dir(parent)
        self.files[normalized] = content
        self.mtimes[normalized] = time.time() if mtime is None else mtime

    def exists(self, path: str) -> bool:
        """判断文件或目录是否存在"""
        return path in self.files or path in self.dirs

    def child_entries(self, path: str) -> list[str]:
        """返回目录自身与直接子项列表"""
        result = [path]
        if path not in self.dirs:
            return result
        prefix = "/" if path == "/" else path + "/"
        for file_path in sorted(self.files):
            if file_path.startswith(prefix) and "/" not in file_path[len(prefix) :]:
                result.append(file_path)
        for dir_path in sorted(self.dirs):
            if dir_path == path:
                continue
            if dir_path.startswith(prefix) and "/" not in dir_path[len(prefix) :]:
                result.append(dir_path)
        return result


def _href_for(
    state: FakeWebDAVState,
    path: str,
    *,
    host: str,
    request_path: str,
) -> str:
    """按配置的 href 风格生成 multistatus 中的 href"""
    encoded = quote(path)
    if path in state.dirs and path != "/":
        encoded_collection = quote(path) + "/"
    else:
        encoded_collection = encoded
    if state.href_style == "encoded_absolute":
        return encoded_collection
    if state.href_style == "decoded_absolute":
        return path + ("/" if path in state.dirs and path != "/" else "")
    if state.href_style == "absolute_url":
        return f"http://{host}{encoded_collection}"
    if state.href_style == "relative":
        if path == request_path:
            return "./"
        return quote(PurePosixPath(path).name)
    return encoded_collection


def _build_multistatus(
    state: FakeWebDAVState,
    targets: list[str],
    *,
    host: str,
    request_path: str,
    privilege_request: bool,
) -> bytes:
    """构造 PROPFIND 207 XML 响应体"""
    root = ET.Element("D:multistatus", {"xmlns:D": DAV_NS})
    for path in targets:
        response = ET.SubElement(root, "D:response")
        ET.SubElement(response, "D:href").text = _href_for(
            state,
            path,
            host=host,
            request_path=request_path,
        )
        propstat = ET.SubElement(response, "D:propstat")
        prop = ET.SubElement(propstat, "D:prop")
        if privilege_request:
            if state.privilege_propstat_error:
                ET.SubElement(propstat, "D:status").text = "HTTP/1.1 403 Forbidden"
                ET.SubElement(prop, "D:current-user-privilege-set")
                continue
            if state.privilege_set is not None:
                privilege_set = ET.SubElement(prop, "D:current-user-privilege-set")
                for action in state.privilege_set:
                    privilege = ET.SubElement(privilege_set, "D:privilege")
                    ET.SubElement(privilege, f"D:{action}")
        else:
            resource_type = ET.SubElement(prop, "D:resourcetype")
            if path in state.dirs:
                ET.SubElement(resource_type, "D:collection")
            if path in state.files:
                if not state.omit_size:
                    ET.SubElement(prop, "D:getcontentlength").text = str(
                        len(state.files[path])
                    )
                if not state.omit_mtime:
                    if state.invalid_mtime:
                        mtime_text = "not-a-date"
                    else:
                        mtime_text = formatdate(state.mtimes.get(path, 0), usegmt=True)
                    ET.SubElement(prop, "D:getlastmodified").text = mtime_text
        ET.SubElement(propstat, "D:status").text = "HTTP/1.1 200 OK"
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _make_handler(state: FakeWebDAVState):
    """生成绑定到共享状态的 HTTP 请求处理器"""

    class FakeWebDAVHandler(BaseHTTPRequestHandler):
        """最小 WebDAV 处理器"""

        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            """禁用默认访问日志"""
            del format, args

        def _record(self) -> None:
            """记录请求方法、路径和请求头"""
            path = state.normalize(self.path)
            state.requests.append((self.command, path, dict(self.headers.items())))
            state.raw_requests.append((self.command, self.path))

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
            self,
            status: int,
            body: bytes,
            headers: dict[str, str] | None = None,
        ) -> None:
            """发送带响应体的响应"""
            self.send_response(status)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _challenge(self, status: int = 401) -> None:
            """发送认证挑战"""
            if state.auth_scheme == "digest":
                header = 'Digest realm="fake-webdav", nonce="abc123", qop="auth"'
            elif state.auth_scheme == "unknown":
                header = 'Bearer realm="fake-webdav"'
            else:
                header = 'Basic realm="fake-webdav"'
            self._send_empty(status, {"WWW-Authenticate": header})

        def _authorized(self) -> bool:
            """校验认证"""
            if not state.honor_auth or state.auth_scheme == "none":
                return True
            header = self.headers.get("Authorization", "")
            if state.auth_scheme == "basic":
                if header == EXPECTED_BASIC:
                    return True
                self._challenge()
                return False
            if state.auth_scheme == "digest":
                if header.startswith("Digest "):
                    return True
                self._challenge()
                return False
            self._challenge()
            return False

        def _path(self) -> str:
            """当前请求规范化路径"""
            return state.normalize(self.path)

        def _apply_error_override(self) -> bool:
            """处理重定向与状态码覆盖；返回 True 表示已响应"""
            path = self._path()
            if state.redirect:
                self._send_empty(302, {"Location": "/elsewhere"})
                return True
            override = state.status_overrides.get((self.command, path))
            if override is not None:
                self._send_empty(override)
                return True
            method_override = state.method_status_overrides.get(self.command)
            if method_override is not None:
                self._send_empty(method_override)
                return True
            return False

        def do_OPTIONS(self) -> None:
            """OPTIONS 返回 DAV 头"""
            self._record()
            if not self._authorized() or self._apply_error_override():
                return
            self._send_empty(
                200,
                {
                    "DAV": "1, 2",
                    "Allow": "OPTIONS, PROPFIND, MKCOL, PUT, GET, HEAD, DELETE, MOVE",
                },
            )

        def do_PROPFIND(self) -> None:
            """按 Depth 返回 multistatus XML"""
            self._record()
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(length) if length else b""
            if not self._authorized() or self._apply_error_override():
                return
            path = self._path()
            with state.lock:
                if not state.exists(path):
                    self._send_empty(404)
                    return
                if state.malformed_propfind:
                    self._send_bytes(207, b"<not-xml")
                    return
                if state.unexpected_propfind_root:
                    self._send_bytes(207, b"<D:foo xmlns:D='DAV:'/>")
                    return
                depth = self.headers.get("Depth", "infinity")
                targets = [path]
                if depth in {"1", "infinity"}:
                    targets = state.child_entries(path)
                privilege_request = b"current-user-privilege-set" in body
                xml_body = _build_multistatus(
                    state,
                    targets,
                    host=self.headers.get("Host", "127.0.0.1"),
                    request_path=path,
                    privilege_request=privilege_request,
                )
            self._send_bytes(207, xml_body, {"Content-Type": "application/xml"})

        def do_MKCOL(self) -> None:
            """创建单层集合"""
            self._record()
            if not self._authorized() or self._apply_error_override():
                return
            path = self._path()
            with state.lock:
                if state.exists(path):
                    self._send_empty(405)
                    return
                parent = path.rsplit("/", 1)[0] or "/"
                if parent not in state.dirs:
                    self._send_empty(409)
                    return
                state.dirs.add(path)
            self._send_empty(201)

        def do_PUT(self) -> None:
            """写入文件内容，要求显式 Content-Length"""
            self._record()
            content_length = self.headers.get("Content-Length")
            if content_length is None:
                self.close_connection = True
                if not self._authorized():
                    return
                self._send_empty(411)
                return
            body = self.rfile.read(int(content_length))
            if not self._authorized() or self._apply_error_override():
                return
            path = self._path()
            if state.put_limit is not None and len(body) > state.put_limit:
                self._send_empty(413)
                return
            with state.lock:
                parent = path.rsplit("/", 1)[0] or "/"
                if parent not in state.dirs:
                    self._send_empty(409)
                    return
                state.files[path] = body
                state.mtimes[path] = time.time()
            self._send_empty(201)

        def do_GET(self) -> None:
            """返回文件内容或注入断连"""
            self._record()
            if not self._authorized() or self._apply_error_override():
                return
            path = self._path()
            with state.lock:
                content = state.files.get(path)
            if content is None:
                self._send_empty(404)
                return
            fail_after = state.fail_get_after.get(path)
            if fail_after is not None:
                self.send_response(200)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content[:fail_after])
                self.wfile.flush()
                self.close_connection = True
                return
            headers = (
                {"Content-Encoding": state.content_encoding}
                if state.content_encoding
                else None
            )
            self._send_bytes(200, content, headers)

        def do_HEAD(self) -> None:
            """返回文件元信息"""
            self._record()
            if not self._authorized() or self._apply_error_override():
                return
            path = self._path()
            with state.lock:
                content = state.files.get(path)
            if content is None:
                self._send_empty(404)
                return
            self.send_response(200)
            if not state.omit_head_content_length:
                self.send_header("Content-Length", str(len(content)))
            self.end_headers()

        def do_DELETE(self) -> None:
            """删除文件或空集合"""
            self._record()
            if not self._authorized() or self._apply_error_override():
                return
            path = self._path()
            with state.lock:
                if path in state.files:
                    del state.files[path]
                    state.mtimes.pop(path, None)
                elif path in state.dirs:
                    prefix = path + "/"
                    if any(item.startswith(prefix) for item in state.files) or any(
                        item != path and item.startswith(prefix) for item in state.dirs
                    ):
                        self._send_empty(409)
                        return
                    state.dirs.discard(path)
                else:
                    self._send_empty(404)
                    return
            self._send_empty(204)

        def do_MOVE(self) -> None:
            """处理文件 MOVE 与 Overwrite 语义"""
            self._record()
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length:
                self.rfile.read(length)
            if not self._authorized() or self._apply_error_override():
                return
            source = self._path()
            destination_header = self.headers.get("Destination", "")
            destination = state.normalize(urlsplit(destination_header).path)
            overwrite = self.headers.get("Overwrite", "T").upper()
            with state.lock:
                if source not in state.files:
                    self._send_empty(404)
                    return
                parent = destination.rsplit("/", 1)[0] or "/"
                if parent not in state.dirs:
                    self._send_empty(409)
                    return
                existed = state.exists(destination)
                if existed and overwrite == "F" and state.honor_overwrite_f:
                    self._send_empty(412)
                    return
                state.files[destination] = state.files.pop(source)
                state.mtimes[destination] = state.mtimes.pop(source, time.time())
            self._send_empty(204 if existed else 201)

    return FakeWebDAVHandler


class FakeWebDAVServer:
    """启动/关闭后台 fake WebDAV 服务"""

    def __init__(self, state: FakeWebDAVState | None = None) -> None:
        """保存状态并创建本地随机端口服务器"""
        self.state = state or FakeWebDAVState()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        """实际监听端口"""
        return int(self._server.server_address[1])

    @property
    def url(self) -> str:
        """服务根 URL"""
        return f"http://127.0.0.1:{self.port}"

    def wrap_tls(self, cert_path: str, key_path: str) -> None:
        """在启动线程前把监听套接字包装为 TLS"""
        import ssl

        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert_path, key_path)
        self._server.socket = context.wrap_socket(self._server.socket, server_side=True)

    def __enter__(self) -> FakeWebDAVServer:
        """启动服务线程"""
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        """关闭服务并等待线程结束"""
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
