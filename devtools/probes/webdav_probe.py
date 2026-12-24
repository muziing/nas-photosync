#!/usr/bin/env python3
"""
WebDAV 实机探测脚本

仅依赖 Python 标准库，用于在实现原生 WebDAV 后端前确认目标服务的真实行为：

- HTTP/HTTPS 可用性、自签证书信息、SAN 是否匹配访问主机名/IP；
- 认证方式（Basic / Digest）与 401 挑战；
- WebDAV 根路径、`PROPFIND Depth: 0/1/infinity`、`MKCOL`、`PUT`、`HEAD`、
  `GET`、`DELETE` 行为；
- `MOVE Overwrite: F/T` 语义，重点验证是否真的不覆盖已有目标文件；
- 中文/空格/特殊字符路径、大文件上传与下载吞吐轮廓；
- 清理脚本自己在测试根目录下创建的临时探测目录。

安全约束：

- 必须显式提供 `--test-root`，且不能是 WebDAV 根目录 `/`；
- 脚本只在该测试根目录下创建唯一命名的 `.nasphotosync-probe-<uuid>`
  目录，所有写操作与清理都限制在该目录内；
- 不扫描、不修改测试根目录之外的内容；
- TLS 证书校验失败标记 `FAIL` 并立即停止后续 HTTP 请求，绝不向未验证的
  连接发送凭据；只有显式 `--insecure` 才允许跳过证书校验；
- URL 使用 IP 而证书 SAN 为主机名时，可用 `--tls-server-name` 指定校验与
  SNI 主机名（TCP 仍连接 URL 中的主机）；
- 明文 `http://` 默认拒绝发送凭据并标记 `FAIL`，只有显式
  `--allow-insecure-http` 才允许继续诊断；
- 不打印密码或 Authorization 请求头；密码只通过权限为 ``0600`` 的
  `--password-file` 安全打开读取（拒绝符号链接与属主不符），输出服务端
  响应/证书字段前转义控制字符；
- 密码错误测试会故意失败登录，可能触发 NAS 账号锁定，因此脚本不执行
  错误密码测试，只在输出中记录未带认证时的 401 挑战。

用法示例::

    python3 devtools/probes/webdav_probe.py \\
        --url https://192.168.1.10:5006 \\
        --username your-user \\
        --password-file ~/.config/nas-photosync/webdav.pass \\
        --test-root /WebDAVTest

退出码：0 表示没有 FAIL 项；1 表示至少一个 FAIL；2 表示参数或本地配置错误。
"""

from __future__ import annotations

import argparse
import base64
import errno
import hashlib
import http.client
import ipaddress
import os
import re
import secrets
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, unquote, urlsplit

USER_AGENT = "nas-photosync-webdav-probe/1.0"
XML_NS = {"d": "DAV:"}
XML_PROPFIND_BODY = (
    b'<?xml version="1.0" encoding="utf-8"?>\n'
    b'<d:propfind xmlns:d="DAV:">\n'
    b"  <d:prop>\n"
    b"    <d:resourcetype/>\n"
    b"    <d:getcontentlength/>\n"
    b"    <d:getlastmodified/>\n"
    b"    <d:displayname/>\n"
    b"  </d:prop>\n"
    b"</d:propfind>\n"
)
PATTERN_CHUNK = bytes(index % 251 for index in range(65536))
LARGE_CHUNK_SIZE = 65536
READ_LIMIT = 16 * 1024 * 1024
DIGEST_PARAM_RE = re.compile(
    r'([A-Za-z0-9_-]+)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^,\s]+))'
)
TLS_SUBJECT_RE = re.compile(r"^subject=(.+)$", re.MULTILINE)
TLS_ISSUER_RE = re.compile(r"^issuer=(.+)$", re.MULTILINE)
TLS_NOT_BEFORE_RE = re.compile(r"^notBefore=(.+)$", re.MULTILINE)
TLS_NOT_AFTER_RE = re.compile(r"^notAfter=(.+)$", re.MULTILINE)
SAN_ENTRY_RE = re.compile(r"(?:DNS|IP Address):([^,\n]+)")

STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_WARN = "WARN"
STATUS_INFO = "INFO"
STATUS_SKIP = "SKIP"


def _escape_control(value: object) -> str:
    """
    转义不可信文本中的控制字符、代理项与 Unicode 行分隔符

    服务端响应头/状态行与证书字段可能包含换行、ESC 等控制字符；打印或
    写入结果前统一转义为可见的 ``\\xNN`` / ``\\uNNNN`` 序列，避免污染终端
    或伪造输出行。

    Args:
        value: 待转义文本

    Returns:
        不含控制字符的可见文本
    """
    result: list[str] = []
    for char in str(value):
        code = ord(char)
        if (
            code < 0x20
            or 0x7F <= code <= 0x9F
            or code in {0x2028, 0x2029}
            or 0xD800 <= code <= 0xDFFF
        ):
            if code <= 0xFF:
                result.append(f"\\x{code:02x}")
            else:
                result.append(f"\\u{code:04x}")
        else:
            result.append(char)
    return "".join(result)


def _redact_url(raw_url: str) -> str:
    """
    生成用于展示的脱敏 URL

    去掉 userinfo（用户名/密码），仅保留协议、主机、端口与路径，并转义
    控制字符；无法解析时返回固定占位而不回显原文。

    Args:
        raw_url: 原始 URL

    Returns:
        不含凭据且已转义控制字符的展示文本
    """
    try:
        parts = urlsplit(raw_url)
        hostname = parts.hostname or ""
        port = parts.port
    except ValueError:
        return "<invalid URL>"
    netloc = hostname
    if ":" in hostname and not hostname.startswith("["):
        netloc = f"[{hostname}]"
    if port is not None:
        netloc = f"{netloc}:{port}"
    if parts.username is not None or parts.password is not None:
        netloc = f"***@{netloc}"
    return _escape_control(f"{parts.scheme}://{netloc}{parts.path or ''}")


class ProbeError(RuntimeError):
    """探测过程中的可预期错误"""


@dataclass
class CheckResult:
    """单项探测结果"""

    name: str
    status: str
    detail: str


@dataclass
class HttpResponse:
    """一次 HTTP 请求的精简结果"""

    status: int
    reason: str
    headers: dict[str, list[str]]
    body: bytes
    elapsed: float
    body_sha256: str | None = None
    body_size: int = 0
    truncated: bool = False

    def header(self, name: str) -> str | None:
        """返回首个指定响应头（大小写不敏感）"""
        values = self.headers.get(name.lower())
        return values[0] if values else None

    def header_all(self, name: str) -> list[str]:
        """返回全部指定响应头（大小写不敏感）"""
        return list(self.headers.get(name.lower(), []))


@dataclass
class DigestState:
    """Digest 认证会话状态"""

    realm: str
    nonce: str
    qop: str | None
    algorithm: str
    opaque: str | None
    nc: int = 0


@dataclass
class TlsReport:
    """HTTPS 证书探测结果"""

    verified: bool
    error: str | None
    subject: str | None = None
    issuer: str | None = None
    not_before: str | None = None
    not_after: str | None = None
    san_entries: list[str] = field(default_factory=list)
    san_matches_host: bool | None = None
    fingerprint_sha256: str | None = None
    used_insecure_context: bool = False


class PatternReader:
    """按需生成确定字节内容的类文件对象，用于大文件 PUT 探测"""

    def __init__(self, total_size: int, chunk: bytes = PATTERN_CHUNK) -> None:
        """保存总大小和重复字节块"""
        self.total_size = max(0, total_size)
        self._chunk = chunk
        self._sent = 0

    def read(self, size: int = -1) -> bytes:
        """读取下一段确定字节直到 EOF"""
        if self._sent >= self.total_size:
            return b""
        remaining_total = self.total_size - self._sent
        if size is None or size < 0:
            size = remaining_total
        size = min(size, remaining_total)
        if size <= 0:
            return b""
        output = bytearray()
        remaining = size
        offset = self._sent % len(self._chunk)
        chunk_len = len(self._chunk)
        while remaining > 0:
            take = min(remaining, chunk_len - offset)
            output.extend(self._chunk[offset : offset + take])
            remaining -= take
            offset = 0
        self._sent += size
        return bytes(output)


def pattern_sha256(total_size: int) -> str:
    """计算 PatternReader 生成内容的 SHA-256"""
    digest = hashlib.sha256()
    reader = PatternReader(total_size)
    while True:
        chunk = reader.read(LARGE_CHUNK_SIZE)
        if not chunk:
            break
        digest.update(chunk)
    return digest.hexdigest()


def _headers_to_dict(headers: list[tuple[str, str]]) -> dict[str, list[str]]:
    """把响应头列表规范化成小写键的映射"""
    result: dict[str, list[str]] = {}
    for key, value in headers:
        result.setdefault(key.lower(), []).append(value)
    return result


def _normalize_remote_path(raw: str) -> str:
    """规范化逻辑远程路径；保留尾部斜杠并拒绝路径穿越"""
    if raw is None:
        return "/"
    text = str(raw).strip()
    if not text:
        raise ProbeError("远程路径不能为空")
    if not text.startswith("/"):
        text = "/" + text
    trailing_slash = text.endswith("/")
    segments = [segment for segment in text.split("/") if segment]
    for segment in segments:
        if segment in {".", ".."}:
            raise ProbeError(f"远程路径不允许包含 . 或 ..: {raw!r}")
    normalized = "/" + "/".join(segments)
    if trailing_slash and normalized != "/":
        normalized += "/"
    return normalized


def _encode_remote_path(remote_path: str) -> str:
    """把逻辑路径逐段 URL 编码，保留前导/尾随斜杠"""
    if remote_path == "/":
        return "/"
    trailing = remote_path.endswith("/")
    segments = [segment for segment in remote_path.split("/") if segment]
    encoded = "/" + "/".join(quote(segment, safe="") for segment in segments)
    if trailing:
        encoded += "/"
    return encoded


def _parse_iso_timestamp_for_display(value: str | None) -> str:
    """把 WebDAV 的 getlastmodified 原样返回，缺失时给出占位"""
    if not value:
        return "<缺失>"
    return value.strip()


def _parse_digest_challenge(raw: str) -> DigestState:
    """解析 Digest 认证挑战参数"""
    text = raw.strip()
    if text.lower().startswith("digest "):
        text = text[7:].strip()
    params: dict[str, str] = {}
    for match in DIGEST_PARAM_RE.finditer(text):
        key = match.group(1).lower()
        quoted_value = match.group(2)
        bare_value = match.group(3)
        if quoted_value is not None:
            value = re.sub(r"\\(.)", r"\1", quoted_value)
        else:
            value = bare_value or ""
        params[key] = value.strip()
    realm = params.get("realm", "")
    nonce = params.get("nonce", "")
    if not realm or not nonce:
        raise ProbeError(f"无法解析 Digest 挑战: {raw!r}")
    qop_raw = params.get("qop")
    qop: str | None = None
    if qop_raw:
        qoptions = [item.strip().lower() for item in qop_raw.split(",") if item.strip()]
        if "auth" in qoptions:
            qop = "auth"
        elif qoptions:
            raise ProbeError(f"Digest qop 仅支持 auth，服务端提供: {qop_raw!r}")
    algorithm = params.get("algorithm", "MD5")
    return DigestState(
        realm=realm,
        nonce=nonce,
        qop=qop,
        algorithm=algorithm,
        opaque=params.get("opaque"),
    )


def _digest_hash(algorithm: str, text: str) -> str:
    """按 Digest 算法计算十六进制摘要"""
    base_algorithm = algorithm.upper()
    if base_algorithm.endswith("-SESS"):
        base_algorithm = base_algorithm[: -len("-SESS")]
    name_map = {
        "MD5": "md5",
        "SHA-256": "sha256",
        "SHA-512-256": "sha512_256",
    }
    hash_name = name_map.get(base_algorithm)
    if hash_name is None:
        raise ProbeError(f"不支持的 Digest 算法: {algorithm!r}")
    try:
        digest = hashlib.new(hash_name, text.encode("utf-8"))
    except ValueError as exc:
        raise ProbeError(f"当前 Python 不支持 Digest 算法: {algorithm!r}") from exc
    return digest.hexdigest()


def _quote_digest_value(value: str) -> str:
    """转义 Digest 请求头中的引号内容"""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _san_matches_host(san_entries: list[str], host: str) -> bool | None:
    """判断 SAN 列表是否覆盖访问主机名/IP；无 SAN 信息返回 None"""
    if not san_entries:
        return None
    try:
        target_ip = ipaddress.ip_address(host)
    except ValueError:
        target_ip = None
    for entry in san_entries:
        text = entry.strip()
        if not text:
            continue
        if target_ip is not None:
            try:
                if ipaddress.ip_address(text) == target_ip:
                    return True
            except ValueError:
                continue
            continue
        lowered = text.lower()
        if lowered == host.lower():
            return True
        if lowered.startswith("*.") and "." in host:
            suffix = lowered[1:]
            if host.lower().endswith(suffix) and host[: -len(suffix)].count(".") == 0:
                return True
    return False


def _run_openssl_x509(openssl: str, der: bytes, args: list[str]) -> str | None:
    """调用 openssl 解析 DER 证书并返回标准输出文本"""
    try:
        result = subprocess.run(
            [openssl, "x509", "-inform", "DER", "-noout", *args],
            input=der,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.decode("utf-8", errors="replace")


def _parse_cert_with_openssl(der: bytes) -> tuple[str | None, list[str]]:
    """用系统 openssl 解析证书文本和 SAN 条目"""
    openssl = shutil.which("openssl")
    if openssl is None:
        return None, []
    basic_text = _run_openssl_x509(openssl, der, ["-subject", "-issuer", "-dates"])
    san_text = _run_openssl_x509(openssl, der, ["-ext", "subjectAltName"])
    # 部分 OpenSSL 版本在证书没有 SAN 时会返回非 0；此时 SAN 视为缺失
    san_entries = (
        [item.strip() for item in SAN_ENTRY_RE.findall(san_text)] if san_text else []
    )
    return basic_text, san_entries


def _make_ssl_context(*, verify: bool, ca_file: str | None) -> ssl.SSLContext:
    """构造 TLS 上下文"""
    if not verify:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context
    context = ssl.create_default_context()
    if ca_file:
        try:
            context.load_verify_locations(cafile=str(ca_file))
        except (OSError, ssl.SSLError) as exc:
            raise ProbeError(f"加载 ca_file 失败: {ca_file}: {exc}") from exc
    return context


def _fetch_peer_certificate(
    host: str,
    port: int,
    timeout: float,
    *,
    verify: bool,
    ca_file: str | None = None,
    tls_server_name: str | None = None,
) -> tuple[bytes, bool, str | None]:
    """执行一次 TLS 握手并返回 DER 证书、校验结果和错误文本"""
    context = _make_ssl_context(verify=verify, ca_file=ca_file)
    try:
        raw_socket = socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        raise ProbeError(f"无法连接 {host}:{port}: {exc}") from exc
    server_hostname = tls_server_name or host
    try:
        with context.wrap_socket(
            raw_socket, server_hostname=server_hostname
        ) as tls_socket:
            der = tls_socket.getpeercert(binary_form=True)
            if not der:
                raise ProbeError("TLS 握手成功但未取得对端证书")
            return der, True, None
    except ssl.SSLCertVerificationError as exc:
        return b"", False, f"证书校验失败: {exc}"
    except (ssl.SSLError, OSError) as exc:
        return b"", False, f"TLS 握手失败: {exc}"
    finally:
        try:
            raw_socket.close()
        except OSError:
            pass


def probe_tls(
    host: str,
    port: int,
    timeout: float,
    *,
    ca_file: str | None,
    insecure: bool,
    tls_server_name: str | None = None,
) -> TlsReport:
    """探测 HTTPS 证书校验与证书信息"""
    if insecure:
        der, _ok, error = _fetch_peer_certificate(
            host,
            port,
            timeout,
            verify=False,
            ca_file=None,
            tls_server_name=tls_server_name,
        )
        if not der:
            raise ProbeError(error or "无法获取 TLS 证书")
        report = TlsReport(
            verified=False,
            error="已通过 --insecure 跳过校验",
            used_insecure_context=True,
        )
    else:
        der, ok, error = _fetch_peer_certificate(
            host,
            port,
            timeout,
            verify=True,
            ca_file=ca_file,
            tls_server_name=tls_server_name,
        )
        if not ok:
            # 校验失败时用不校验上下文抓取 DER 仅用于展示证书信息
            unverified_der, _, unverified_error = _fetch_peer_certificate(
                host,
                port,
                timeout,
                verify=False,
                tls_server_name=tls_server_name,
            )
            if not unverified_der:
                raise ProbeError(
                    error or unverified_error or "TLS 握手失败且无法读取证书信息"
                )
            der = unverified_der
            report = TlsReport(
                verified=False,
                error=error,
                used_insecure_context=True,
            )
        else:
            report = TlsReport(verified=True, error=None, used_insecure_context=False)
    report.fingerprint_sha256 = ":".join(
        f"{byte:02x}" for byte in hashlib.sha256(der).digest()
    )
    cert_text, san_entries = _parse_cert_with_openssl(der)
    if cert_text:
        subject_match = TLS_SUBJECT_RE.search(cert_text)
        issuer_match = TLS_ISSUER_RE.search(cert_text)
        not_before_match = TLS_NOT_BEFORE_RE.search(cert_text)
        not_after_match = TLS_NOT_AFTER_RE.search(cert_text)
        report.subject = subject_match.group(1).strip() if subject_match else None
        report.issuer = issuer_match.group(1).strip() if issuer_match else None
        report.not_before = (
            not_before_match.group(1).strip() if not_before_match else None
        )
        report.not_after = not_after_match.group(1).strip() if not_after_match else None
    report.san_entries = san_entries
    report.san_matches_host = _san_matches_host(san_entries, tls_server_name or host)
    return report


class _ServerNameHTTPSConnection(http.client.HTTPSConnection):
    """连接 URL 主机但使用指定主机名完成 TLS SNI 与证书校验"""

    def __init__(
        self,
        host: str,
        port: int,
        *,
        timeout: float,
        context: ssl.SSLContext,
        tls_server_name: str,
    ) -> None:
        """保存 TLS 校验与 SNI 使用的覆盖主机名"""
        super().__init__(host, port, timeout=timeout, context=context)
        self._tls_server_name = tls_server_name

    def connect(self) -> None:
        """建立到 URL 主机的 TCP 连接并用覆盖主机名包装 TLS"""
        http.client.HTTPConnection.connect(self)
        if self.sock is None:
            raise OSError("无法建立 TCP 连接")
        try:
            self.sock = self._context.wrap_socket(
                self.sock, server_hostname=self._tls_server_name
            )
        except BaseException:
            self.sock.close()
            self.sock = None
            raise


class WebDAVClient:
    """探测用的轻量 WebDAV HTTP 客户端"""

    def __init__(
        self,
        *,
        scheme: str,
        host: str,
        port: int,
        netloc: str,
        base_path: str,
        username: str,
        password: str,
        timeout: float,
        ssl_context: ssl.SSLContext,
        tls_server_name: str | None = None,
    ) -> None:
        """保存连接、认证与 TLS 配置"""
        self.scheme = scheme
        self.host = host
        self.port = port
        self.netloc = netloc
        self.base_path = base_path
        self.username = username
        self.password = password
        self.timeout = timeout
        self.ssl_context = ssl_context
        self.tls_server_name = tls_server_name
        self.auth_kind: str | None = None
        self.advertised_schemes: list[str] = []
        self._digest: DigestState | None = None
        self.first_challenge_headers: list[str] = []

    def join_remote(self, remote_path: str) -> str:
        """把逻辑远程路径映射到包含 WebDAV 根前缀的 URL 路径"""
        normalized = _normalize_remote_path(remote_path)
        if normalized == "/":
            return (self.base_path + "/") if self.base_path else "/"
        encoded = _encode_remote_path(normalized)
        prefix = self.base_path
        if prefix:
            return prefix + encoded
        return encoded

    def url_for(self, remote_path: str) -> str:
        """返回远程路径的绝对 URL，用于 MOVE Destination 头"""
        return f"{self.scheme}://{self.netloc}{self.join_remote(remote_path)}"

    def _build_auth_header(self, method: str, target: str) -> str:
        """生成当前会话的 Authorization 请求头"""
        if self.auth_kind == "basic":
            token = base64.b64encode(
                f"{self.username}:{self.password}".encode()
            ).decode("ascii")
            return f"Basic {token}"
        if self.auth_kind == "digest" and self._digest is not None:
            state = self._digest
            algorithm = state.algorithm.upper()
            is_session = algorithm.endswith("-SESS")
            base_algorithm = algorithm[: -len("-SESS")] if is_session else algorithm
            cnonce = secrets.token_hex(8)
            ha1 = _digest_hash(
                base_algorithm, f"{self.username}:{state.realm}:{self.password}"
            )
            if is_session:
                ha1 = _digest_hash(base_algorithm, f"{ha1}:{state.nonce}:{cnonce}")
            ha2 = _digest_hash(base_algorithm, f"{method}:{target}")
            fields = [
                f'username="{_quote_digest_value(self.username)}"',
                f'realm="{_quote_digest_value(state.realm)}"',
                f'nonce="{_quote_digest_value(state.nonce)}"',
                f'uri="{_quote_digest_value(target)}"',
            ]
            if state.qop:
                state.nc += 1
                nc = f"{state.nc:08x}"
                response = _digest_hash(
                    base_algorithm,
                    f"{ha1}:{state.nonce}:{nc}:{cnonce}:auth:{ha2}",
                )
                fields.extend(
                    [
                        f'response="{response}"',
                        "qop=auth",
                        f"nc={nc}",
                        f'cnonce="{cnonce}"',
                    ]
                )
            else:
                response = _digest_hash(base_algorithm, f"{ha1}:{state.nonce}:{ha2}")
                fields.append(f'response="{response}"')
            if state.algorithm:
                fields.append(f"algorithm={state.algorithm}")
            if state.opaque:
                fields.append(f'opaque="{_quote_digest_value(state.opaque)}"')
            return "Digest " + ", ".join(fields)
        return ""

    def _configure_auth(self, challenge_headers: list[str]) -> None:
        """根据服务端 401 挑战选择认证方式"""
        if not challenge_headers:
            raise ProbeError("服务端返回 401 但没有 WWW-Authenticate 头")
        schemes: list[str] = []
        digest_header: str | None = None
        for raw in challenge_headers:
            stripped = raw.strip()
            lowered = stripped.lower()
            if lowered.startswith("basic"):
                if "Basic" not in schemes:
                    schemes.append("Basic")
            elif lowered.startswith("digest"):
                if "Digest" not in schemes:
                    schemes.append("Digest")
                digest_header = stripped
        self.advertised_schemes = schemes
        if not schemes:
            raise ProbeError(
                "不支持的认证方式，WWW-Authenticate: " + "; ".join(challenge_headers)
            )
        if "basic" in {scheme.lower() for scheme in schemes}:
            self.auth_kind = "basic"
            self._digest = None
            return
        if digest_header is None:
            raise ProbeError("服务端只声明了 Digest 但挑战头为空")
        self.auth_kind = "digest"
        self._digest = _parse_digest_challenge(digest_header)

    def _send_once(
        self,
        method: str,
        target: str,
        headers: dict[str, str],
        body_factory: Callable[[], Any] | None,
        read_mode: str,
    ) -> HttpResponse:
        """执行一次底层 HTTP 请求并读取响应"""
        if self.scheme == "https":
            if self.tls_server_name:
                connection: http.client.HTTPConnection = _ServerNameHTTPSConnection(
                    self.host,
                    self.port,
                    timeout=self.timeout,
                    context=self.ssl_context,
                    tls_server_name=self.tls_server_name,
                )
            else:
                connection = http.client.HTTPSConnection(
                    self.host,
                    self.port,
                    timeout=self.timeout,
                    context=self.ssl_context,
                )
        else:
            connection = http.client.HTTPConnection(
                self.host, self.port, timeout=self.timeout
            )
        body = body_factory() if body_factory is not None else None
        if isinstance(body, (bytes, bytearray)):
            if not any(key.lower() == "content-length" for key in headers):
                headers = dict(headers)
                headers["Content-Length"] = str(len(body))
        elif body is not None:
            if not any(key.lower() == "content-length" for key in headers):
                raise ProbeError("流式请求必须显式提供 Content-Length")
        started = time.monotonic()
        try:
            connection.request(method, target, body=body, headers=headers)
            response = connection.getresponse()
            raw_headers = _headers_to_dict(list(response.getheaders()))
            if read_mode == "discard":
                response.read()
                content = b""
                body_size = 0
                body_sha256: str | None = None
                truncated = False
            elif read_mode == "hash":
                digest = hashlib.sha256()
                total = 0
                while True:
                    chunk = response.read(LARGE_CHUNK_SIZE)
                    if not chunk:
                        break
                    digest.update(chunk)
                    total += len(chunk)
                content = b""
                body_size = total
                body_sha256 = digest.hexdigest()
                truncated = False
            else:
                content = response.read(READ_LIMIT + 1)
                truncated = len(content) > READ_LIMIT
                if truncated:
                    content = content[:READ_LIMIT]
                body_size = len(content)
                body_sha256 = None
            elapsed = time.monotonic() - started
            return HttpResponse(
                status=response.status,
                reason=response.reason,
                headers=raw_headers,
                body=content,
                elapsed=elapsed,
                body_sha256=body_sha256,
                body_size=body_size,
                truncated=truncated,
            )
        except ssl.SSLError as exc:
            raise ProbeError(f"TLS 请求失败: {exc}") from exc
        except (OSError, http.client.HTTPException) as exc:
            raise ProbeError(f"{method} 请求失败: {exc}") from exc
        finally:
            connection.close()

    def request(
        self,
        method: str,
        remote_path: str,
        *,
        headers: dict[str, str] | None = None,
        body_factory: Callable[[], Any] | None = None,
        read_mode: str = "bytes",
        send_auth: bool = True,
        max_auth_retries: int = 2,
    ) -> HttpResponse:
        """
        发送请求，遇到 401 时自动协商认证并重试

        Args:
            method: HTTP 方法
            remote_path: 逻辑远程路径
            headers: 附加请求头
            body_factory: 每次请求生成请求体的函数（重试需要可重建）
            read_mode: ``bytes`` / ``discard`` / ``hash``
            send_auth: 是否附带 Authorization
            max_auth_retries: 401 认证重试次数

        Returns:
            HttpResponse
        """
        target = self.join_remote(remote_path)
        request_headers = dict(headers or {})
        request_headers.setdefault("User-Agent", USER_AGENT)
        request_headers.setdefault("Accept", "*/*")
        response: HttpResponse | None = None
        attempts = max_auth_retries + 1
        for attempt in range(attempts):
            current_headers = dict(request_headers)
            if send_auth and self.auth_kind:
                current_headers["Authorization"] = self._build_auth_header(
                    method, target
                )
            response = self._send_once(
                method,
                target,
                current_headers,
                body_factory,
                read_mode,
            )
            if response.status != 401 or not send_auth:
                return response
            challenges = response.header_all("www-authenticate")
            if not challenges:
                return response
            if not self.first_challenge_headers:
                self.first_challenge_headers = list(challenges)
            if attempt >= max_auth_retries:
                return response
            if self.auth_kind is None:
                self._configure_auth(challenges)
            elif self.auth_kind == "digest":
                # 处理 stale nonce 等情况，重新解析挑战
                self._configure_auth(challenges)
            else:
                return response
        assert response is not None
        return response


def _reject_password_parent_symlinks(path: Path) -> None:
    """
    拒绝密码文件路径中已存在的父级符号链接

    Args:
        path: 已展开的密码文件路径

    Raises:
        ProbeError: 某个已存在父级组件是符号链接
    """
    if os.name == "nt":
        return
    path_obj = path if path.is_absolute() else Path.cwd() / path
    for parent in reversed(path_obj.parents):
        try:
            info = os.lstat(parent)
        except FileNotFoundError:
            break
        if stat.S_ISLNK(info.st_mode):
            raise ProbeError(f"密码文件路径不能包含符号链接: {path}")


def _load_password_file(path_text: str) -> str:
    """
    安全读取并校验密码文件权限、属主与内容

    使用 ``os.open(O_RDONLY|O_NOFOLLOW)`` 打开文件，随后在已打开的描述符上
    用 ``fstat`` 校验普通文件、属主（POSIX）与权限位后再读取，避免
    ``stat``/``isfile`` 后按路径打开的 TOCTOU 与符号链接替换；Windows 在
    缺少 ``O_NOFOLLOW`` 时先 ``lstat`` 拒绝符号链接并用 ``fstat`` 核对
    inode/device。

    Args:
        path_text: 密码文件路径，支持 ``~``

    Returns:
        去掉末尾一个换行后的密码文本

    Raises:
        ProbeError: 路径为空、文件缺失/非普通文件/符号链接、权限过宽、
            属主不符或内容非法
    """
    expanded = str(path_text or "").strip()
    if not expanded:
        raise ProbeError("密码文件路径不能为空")
    path = Path(os.path.expanduser(expanded))
    _reject_password_parent_symlinks(path)
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    pre_info: os.stat_result | None = None
    if not getattr(os, "O_NOFOLLOW", 0):
        try:
            pre_info = os.lstat(path)
        except FileNotFoundError as exc:
            raise ProbeError(f"密码文件不存在或不是普通文件: {path}") from exc
        if stat.S_ISLNK(pre_info.st_mode):
            raise ProbeError(f"密码文件不能是符号链接: {path}")
        if not stat.S_ISREG(pre_info.st_mode):
            raise ProbeError(f"密码文件不存在或不是普通文件: {path}")
    try:
        fd = os.open(path, flags)
    except FileNotFoundError as exc:
        raise ProbeError(f"密码文件不存在或不是普通文件: {path}") from exc
    except OSError as exc:
        lowered = str(exc).lower()
        if (
            getattr(exc, "errno", None) == errno.ELOOP
            or "symlink" in lowered
            or "symbolic link" in lowered
        ):
            raise ProbeError(f"密码文件不能是符号链接: {path}") from exc
        raise ProbeError(f"密码文件不存在或不是普通文件: {path}: {exc}") from exc
    try:
        info = os.fstat(fd)
        if pre_info is not None and (pre_info.st_ino, pre_info.st_dev) != (
            info.st_ino,
            info.st_dev,
        ):
            raise ProbeError(f"密码文件在打开期间发生变化: {path}")
        if not stat.S_ISREG(info.st_mode):
            raise ProbeError(f"密码文件不存在或不是普通文件: {path}")
        if os.name != "nt":
            expected_uid = os.geteuid()
            if info.st_uid != expected_uid:
                raise ProbeError(
                    f"密码文件属主 uid {info.st_uid} 与当前用户 {expected_uid} 不符: "
                    f"{path}"
                )
            mode = stat.S_IMODE(info.st_mode)
            if mode & 0o077:
                raise ProbeError(
                    f"密码文件权限过宽（{oct(mode)}），请执行 chmod 600 {path}"
                )
        try:
            with os.fdopen(fd, "r", encoding="utf-8", newline="") as handle:
                fd = -1
                text = handle.read()
        except (OSError, UnicodeError) as exc:
            raise ProbeError(f"无法读取密码文件 {path}: {exc}") from exc
    finally:
        if fd >= 0:
            os.close(fd)
    if text.endswith("\r\n"):
        text = text[:-2]
    elif text.endswith("\n"):
        text = text[:-1]
    if not text:
        raise ProbeError(f"密码文件内容为空: {path}")
    if "\n" in text or "\r" in text:
        raise ProbeError("密码文件只能包含一行密码")
    return text


def _parse_url(raw_url: str) -> tuple[str, str, int, str, str]:
    """解析并校验 WebDAV URL，返回 scheme/host/port/netloc/base_path

    错误信息使用固定脱敏文案，不回显原始 URL，也不拼接底层解析异常文本，
    避免误填的 userinfo 凭据或误当成端口的片段泄露到终端或日志。
    """
    try:
        parts = urlsplit(raw_url)
    except ValueError:
        raise ProbeError("URL 无法解析") from None
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ProbeError("URL 必须是 http:// 或 https://")
    try:
        hostname = parts.hostname
    except ValueError:
        raise ProbeError("URL 无法解析") from None
    if not hostname:
        raise ProbeError("URL 缺少主机名")
    if parts.username is not None or parts.password is not None:
        raise ProbeError(
            "URL 不允许包含用户名或密码，请使用 --username 与 --password-file"
        )
    if parts.query or parts.fragment:
        raise ProbeError("URL 不允许包含查询参数或锚点")
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError:
        raise ProbeError("URL 端口无效") from None
    raw_path = parts.path or ""
    if raw_path and raw_path != "/":
        segments = [segment for segment in raw_path.split("/") if segment]
        for segment in segments:
            decoded = unquote(segment)
            if decoded in {".", ".."}:
                raise ProbeError("URL 路径不允许包含 . 或 ..")
        base_path = "/" + "/".join(
            quote(unquote(segment), safe="") for segment in segments
        )
    else:
        base_path = ""
    return scheme, hostname, port, parts.netloc, base_path


class ProbeSession:
    """单个 WebDAV URL 的探测会话"""

    def __init__(
        self,
        *,
        url: str,
        username: str,
        password: str,
        test_root: str,
        timeout: float,
        ca_file: str | None,
        insecure: bool,
        large_mb: int,
        allow_insecure_http: bool = False,
        tls_server_name: str | None = None,
    ) -> None:
        """保存探测参数并初始化结果列表"""
        self.url = url
        self.username = username
        self.password = password
        self.test_root = test_root
        self.timeout = timeout
        self.ca_file = os.path.expanduser(ca_file) if ca_file else None
        self.insecure = insecure
        self.large_mb = large_mb
        self.allow_insecure_http = allow_insecure_http
        self.tls_server_name = (tls_server_name or "").strip() or None
        self.results: list[CheckResult] = []
        self.client: WebDAVClient | None = None
        self.tls_report: TlsReport | None = None
        self.probe_dir: str = ""
        self.created_files: set[str] = set()
        self.created_dirs: list[str] = []
        self.auth_notes: list[str] = []

    def record(self, name: str, status: str, detail: str) -> None:
        """记录并打印一项探测结果，输出前转义控制字符"""
        safe_name = _escape_control(name)
        safe_detail = _escape_control(detail)
        self.results.append(
            CheckResult(name=safe_name, status=status, detail=safe_detail)
        )
        print(f"[{status}] {safe_name}: {safe_detail}", flush=True)

    def request(
        self,
        method: str,
        remote_path: str,
        *,
        headers: dict[str, str] | None = None,
        body_factory: Callable[[], Any] | None = None,
        read_mode: str = "bytes",
        send_auth: bool = True,
    ) -> HttpResponse:
        """通过会话客户端发请求，并确认已初始化"""
        if self.client is None:
            raise ProbeError("客户端尚未初始化")
        return self.client.request(
            method,
            remote_path,
            headers=headers,
            body_factory=body_factory,
            read_mode=read_mode,
            send_auth=send_auth,
        )

    def propfind(
        self,
        remote_path: str,
        depth: str,
    ) -> tuple[HttpResponse, ET.Element | None, str | None]:
        """发送 PROPFIND 并解析 XML"""
        headers = {
            "Depth": str(depth),
            "Content-Type": "application/xml; charset=utf-8",
        }
        response = self.request(
            "PROPFIND",
            remote_path,
            headers=headers,
            body_factory=lambda: XML_PROPFIND_BODY,
        )
        if response.status not in {200, 207}:
            return response, None, None
        try:
            root = ET.fromstring(response.body)
        except ET.ParseError as exc:
            return response, None, f"XML 解析失败: {exc}"
        return response, root, None

    def _propfind_summary(self, root: ET.Element) -> tuple[int, bool, bool, list[str]]:
        """提取 PROPFIND multistatus 的条目与属性存在情况"""
        entries = 0
        has_size = False
        has_mtime = False
        hrefs: list[str] = []
        for response_node in root.findall("d:response", XML_NS):
            entries += 1
            href = response_node.findtext("d:href", default="", namespaces=XML_NS)
            if href:
                hrefs.append(unquote(href))
            for propstat in response_node.findall("d:propstat", XML_NS):
                prop = propstat.find("d:prop", XML_NS)
                if prop is None:
                    continue
                if prop.find("d:getcontentlength", XML_NS) is not None:
                    has_size = True
                if prop.find("d:getlastmodified", XML_NS) is not None:
                    has_mtime = True
        return entries, has_size, has_mtime, hrefs

    def _assert_inside_probe_dir(self, remote_path: str) -> None:
        """确保清理与写操作只能作用于探测目录内"""
        normalized = _normalize_remote_path(remote_path).rstrip("/") or "/"
        probe = self.probe_dir.rstrip("/")
        if probe and normalized != probe and not normalized.startswith(probe + "/"):
            raise ProbeError(
                f"拒绝操作探测目录之外的路径: {remote_path!r}（探测目录 {probe!r}）"
            )

    def put_bytes(self, remote_path: str, content: bytes) -> HttpResponse:
        """PUT 小型字节内容并登记清理路径"""
        self._assert_inside_probe_dir(remote_path)
        self.created_files.add(_normalize_remote_path(remote_path))
        return self.request(
            "PUT",
            remote_path,
            headers={"Content-Type": "application/octet-stream"},
            body_factory=lambda: content,
        )

    def delete_path(
        self, remote_path: str, *, collection: bool = False
    ) -> HttpResponse:
        """DELETE 探测目录内的路径"""
        self._assert_inside_probe_dir(remote_path)
        target = remote_path
        if collection and not target.endswith("/"):
            target += "/"
        return self.request("DELETE", target)

    def cleanup(self) -> bool:
        """删除脚本创建的全部文件与目录，并确认探测目录已消失"""
        if not self.probe_dir or self.client is None:
            return True
        cleanup_errors: list[str] = []
        # 先删文件，再删子目录，最后删探测目录，兼容 DELETE 集合不递归的服务端
        for path in sorted(self.created_files, key=len, reverse=True):
            try:
                response = self.delete_path(path)
                if response.status not in {200, 202, 204, 404}:
                    cleanup_errors.append(f"DELETE {path} -> {response.status}")
            except ProbeError as exc:
                cleanup_errors.append(f"DELETE {path} -> {exc}")
        for directory in sorted(self.created_dirs, key=len, reverse=True):
            try:
                response = self.delete_path(directory, collection=True)
                if response.status not in {200, 202, 204, 404}:
                    cleanup_errors.append(f"DELETE {directory}/ -> {response.status}")
            except ProbeError as exc:
                cleanup_errors.append(f"DELETE {directory}/ -> {exc}")
        try:
            response, _, _ = self.propfind(self.probe_dir, "0")
            if response.status == 404:
                if cleanup_errors:
                    self.record(
                        "清理",
                        STATUS_WARN,
                        "探测目录已删除，但部分条目清理返回异常: "
                        + "; ".join(cleanup_errors),
                    )
                else:
                    self.record("清理", STATUS_PASS, "探测目录与临时文件已清理干净")
                return True
            self.record(
                "清理",
                STATUS_FAIL,
                f"探测目录仍存在（PROPFIND 状态 {response.status}），"
                f"请手动删除: {self.probe_dir}",
            )
            return False
        except ProbeError as exc:
            self.record(
                "清理",
                STATUS_WARN,
                f"无法确认清理结果（{exc}），如目录仍存在请手动删除: {self.probe_dir}",
            )
            return False

    def run(self) -> bool:
        """执行完整探测流程"""
        print(f"\n=== 探测 {_redact_url(self.url)} ===", flush=True)
        try:
            scheme, host, port, netloc, base_path = _parse_url(self.url)
        except ProbeError as exc:
            self.record("URL 解析", STATUS_FAIL, str(exc))
            return False
        print(
            f"[INFO] 目标: {_escape_control(scheme)}://{_escape_control(host)}:"
            f"{port}{_escape_control(base_path or '')}",
            flush=True,
        )
        if scheme == "http":
            if not self.allow_insecure_http:
                self.record(
                    "传输安全",
                    STATUS_FAIL,
                    "使用明文 HTTP 且未显式指定 --allow-insecure-http；"
                    "已拒绝发送用户名和密码",
                )
                return False
            self.record(
                "传输安全",
                STATUS_WARN,
                "已通过 --allow-insecure-http 显式允许明文 HTTP，用户名和密码会"
                "明文经过网络；正式后端还需要显式 allow_insecure_http: true",
            )
        # 先检查测试根路径，避免后续任何写操作
        try:
            normalized_test_root = _normalize_remote_path(self.test_root)
        except ProbeError as exc:
            self.record("测试根路径", STATUS_FAIL, str(exc))
            return False
        if normalized_test_root == "/":
            self.record(
                "测试根路径",
                STATUS_FAIL,
                "不允许使用 WebDAV 根目录 / 作为测试根路径，请指定专用子目录",
            )
            return False
        self.test_root = normalized_test_root.rstrip("/") or "/"
        abort_after_tls = False
        try:
            if scheme == "https":
                self._probe_and_setup_tls(host, port)
                if (
                    self.tls_report is not None
                    and not self.tls_report.verified
                    and not self.insecure
                ):
                    abort_after_tls = True
            if not abort_after_tls:
                ssl_context = self._build_operation_ssl_context()
                self.client = WebDAVClient(
                    scheme=scheme,
                    host=host,
                    port=port,
                    netloc=netloc,
                    base_path=base_path,
                    username=self.username,
                    password=self.password,
                    timeout=self.timeout,
                    ssl_context=ssl_context,
                    tls_server_name=self.tls_server_name,
                )
                if self._check_connection_and_auth() and self._check_test_root():
                    self._create_probe_dir()
                    self._run_protocol_checks()
        except ProbeError as exc:
            self.record("探测执行", STATUS_FAIL, str(exc))
        finally:
            if self.client is not None and self.probe_dir:
                self.cleanup()
            self._print_summary()
        return not any(result.status == STATUS_FAIL for result in self.results)

    def _probe_and_setup_tls(self, host: str, port: int) -> None:
        """探测 HTTPS 证书并输出证书诊断信息"""
        report = probe_tls(
            host,
            port,
            self.timeout,
            ca_file=self.ca_file,
            insecure=self.insecure,
            tls_server_name=self.tls_server_name,
        )
        self.tls_report = report
        if self.tls_server_name:
            print(
                "[INFO] TLS 校验/SNI 主机名（--tls-server-name）: "
                f"{_escape_control(self.tls_server_name)}",
                flush=True,
            )
        fingerprint = _escape_control(report.fingerprint_sha256 or "<未知>")
        print(f"[INFO] 证书 SHA-256 指纹: {fingerprint}", flush=True)
        if report.subject:
            print(f"[INFO] Subject: {_escape_control(report.subject)}", flush=True)
        if report.issuer:
            print(f"[INFO] Issuer: {_escape_control(report.issuer)}", flush=True)
        if report.not_before or report.not_after:
            print(
                f"[INFO] 有效期: {_escape_control(report.not_before or '<未知>')} ~ "
                f"{_escape_control(report.not_after or '<未知>')}",
                flush=True,
            )
        san_display = (
            ", ".join(_escape_control(item) for item in report.san_entries)
            if report.san_entries
            else "<无法读取或缺失>"
        )
        print(f"[INFO] SAN: {san_display}", flush=True)
        effective_host = self.tls_server_name or host
        safe_host = _escape_control(effective_host)
        host_label = (
            " --tls-server-name 指定的主机名"
            if self.tls_server_name
            else "当前访问主机"
        )
        if report.san_matches_host is True:
            print(f"[INFO] 证书 SAN 匹配{host_label}: {safe_host}", flush=True)
        elif report.san_matches_host is False:
            print(f"[WARN] 证书 SAN 不包含{host_label}: {safe_host}", flush=True)
        else:
            print("[WARN] 无法确认证书 SAN 是否匹配当前主机", flush=True)
        if self.insecure:
            self.record("TLS", STATUS_WARN, "已显式使用 --insecure 跳过证书校验")
            return
        if report.verified:
            if self.ca_file:
                self.record(
                    "TLS",
                    STATUS_PASS,
                    f"证书校验通过（使用 ca_file: {self.ca_file}）",
                )
            else:
                self.record("TLS", STATUS_PASS, "证书校验通过（系统信任库）")
        else:
            self.record(
                "TLS",
                STATUS_FAIL,
                f"证书校验未通过：{report.error}；已停止后续请求，不会向未验证的"
                "连接发送凭据。请使用 --ca-file 信任证书或 --tls-server-name "
                "指定证书主机名，或仅诊断时显式使用 --insecure",
            )
            if report.san_matches_host is False:
                target_label = (
                    "--tls-server-name 指定的主机名"
                    if self.tls_server_name
                    else "当前访问主机/IP"
                )
                print(
                    f"[INFO] 即使把该证书加入 ca_file，由于 SAN 不含{target_label}，"
                    "主机名校验仍会失败；可选方案：用证书覆盖的主机名访问、"
                    "通过 --tls-server-name 指定证书主机名、重签证书并加入当前 IP "
                    "的 SAN，或显式接受 verify_tls: false 的风险。",
                    flush=True,
                )
            elif report.san_matches_host is True:
                if self.tls_server_name:
                    print(
                        "[INFO] 证书 SAN 匹配 --tls-server-name 指定的主机名；"
                        "可将该证书保存为 PEM 文件并配置 ca_file 与 tls_server_name，"
                        "避免关闭 TLS 校验。",
                        flush=True,
                    )
                else:
                    print(
                        "[INFO] 证书 SAN 匹配当前主机；可将该证书保存为 PEM 文件并"
                        "配置 ca_file，避免关闭 TLS 校验。",
                        flush=True,
                    )

    def _build_operation_ssl_context(self) -> ssl.SSLContext:
        """根据 TLS 探测结果决定后续请求使用的 SSL 上下文"""
        if self.insecure:
            return _make_ssl_context(verify=False, ca_file=None)
        if self.tls_report is not None and not self.tls_report.verified:
            raise ProbeError(
                "TLS 证书校验未通过，拒绝继续发送凭据；请使用 --ca-file 信任证书"
                "或 --tls-server-name 指定证书主机名，或仅诊断时显式使用 --insecure"
            )
        return _make_ssl_context(verify=True, ca_file=self.ca_file)

    def _check_connection_and_auth(self) -> bool:
        """检查根 URL、认证挑战与 OPTIONS"""
        assert self.client is not None
        try:
            response, root, parse_error = self.propfind("/", "0")
        except ProbeError as exc:
            self.record("连接与认证", STATUS_FAIL, str(exc))
            return False
        if self.client.first_challenge_headers:
            print(
                "[INFO] 未认证请求返回的 WWW-Authenticate: "
                + _escape_control(" | ".join(self.client.first_challenge_headers)),
                flush=True,
            )
        if self.client.auth_kind is None:
            print("[INFO] 服务端未要求认证（或根路径未返回 401）", flush=True)
        else:
            print(
                "[INFO] 服务端声明的认证方式: "
                + _escape_control(", ".join(self.client.advertised_schemes))
                + f"；探测脚本选择: {self.client.auth_kind}",
                flush=True,
            )
        if response.status == 401:
            self.record(
                "连接与认证",
                STATUS_FAIL,
                "401 认证失败，请检查用户名/密码或认证方式",
            )
            return False
        if parse_error:
            self.record("根 PROPFIND", STATUS_FAIL, parse_error)
        elif response.status not in {200, 207}:
            self.record(
                "根 PROPFIND",
                STATUS_FAIL,
                f"状态 {response.status} {response.reason}，请检查 --url 是否指向"
                " WebDAV 根路径",
            )
            return False
        else:
            assert root is not None
            entries, has_size, has_mtime, _ = self._propfind_summary(root)
            detail = f"状态 {response.status}，返回 {entries} 个条目"
            if not has_size or not has_mtime:
                detail += "；部分属性缺失"
            self.record("根 PROPFIND", STATUS_PASS, detail)
        try:
            options = self.request("OPTIONS", "/")
            dav = options.header("dav") or "<缺失>"
            allow = options.header("allow") or "<缺失>"
            self.record(
                "OPTIONS",
                STATUS_PASS if options.status == 200 else STATUS_INFO,
                f"状态 {options.status}，DAV: {dav}，Allow: {allow}",
            )
        except ProbeError as exc:
            self.record("OPTIONS", STATUS_WARN, str(exc))
        return True

    def _check_test_root(self) -> bool:
        """确认用户指定的测试根目录存在且可列出"""
        try:
            response, root, parse_error = self.propfind(self.test_root + "/", "0")
        except ProbeError as exc:
            self.record("测试根路径", STATUS_FAIL, str(exc))
            return False
        if response.status == 404:
            self.record(
                "测试根路径",
                STATUS_FAIL,
                f"测试根目录不存在: {self.test_root}；请先在 NAS 创建该目录，"
                "并确认它位于 WebDAV 暴露范围内",
            )
            return False
        if response.status not in {200, 207}:
            self.record(
                "测试根路径",
                STATUS_FAIL,
                f"PROPFIND 状态 {response.status} {response.reason}",
            )
            return False
        if parse_error:
            self.record("测试根路径", STATUS_FAIL, parse_error)
            return False
        assert root is not None
        entries, _, _, _ = self._propfind_summary(root)
        self.record(
            "测试根路径",
            STATUS_PASS,
            f"{self.test_root} 存在且可访问（返回 {entries} 个条目）",
        )
        return True

    def _create_probe_dir(self) -> None:
        """在测试根目录下创建唯一探测目录"""
        self.probe_dir = self.test_root + "/.nasphotosync-probe-" + uuid.uuid4().hex[:8]
        self.created_dirs.append(self.probe_dir)
        response = self.request("MKCOL", self.probe_dir + "/")
        if not 200 <= response.status < 300:
            raise ProbeError(
                f"创建探测目录失败: MKCOL {self.probe_dir}/ -> "
                f"{response.status} {response.reason}"
            )
        self.record(
            "创建探测目录",
            STATUS_PASS,
            f"已创建 {self.probe_dir}/（状态 {response.status}）",
        )

    def _run_protocol_checks(self) -> None:
        """执行全部读写、移动与清理探测"""
        assert self.client is not None
        # 子目录与重复 MKCOL
        subdir = self.probe_dir + "/subdir"
        self.created_dirs.append(subdir)
        try:
            response = self.request("MKCOL", subdir + "/")
            if 200 <= response.status < 300:
                self.record(
                    "MKCOL 子目录",
                    STATUS_PASS,
                    f"状态 {response.status}",
                )
            else:
                self.record(
                    "MKCOL 子目录",
                    STATUS_FAIL,
                    f"状态 {response.status} {response.reason}",
                )
            again = self.request("MKCOL", subdir + "/")
            if again.status == 405:
                self.record(
                    "重复 MKCOL",
                    STATUS_PASS,
                    "已存在目录返回 405（符合后端 ensure_dir 预期）",
                )
            else:
                self.record(
                    "重复 MKCOL",
                    STATUS_WARN,
                    f"已存在目录返回 {again.status} {again.reason}（后端需按实际"
                    "状态兼容处理）",
                )
        except ProbeError as exc:
            self.record("MKCOL 子目录", STATUS_FAIL, str(exc))

        # 基本 PUT/HEAD/GET
        hello_body = b"nas-photosync webdav probe\n"
        hello_path = self.probe_dir + "/hello.txt"
        try:
            put_resp = self.put_bytes(hello_path, hello_body)
            if 200 <= put_resp.status < 300:
                self.record("PUT 小文件", STATUS_PASS, f"状态 {put_resp.status}")
            else:
                self.record(
                    "PUT 小文件",
                    STATUS_FAIL,
                    f"状态 {put_resp.status} {put_resp.reason}",
                )
            head_resp = self.request("HEAD", hello_path)
            content_length = head_resp.header("content-length")
            head_ok = (
                head_resp.status == 200
                and content_length is not None
                and content_length.strip() == str(len(hello_body))
            )
            if head_ok:
                self.record(
                    "HEAD",
                    STATUS_PASS,
                    f"状态 200，Content-Length={content_length}",
                )
            elif head_resp.status == 200:
                self.record(
                    "HEAD",
                    STATUS_WARN,
                    f"状态 200，但 Content-Length={content_length!r} "
                    f"与期望 {len(hello_body)} 不符或缺失",
                )
            else:
                self.record(
                    "HEAD",
                    STATUS_FAIL,
                    f"状态 {head_resp.status} {head_resp.reason}",
                )
            get_resp = self.request("GET", hello_path)
            if get_resp.status == 200 and get_resp.body == hello_body:
                self.record("GET 小文件", STATUS_PASS, "内容与上传一致")
            else:
                self.record(
                    "GET 小文件",
                    STATUS_FAIL,
                    f"状态 {get_resp.status}，长度 {len(get_resp.body)}，"
                    f"期望 {len(hello_body)}",
                )
        except ProbeError as exc:
            self.record("PUT/HEAD/GET 小文件", STATUS_FAIL, str(exc))

        # 中文、空格、# 等特殊字符路径
        unicode_path = self.probe_dir + "/中文 文件 #1.txt"
        unicode_body = b"unicode-ok\n"
        try:
            put_resp = self.put_bytes(unicode_path, unicode_body)
            if 200 <= put_resp.status < 300:
                self.record(
                    "PUT 中文/空格路径",
                    STATUS_PASS,
                    f"状态 {put_resp.status}",
                )
            else:
                self.record(
                    "PUT 中文/空格路径",
                    STATUS_FAIL,
                    f"状态 {put_resp.status} {put_resp.reason}",
                )
            get_resp = self.request("GET", unicode_path)
            if get_resp.status == 200 and get_resp.body == unicode_body:
                self.record("GET 中文/空格路径", STATUS_PASS, "内容一致")
            else:
                self.record(
                    "GET 中文/空格路径",
                    STATUS_FAIL,
                    f"状态 {get_resp.status}，内容不一致或缺失",
                )
        except ProbeError as exc:
            self.record("中文/空格路径", STATUS_FAIL, str(exc))

        # PROPFIND Depth 1 与 infinity
        try:
            depth1, root, parse_error = self.propfind(self.probe_dir + "/", "1")
            if depth1.status in {200, 207} and parse_error is None and root is not None:
                entries, has_size, has_mtime, hrefs = self._propfind_summary(root)
                names = [PurePosixPath(href).name for href in hrefs]
                contains_hello = any(name == "hello.txt" for name in names)
                detail = (
                    f"状态 {depth1.status}，条目 {entries}，"
                    f"包含 hello.txt={contains_hello}，"
                    f"getcontentlength={has_size}，getlastmodified={has_mtime}"
                )
                if not has_size:
                    self.record(
                        "PROPFIND 属性",
                        STATUS_WARN,
                        "响应不含 getcontentlength，remote_size 需依赖 HEAD",
                    )
                if not has_mtime:
                    self.record(
                        "PROPFIND 属性",
                        STATUS_WARN,
                        "响应不含 getlastmodified，过期 .temp 清理将跳过这些文件",
                    )
                self.record(
                    "PROPFIND Depth: 1",
                    STATUS_PASS if contains_hello and has_size else STATUS_WARN,
                    detail,
                )
            elif parse_error:
                self.record("PROPFIND Depth: 1", STATUS_FAIL, parse_error)
            else:
                self.record(
                    "PROPFIND Depth: 1",
                    STATUS_FAIL,
                    f"状态 {depth1.status} {depth1.reason}",
                )
        except ProbeError as exc:
            self.record("PROPFIND Depth: 1", STATUS_FAIL, str(exc))
        try:
            infinity, _, parse_error = self.propfind(self.probe_dir + "/", "infinity")
            if infinity.status in {200, 207} and parse_error is None:
                self.record(
                    "PROPFIND Depth: infinity",
                    STATUS_INFO,
                    "服务端支持；当前后端仍计划使用 Depth: 1 逐层遍历",
                )
            else:
                self.record(
                    "PROPFIND Depth: infinity",
                    STATUS_WARN,
                    f"状态 {infinity.status} {infinity.reason}（后端不依赖此模式）",
                )
        except ProbeError as exc:
            self.record("PROPFIND Depth: infinity", STATUS_WARN, str(exc))

        # MOVE Overwrite: F 不覆盖已有目标
        self._check_move_no_overwrite()
        # MOVE Overwrite: T 替换
        self._check_move_replace()

        # DELETE 与 404
        try:
            delete_resp = self.delete_path(hello_path)
            if 200 <= delete_resp.status < 300:
                self.record(
                    "DELETE 文件",
                    STATUS_PASS,
                    f"状态 {delete_resp.status}",
                )
            else:
                self.record(
                    "DELETE 文件",
                    STATUS_FAIL,
                    f"状态 {delete_resp.status} {delete_resp.reason}",
                )
            check = self.request("GET", hello_path)
            if check.status == 404:
                self.record("删除后 GET", STATUS_PASS, "返回 404")
            else:
                self.record(
                    "删除后 GET",
                    STATUS_FAIL,
                    f"状态 {check.status}，期望 404",
                )
            second_delete = self.delete_path(hello_path)
            if second_delete.status == 404:
                self.record("重复 DELETE", STATUS_PASS, "返回 404")
            else:
                self.record(
                    "重复 DELETE",
                    STATUS_INFO,
                    f"返回 {second_delete.status}（后端会把 404 视为成功）",
                )
            missing = self.request("GET", self.probe_dir + "/not-exists.txt")
            if missing.status == 404:
                self.record("不存在文件 GET", STATUS_PASS, "返回 404")
            else:
                self.record(
                    "不存在文件 GET",
                    STATUS_WARN,
                    f"返回 {missing.status}，期望 404",
                )
        except ProbeError as exc:
            self.record("DELETE 探测", STATUS_FAIL, str(exc))

        # 大文件上传与下载
        if self.large_mb > 0:
            self._check_large_file()
        else:
            self.record("大文件探测", STATUS_SKIP, "已通过 --large-mb 0 跳过")

    def _check_move_no_overwrite(self) -> None:
        """验证 MOVE Overwrite: F 不覆盖已有目标"""
        assert self.client is not None
        try:
            source_path = self.probe_dir + "/move-source.txt"
            existing_path = self.probe_dir + "/existing.txt"
            source_body = b"move-source-content"
            existing_body = b"existing-must-stay"
            put_a = self.put_bytes(source_path, source_body)
            put_b = self.put_bytes(existing_path, existing_body)
            if not (200 <= put_a.status < 300 and 200 <= put_b.status < 300):
                self.record(
                    "MOVE Overwrite: F",
                    STATUS_FAIL,
                    f"准备测试文件失败: source={put_a.status}, existing={put_b.status}",
                )
                return
            response = self.request(
                "MOVE",
                source_path,
                headers={
                    "Destination": self.client.url_for(existing_path),
                    "Overwrite": "F",
                },
            )
            get_existing = self.request("GET", existing_path)
            unchanged = (
                get_existing.status == 200 and get_existing.body == existing_body
            )
            if response.status == 412 and unchanged:
                self.created_files.add(existing_path)
                self.record(
                    "MOVE Overwrite: F",
                    STATUS_PASS,
                    "目标存在时返回 412，原文件内容未被覆盖",
                )
            elif 200 <= response.status < 300:
                self.created_files.add(existing_path)
                self.record(
                    "MOVE Overwrite: F",
                    STATUS_FAIL,
                    f"危险：服务端返回 {response.status}，可能忽略了 Overwrite: F"
                    f"（目标内容保持原样={unchanged}）；该服务端不能直接用于"
                    " atomic_no_overwrite",
                )
            else:
                self.record(
                    "MOVE Overwrite: F",
                    STATUS_WARN,
                    f"目标存在时返回 {response.status} {response.reason}，"
                    f"期望 412；原文件内容保持不变={unchanged}",
                )
            # 不冲突的 MOVE 应成功
            source_ok = self.put_bytes(
                self.probe_dir + "/move-source-2.txt", b"move-new-content"
            )
            if 200 <= source_ok.status < 300:
                moved_path = self.probe_dir + "/moved.txt"
                self.created_files.add(moved_path)
                move_new = self.request(
                    "MOVE",
                    self.probe_dir + "/move-source-2.txt",
                    headers={
                        "Destination": self.client.url_for(moved_path),
                        "Overwrite": "F",
                    },
                )
                get_moved = self.request("GET", moved_path)
                if (
                    200 <= move_new.status < 300
                    and get_moved.status == 200
                    and get_moved.body == b"move-new-content"
                ):
                    self.record(
                        "MOVE 新目标",
                        STATUS_PASS,
                        f"状态 {move_new.status}，目标内容一致",
                    )
                else:
                    self.record(
                        "MOVE 新目标",
                        STATUS_FAIL,
                        f"MOVE 状态 {move_new.status}，GET 状态 {get_moved.status}",
                    )
            else:
                self.record(
                    "MOVE 新目标",
                    STATUS_FAIL,
                    f"准备源文件失败: {source_ok.status}",
                )
        except ProbeError as exc:
            self.record("MOVE 探测", STATUS_FAIL, str(exc))

    def _check_move_replace(self) -> None:
        """验证 MOVE Overwrite: T 可替换目标"""
        try:
            source_path = self.probe_dir + "/replace-source.txt"
            target_path = self.probe_dir + "/replace-target.txt"
            put_src = self.put_bytes(source_path, b"replacement-content")
            put_dst = self.put_bytes(target_path, b"old-content")
            if not (200 <= put_src.status < 300 and 200 <= put_dst.status < 300):
                self.record(
                    "MOVE Overwrite: T",
                    STATUS_FAIL,
                    f"准备文件失败: source={put_src.status}, target={put_dst.status}",
                )
                return
            destination = (
                self.client.url_for(target_path) if self.client is not None else ""
            )
            response = self.request(
                "MOVE",
                source_path,
                headers={"Destination": destination, "Overwrite": "T"},
            )
            get_target = self.request("GET", target_path)
            if (
                200 <= response.status < 300
                and get_target.status == 200
                and get_target.body == b"replacement-content"
            ):
                self.record(
                    "MOVE Overwrite: T",
                    STATUS_PASS,
                    f"状态 {response.status}，目标已被正确替换",
                )
            else:
                self.record(
                    "MOVE Overwrite: T",
                    STATUS_FAIL,
                    f"MOVE 状态 {response.status}，GET 状态 {get_target.status}，"
                    "内容可能未替换",
                )
        except ProbeError as exc:
            self.record("MOVE Overwrite: T", STATUS_FAIL, str(exc))

    def _check_large_file(self) -> None:
        """上传/下载大文件并测量吞吐，探测服务端请求限制"""
        assert self.client is not None
        size = self.large_mb * 1024 * 1024
        remote_path = self.probe_dir + "/large.bin"
        self.created_files.add(remote_path)
        digest = pattern_sha256(size)
        try:
            response = self.request(
                "PUT",
                remote_path,
                headers={
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(size),
                },
                body_factory=lambda: PatternReader(size),
                read_mode="discard",
            )
            if not 200 <= response.status < 300:
                status = (
                    STATUS_WARN
                    if response.status in {413, 507, 408, 504}
                    else STATUS_FAIL
                )
                self.record(
                    "大文件 PUT",
                    status,
                    f"{self.large_mb} MiB 返回 {response.status} "
                    f"{response.reason}（可能是服务端/反代请求体大小或超时限制）",
                )
                return
            throughput = size / (1024 * 1024) / max(response.elapsed, 0.001)
            self.record(
                "大文件 PUT",
                STATUS_PASS,
                f"{self.large_mb} MiB 状态 {response.status}，"
                f"耗时 {response.elapsed:.2f}s，约 {throughput:.1f} MiB/s",
            )
            head = self.request("HEAD", remote_path)
            content_length = head.header("content-length")
            if (
                head.status == 200
                and content_length is not None
                and content_length.strip() == str(size)
            ):
                self.record(
                    "大文件 HEAD",
                    STATUS_PASS,
                    f"Content-Length={content_length}",
                )
            else:
                self.record(
                    "大文件 HEAD",
                    STATUS_WARN,
                    f"状态 {head.status}，Content-Length={content_length!r}，"
                    f"期望 {size}",
                )
            get_response = self.request("GET", remote_path, read_mode="hash")
            if get_response.status != 200:
                self.record(
                    "大文件 GET",
                    STATUS_FAIL,
                    f"状态 {get_response.status} {get_response.reason}",
                )
                return
            get_throughput = size / (1024 * 1024) / max(get_response.elapsed, 0.001)
            if get_response.body_sha256 == digest:
                self.record(
                    "大文件 GET",
                    STATUS_PASS,
                    f"下载内容 SHA-256 一致，耗时 {get_response.elapsed:.2f}s，"
                    f"约 {get_throughput:.1f} MiB/s",
                )
            else:
                self.record(
                    "大文件 GET",
                    STATUS_FAIL,
                    "下载内容 SHA-256 不一致",
                )
        except ProbeError as exc:
            self.record("大文件探测", STATUS_FAIL, str(exc))
        finally:
            try:
                self.delete_path(remote_path)
                self.created_files.discard(remote_path)
            except ProbeError:
                pass

    def _print_summary(self) -> None:
        """输出汇总和面向配置的建议"""
        counts = dict.fromkeys(
            (
                STATUS_PASS,
                STATUS_WARN,
                STATUS_FAIL,
                STATUS_INFO,
                STATUS_SKIP,
            ),
            0,
        )
        for result in self.results:
            counts[result.status] = counts.get(result.status, 0) + 1
        print(
            "\n--- 汇总 ---\n"
            f"PASS={counts[STATUS_PASS]} WARN={counts[STATUS_WARN]} "
            f"FAIL={counts[STATUS_FAIL]} INFO={counts[STATUS_INFO]} "
            f"SKIP={counts[STATUS_SKIP]}",
            flush=True,
        )
        if self.tls_report is not None:
            if self.tls_report.verified:
                if self.ca_file:
                    print(
                        "建议 TLS: verify_tls: true 且 ca_file 指向 "
                        f"{_escape_control(self.ca_file)}"
                    )
                else:
                    print("建议 TLS: verify_tls: true（当前系统信任库已通过校验）")
            elif self.insecure:
                print("提示 TLS: 本次使用了 --insecure，正式配置请优先走 ca_file")
            else:
                print(
                    "提示 TLS: 默认校验未通过；请根据上方证书 SAN 信息选择 ca_file "
                    "固定证书或与维护者讨论显式降级方案"
                )
        if self.client is not None and self.client.auth_kind:
            print(
                "认证方式: 服务端声明 "
                f"{_escape_control(self.client.advertised_schemes)}，"
                f"探测使用 {self.client.auth_kind}；后端默认 auth: auto 可按挑战协商"
            )
        move_results = [
            result for result in self.results if result.name.startswith("MOVE")
        ]
        if any(result.status == STATUS_FAIL for result in move_results):
            print("注意: MOVE 相关测试存在 FAIL，请先解决后再启用 WebDAV 后端")
        elif move_results:
            print("MOVE 不覆盖/替换语义探测通过，可作为 atomic_no_overwrite 实测依据")


def _build_parser() -> argparse.ArgumentParser:
    """构造命令行参数解析器"""
    parser = argparse.ArgumentParser(
        description=(
            "探测 WebDAV 服务的 TLS、认证、PROPFIND 与 MOVE 语义；"
            "只操作 --test-root 下的临时探测目录"
        )
    )
    parser.add_argument(
        "--url",
        action="append",
        required=True,
        help="WebDAV 根地址，可重复指定；例如 https://nas.example:5006",
    )
    parser.add_argument("--username", required=True, help="WebDAV 用户名")
    parser.add_argument(
        "--password-file",
        required=True,
        help="存放密码的 UTF-8 文件（POSIX 下必须 chmod 600）",
    )
    parser.add_argument(
        "--test-root",
        required=True,
        help="WebDAV 内的专用测试根目录（不能是 /），脚本在其下创建临时目录",
    )
    parser.add_argument(
        "--ca-file",
        default=None,
        help="可选的私有 CA / 自签证书 PEM 文件",
    )
    parser.add_argument(
        "--tls-server-name",
        default=None,
        help=(
            "证书 SAN 与访问地址不一致时用于 TLS 校验与 SNI 的主机名"
            "（例如用 IP 访问但证书 SAN 为 fnOS）；仅适用于 HTTPS"
        ),
    )
    parser.add_argument(
        "--insecure",
        action="store_true",
        help="显式跳过 TLS 证书校验（仅用于诊断，会有明确告警；默认校验失败即停止）",
    )
    parser.add_argument(
        "--allow-insecure-http",
        action="store_true",
        help="显式允许 http:// 明文发送凭据（默认拒绝，仅用于诊断，会有明确告警）",
    )
    parser.add_argument(
        "--large-mb",
        type=int,
        default=32,
        help="大文件探测大小（MiB）；0 表示跳过大文件测试",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=120.0,
        help="单个 HTTP 请求超时秒数",
    )
    return parser


def _configure_stdio() -> None:
    """把标准输出/错误流的编码错误处理降级为替换，避免非 UTF-8 管道崩溃。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    """命令行入口"""
    _configure_stdio()
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.large_mb < 0:
        print("错误: --large-mb 不能为负数", file=sys.stderr)
        return 2
    if args.timeout <= 0:
        print("错误: --timeout 必须大于 0", file=sys.stderr)
        return 2
    try:
        password = _load_password_file(args.password_file)
    except ProbeError as exc:
        print(f"错误: {_escape_control(exc)}", file=sys.stderr)
        return 2
    overall_ok = True
    for url in args.url:
        session = ProbeSession(
            url=url,
            username=args.username,
            password=password,
            test_root=args.test_root,
            timeout=args.timeout,
            ca_file=args.ca_file,
            insecure=args.insecure,
            large_mb=args.large_mb,
            allow_insecure_http=args.allow_insecure_http,
            tls_server_name=args.tls_server_name,
        )
        try:
            ok = session.run()
        except Exception as exc:  # noqa: BLE001 - 探测脚本顶层兜底
            print(f"[FAIL] 未预期错误: {_escape_control(exc)}", file=sys.stderr)
            ok = False
        overall_ok = overall_ok and ok
    return 0 if overall_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
