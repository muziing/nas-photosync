"""
WebDAV 目标后端

本模块提供原生 WebDAV 后端的配置模型、HTTP 协议客户端与 ``WebDAVBackend``
实现。``httpx`` 是可选依赖，只有构造后端或客户端时才会延迟加载；基础安装
不会因为导入本模块而引入 HTTP 客户端依赖。

协议层只使用标准 WebDAV 方法（PROPFIND/MKCOL/PUT/GET/HEAD/DELETE/MOVE），
不依赖 NAS 私有扩展。所有大文件上传与下载哈希均按块流式处理，避免把整个
文件读入内存。
"""

from __future__ import annotations

import errno
import hashlib
import importlib
import logging
import os
import posixpath
import re
import ssl
import stat
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from collections import deque
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from nas_photosync.core.fsutil import open_regular_file
from nas_photosync.target.contracts import (
    TARGET_UNKNOWN,
    TARGET_UNWRITABLE,
    TARGET_WRITABLE,
    TEMP_DIR_NAME,
    RemoteFile,
    TargetAuthError,
    TargetCapabilities,
    TargetError,
    TargetNotFoundError,
    TargetPermissionError,
    TargetUnavailableError,
    TargetUnsupportedError,
)

logger = logging.getLogger(__name__)

# 可选依赖缺失时的安装提示
WEBDAV_EXTRA_INSTALL_HINT = "pip install 'nas-photosync[webdav]'"

# 流式上传/下载与哈希使用的块大小
_CHUNK_SIZE = 1024 * 1024

# 客户端固定超时（秒）：连接与单次读写空闲超时，不限制持续有进展的长传输
_DEFAULT_CONNECT_TIMEOUT = 10.0
_DEFAULT_READ_TIMEOUT = 60.0
_DEFAULT_WRITE_TIMEOUT = 60.0
_DEFAULT_POOL_TIMEOUT = 10.0

# 改名结果不确定时探测最终/临时文件状态的短超时
_EXISTS_PROBE_TIMEOUT = 10.0

# WebDAV 不可信响应资源上限（阈值常量可在测试中替换，便于用小样本验证）
MAX_PROPFIND_XML_BYTES = 2 * 1024 * 1024
MAX_PROPFIND_ENTRIES = 10000
MAX_PROPFIND_DEPTH = 64
MAX_LISTED_ENTRIES = 100000
MAX_XML_DEPTH = 64
MAX_XML_ELEMENTS = 100000
MAX_TEXT_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_SIDECAR_RESPONSE_BYTES = 4096
MAX_DEFAULT_RESPONSE_BYTES = 64 * 1024
MAX_DOWNLOAD_BYTES = 32 * 1024 * 1024 * 1024

# XML 声明中的编码名；WebDAV 响应只接受 UTF-8（无 BOM/无 NUL）
_XML_DECLARATION_ENCODING = re.compile(
    r"^\s*<\?xml[^>]*\bencoding\s*=\s*['\"]([^'\"]+)['\"]",
    re.IGNORECASE,
)

# WebDAV XML 命名空间与常用请求体
_DAV_NS = "DAV:"
_XML_PROPFIND_BODY = (
    b'<?xml version="1.0" encoding="utf-8"?>\n'
    b'<d:propfind xmlns:d="DAV:">\n'
    b"  <d:prop>\n"
    b"    <d:resourcetype/>\n"
    b"    <d:getcontentlength/>\n"
    b"    <d:getlastmodified/>\n"
    b"  </d:prop>\n"
    b"</d:propfind>\n"
)
_XML_PRIVILEGE_BODY = (
    b'<?xml version="1.0" encoding="utf-8"?>\n'
    b'<d:propfind xmlns:d="DAV:">\n'
    b"  <d:prop>\n"
    b"    <d:current-user-privilege-set/>\n"
    b"  </d:prop>\n"
    b"</d:propfind>\n"
)


class WebDAVExtraMissingError(RuntimeError):
    """WebDAV 可选依赖 httpx 缺失"""


@dataclass(frozen=True)
class WebDAVConfig:
    """已校验的 WebDAV 连接配置"""

    url: str
    """WebDAV 根地址，已规范化且不带末尾斜杠"""

    username: str
    """认证用户名"""

    password: str = field(repr=False)
    """认证密码；不进入 repr 和日志"""

    verify_tls: bool = True
    """是否校验 TLS 证书与主机名"""

    ca_file: str = ""
    """可选 CA/自签证书 PEM 文件路径"""

    tls_server_name: str = ""
    """可选的 TLS 校验与 SNI 主机名覆盖"""

    allow_insecure_http: bool = False
    """是否显式允许明文 HTTP"""

    auth: str = "auto"
    """认证方式：auto / basic / digest"""

    case_sensitive: bool = True
    """目标路径是否大小写敏感"""

    use_env_proxy: bool = False
    """是否信任环境变量中的 HTTP 代理"""


@dataclass(frozen=True)
class _BoundedResponse:
    """已完成有界读取并关闭底层流的轻量 HTTP 响应"""

    status_code: int
    """HTTP 状态码"""

    headers: Any
    """响应头对象（httpx.Headers 或测试桩）"""

    content: bytes
    """已读取的响应体字节；超限时在读取前失败"""

    def close(self) -> None:
        """响应体已读取完成，关闭操作无事可做"""
        return None


@dataclass(frozen=True)
class _DAVEntry:
    """PROPFIND multistatus 中的单个资源条目"""

    href: str
    """服务端返回的原始 href"""

    is_collection: bool
    """是否为集合（目录）"""

    size: int
    """文件字节数；缺失或非法时为 0"""

    mtime: float | None
    """最后修改时间；缺失或无法解析时为 ``None``"""

    has_size: bool = False
    """响应中是否包含有效的 getcontentlength"""

    has_privilege_set: bool = False
    """响应中是否包含 current-user-privilege-set"""

    privileges: frozenset[str] = field(default_factory=frozenset)
    """权限集中的应用权限名（小写）"""


def load_httpx() -> Any:
    """
    延迟加载可选依赖 httpx

    Returns:
        已导入的 httpx 模块

    Raises:
        WebDAVExtraMissingError: 未安装 ``webdav`` extra
    """
    try:
        return importlib.import_module("httpx")
    except ImportError as exc:
        raise WebDAVExtraMissingError(
            "WebDAV backend requires the optional dependency httpx; install it with: "
            f"{WEBDAV_EXTRA_INSTALL_HINT}"
        ) from exc


def httpx_available() -> bool:
    """
    检查 WebDAV 可选依赖是否可用

    Returns:
        ``True`` 表示可以导入 httpx；否则为 ``False``
    """
    try:
        load_httpx()
    except WebDAVExtraMissingError:
        return False
    return True


def load_password_file(path_text: str) -> str:
    """
    读取并校验 WebDAV 密码文件

    通过 ``open_regular_file``（``O_NOFOLLOW`` + 打开后 ``fstat``）安全打开
    普通文件，避免 ``stat`` 后再按路径打开的 TOCTOU 与符号链接替换；读取前
    在已打开的描述符上校验属主（POSIX）与权限位，之后才读取内容。Windows
    跳过 POSIX 权限位/属主检查。

    Args:
        path_text: 配置文件中的密码文件路径

    Returns:
        去掉末尾一个换行后的密码文本

    Raises:
        ValueError: 路径为空、文件不存在/不是普通文件/是符号链接、权限过宽、
            属主不匹配、内容为空或多行
    """
    raw_path = str(path_text or "").strip()
    if not raw_path:
        raise ValueError("destination.webdav.password_file is required")
    path = Path(raw_path).expanduser()
    try:
        fd = open_regular_file(
            path,
            os.O_RDONLY,
            enforce_mode=None,
            purpose="password file",
        )
    except FileNotFoundError as exc:
        raise ValueError(
            f"password file does not exist or is not a regular file: {path}"
        ) from exc
    except OSError as exc:
        message = str(exc)
        lowered = message.lower()
        if (
            exc.errno == errno.ELOOP
            or "symlink" in lowered
            or "symbolic link" in lowered
        ):
            raise ValueError(f"password file must not be a symlink: {path}") from exc
        if "not a regular file" in lowered or "no such file" in lowered:
            raise ValueError(
                f"password file does not exist or is not a regular file: {path}"
            ) from exc
        # Windows 对目录使用 O_RDONLY 会返回 Permission denied；目录显然不是
        # 密码文件，统一按“不是普通文件”报告，避免误导为权限配置问题。
        try:
            is_directory = path.is_dir()
        except OSError:
            is_directory = False
        if is_directory:
            raise ValueError(
                f"password file does not exist or is not a regular file: {path}"
            ) from exc
        raise ValueError(f"cannot read password file {path}: {message}") from exc
    try:
        try:
            info = os.fstat(fd)
        except OSError as exc:
            raise ValueError(f"cannot read password file {path}: {exc}") from exc
        if sys.platform != "win32":
            expected_uid = os.geteuid()
            if info.st_uid != expected_uid:
                raise ValueError(
                    f"password file is owned by uid {info.st_uid}, expected "
                    f"{expected_uid}: {path}"
                )
            mode = stat.S_IMODE(info.st_mode)
            if mode & 0o077:
                raise ValueError(
                    f"password file permissions are too open ({oct(mode)}); "
                    f"run chmod 600 {path}"
                )
        try:
            # 使用 newline="" 保留原始 CRLF，避免 universal newline 提前转换
            with os.fdopen(fd, "r", encoding="utf-8", newline="") as handle:
                fd = -1
                text = handle.read()
        except (OSError, UnicodeError) as exc:
            raise ValueError(f"cannot read password file {path}: {exc}") from exc
    finally:
        if fd >= 0:
            os.close(fd)
    if text.endswith("\r\n"):
        text = text[:-2]
    elif text.endswith("\n"):
        text = text[:-1]
    if not text:
        raise ValueError(f"password file is empty: {path}")
    if "\n" in text or "\r" in text:
        raise ValueError("password file must contain a single line")
    return text


def normalize_webdav_url(raw_url: str, *, allow_insecure_http: bool) -> str:
    """
    校验并规范化 WebDAV 根 URL

    错误信息只使用固定脱敏文案，不回显原始 URL，也不拼接底层解析异常文本，
    避免 URL 中误填的 userinfo（用户名/密码）或误当成端口的片段被写入异常、
    日志或 `doctor` 输出。

    Args:
        raw_url: 配置中的 WebDAV URL
        allow_insecure_http: 是否允许明文 HTTP

    Returns:
        去掉末尾斜杠的规范化 URL

    Raises:
        ValueError: URL 为空、协议不支持、包含凭据/查询参数或缺少主机名
    """
    text = str(raw_url or "").strip()
    if not text:
        raise ValueError("destination.webdav.url is required")
    try:
        parts = urlsplit(text)
        _ = parts.port
        hostname = parts.hostname
    except ValueError:
        raise ValueError("invalid destination.webdav.url") from None
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValueError("destination.webdav.url must use http:// or https://")
    if not hostname:
        raise ValueError("destination.webdav.url has no host")
    if parts.username is not None or parts.password is not None:
        raise ValueError(
            "destination.webdav.url must not include credentials; "
            "use username and password_file instead"
        )
    if parts.query or parts.fragment:
        raise ValueError(
            "destination.webdav.url must not include query parameters or fragments"
        )
    if scheme == "http" and not allow_insecure_http:
        raise ValueError(
            "destination.webdav.url uses plaintext http://; set "
            "destination.webdav.allow_insecure_http: true to allow it explicitly"
        )
    segments = [segment for segment in (parts.path or "").split("/") if segment]
    for segment in segments:
        if unquote(segment) in {".", ".."}:
            raise ValueError("destination.webdav.url must not contain . or .. segments")
    path = "/" + "/".join(segments) if segments else ""
    return f"{scheme}://{parts.netloc}{path}"


def validate_ca_file(path_text: str) -> str:
    """
    校验可选 CA/自签证书文件的可读性

    Args:
        path_text: 配置中的 CA 文件路径；空字符串允许

    Returns:
        展开后的文件路径；未配置时返回空字符串

    Raises:
        ValueError: 文件不存在、不是普通文件、不可读或为空
    """
    raw_path = str(path_text or "").strip()
    if not raw_path:
        return ""
    path = Path(raw_path).expanduser()
    if not path.is_file():
        raise ValueError(f"ca_file does not exist or is not a regular file: {path}")
    try:
        with path.open("rb") as handle:
            content = handle.read(1)
    except OSError as exc:
        raise ValueError(f"cannot read ca_file {path}: {exc}") from exc
    if not content:
        raise ValueError(f"ca_file is empty: {path}")
    return str(path)


def normalize_remote_path(raw_path: str) -> str:
    """
    规范化 WebDAV 逻辑绝对路径并拒绝路径穿越

    Args:
        raw_path: 逻辑远程路径，例如 ``/Photos/2026-12/a.JPG``

    Returns:
        以 ``/`` 开头且不含空段、``.``、``..`` 的路径

    Raises:
        ValueError: 路径为空、包含 NUL 或包含 ``.`` / ``..`` 段
    """
    text = str(raw_path or "").strip()
    if not text:
        raise ValueError("WebDAV path must not be empty")
    if "\x00" in text:
        raise ValueError("WebDAV path must not contain NUL bytes")
    if not text.startswith("/"):
        text = "/" + text
    segments = [segment for segment in text.split("/") if segment]
    for segment in segments:
        if segment in {".", ".."}:
            raise ValueError(
                f"WebDAV path must not contain . or .. segments: {raw_path!r}"
            )
    return "/" + "/".join(segments)


def _encode_remote_path(normalized: str) -> str:
    """
    把规范化逻辑路径逐段进行 UTF-8 URL 编码

    Args:
        normalized: 已规范化的绝对逻辑路径

    Returns:
        保留前导斜杠的 URL 编码路径
    """
    if normalized == "/":
        return "/"
    segments = [segment for segment in normalized.split("/") if segment]
    return "/" + "/".join(quote(segment, safe="") for segment in segments)


def _parse_http_date(value: str | None) -> float | None:
    """
    解析 WebDAV 的 HTTP-date 时间戳

    Args:
        value: ``getlastmodified`` 文本

    Returns:
        Unix 时间戳；缺失或无法解析时返回 ``None``
    """
    if not value or not value.strip():
        return None
    try:
        parsed = parsedate_to_datetime(value.strip())
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _content_length(response: Any) -> int | None:
    """
    解析响应的 ``Content-Length`` 头

    Args:
        response: HTTP 响应对象

    Returns:
        非负整数长度；缺失或非法时返回 ``None``
    """
    raw = response.headers.get("content-length")
    if raw is None:
        return None
    trimmed = str(raw).strip()
    if not trimmed or not trimmed.isdigit():
        return None
    return int(trimmed)


def _iter_response_raw(
    response: Any,
    chunk_size: int | None = None,
) -> Iterator[bytes]:
    """
    优先按未解压原始字节迭代响应体

    真实 httpx 响应提供 ``iter_raw``，可避免自动解压放大；测试桩可能只实现
    ``iter_bytes``，此时回退到 ``iter_bytes``。

    Args:
        response: 流式 HTTP 响应对象
        chunk_size: 可选读取块大小；``None`` 使用响应默认块大小

    Yields:
        响应体字节块
    """
    raw = getattr(response, "iter_raw", None)
    if callable(raw):
        if chunk_size is None:
            yield from raw()
        else:
            yield from raw(chunk_size)
        return
    if chunk_size is None:
        yield from response.iter_bytes()
    else:
        yield from response.iter_bytes(chunk_size)


def _response_encoding(response: Any) -> str:
    """
    返回响应 Content-Encoding（小写）

    Args:
        response: HTTP 响应对象

    Returns:
        小写编码名；缺失或空白时返回空字符串
    """
    return str(response.headers.get("content-encoding", "") or "").strip().lower()


def _local_name(tag: str) -> str:
    """
    提取 XML 标签的本地名称

    Args:
        tag: ElementTree 标签，例如 ``{DAV:}response``

    Returns:
        去掉命名空间后的本地名称
    """
    return tag.rsplit("}", 1)[-1]


def _propstat_success(status_text: str) -> bool:
    """
    判断 propstat 的 HTTP 状态是否为成功

    Args:
        status_text: ``HTTP/1.1 200 OK`` 形式的文本；空字符串视为成功

    Returns:
        ``True`` 表示该 propstat 应被采用
    """
    if not status_text.strip():
        return True
    return "200" in status_text.split()


def _validate_xml_limits(root: ET.Element) -> None:
    """
    校验 XML 树的最大深度与元素数量

    使用显式栈迭代遍历，避免递归处理恶意深层 XML；超过任一上限时安全失败。

    Args:
        root: 已解析的 XML 根元素

    Raises:
        TargetUnavailableError: 嵌套深度或元素数量超过上限
    """
    count = 0
    stack: list[tuple[ET.Element, int]] = [(root, 1)]
    while stack:
        node, depth = stack.pop()
        count += 1
        if depth > MAX_XML_DEPTH:
            logger.error(
                "WebDAV XML response exceeds maximum nesting depth %s",
                MAX_XML_DEPTH,
            )
            raise TargetUnavailableError(
                f"WebDAV XML response exceeds maximum nesting depth {MAX_XML_DEPTH}"
            )
        if count > MAX_XML_ELEMENTS:
            logger.error(
                "WebDAV XML response exceeds maximum element count %s",
                MAX_XML_ELEMENTS,
            )
            raise TargetUnavailableError(
                f"WebDAV XML response exceeds maximum element count {MAX_XML_ELEMENTS}"
            )
        stack.extend((child, depth + 1) for child in node)


def _decode_dav_xml(payload: bytes) -> str:
    """
    校验并解码 WebDAV XML 响应为 UTF-8 文本

    只接受无 BOM、无 NUL 的 UTF-8 文档，并校验 XML 声明的 ``encoding``
    只能是 UTF-8；拒绝 UTF-16/UTF-32 BOM、UTF-16/UTF-32 无 BOM 字节模式与
    其他编码声明，避免在检测 DTD/实体前被换编码绕过。

    Args:
        payload: 原始 XML 字节

    Returns:
        UTF-8 解码后的文本

    Raises:
        TargetUnavailableError: 含 BOM/NUL、不是合法 UTF-8 或声明了非 UTF-8 编码
    """
    if payload.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):
        logger.error("WebDAV XML response uses a BOM or non-UTF-8 encoding")
        raise TargetUnavailableError("WebDAV XML response must be UTF-8 without BOM")
    if b"\x00" in payload:
        logger.error("WebDAV XML response contains NUL bytes (non-UTF-8 encoding)")
        raise TargetUnavailableError(
            "WebDAV XML response must be UTF-8 without NUL bytes"
        )
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        logger.error("WebDAV XML response is not valid UTF-8: %s", exc)
        raise TargetUnavailableError("WebDAV XML response must be valid UTF-8") from exc
    match = _XML_DECLARATION_ENCODING.match(text)
    if match is not None:
        declared = match.group(1).strip().lower()
        if declared not in {"utf-8", "utf8"}:
            logger.error(
                "WebDAV XML response declares unsupported encoding %r",
                declared,
            )
            raise TargetUnavailableError(
                f"WebDAV XML response uses unsupported encoding {declared!r}; "
                "only UTF-8 is accepted"
            )
    return text


def _parse_dav_xml(payload: bytes) -> list[_DAVEntry]:
    """
    解析 PROPFIND multistatus XML 响应

    响应在进入 XML 解析前先做字节上限、UTF-8 编码与 DTD/ENTITY 拒绝：标准库
    ``ElementTree`` 不解析外部实体，但先拒绝非 UTF-8/BOM 文档避免换编码绕过
    检测，并显式拒绝 DTD/实体声明，配合大小、深度、元素数与条目数上限即可
    防御实体/深度/条目放大，避免引入额外依赖。

    Args:
        payload: 原始 XML 字节

    Returns:
        资源条目列表

    Raises:
        TargetUnavailableError: XML 过大、非 UTF-8/含 BOM、含 DTD/实体声明、
            畸形、过深或条目过多
    """
    if len(payload) > MAX_PROPFIND_XML_BYTES:
        logger.error(
            "WebDAV XML response exceeds size limit (%s > %s bytes)",
            len(payload),
            MAX_PROPFIND_XML_BYTES,
        )
        raise TargetUnavailableError(
            f"WebDAV XML response exceeds size limit of {MAX_PROPFIND_XML_BYTES} bytes"
        )
    text = _decode_dav_xml(payload)
    lowered = text.lower()
    if "<!doctype" in lowered or "<!entity" in lowered:
        logger.error("WebDAV XML response contains DTD or entity declarations")
        raise TargetUnavailableError(
            "WebDAV XML response contains forbidden DTD or entity declarations"
        )
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        raise TargetUnavailableError(
            f"WebDAV returned malformed XML response: {exc}"
        ) from exc
    _validate_xml_limits(root)
    if _local_name(root.tag) != "multistatus":
        raise TargetUnavailableError(
            "WebDAV returned unexpected XML root element "
            f"{_local_name(root.tag)!r}; expected multistatus"
        )

    entries: list[_DAVEntry] = []
    for response_node in root:
        if _local_name(response_node.tag) != "response":
            continue
        if len(entries) >= MAX_PROPFIND_ENTRIES:
            logger.error(
                "WebDAV multistatus exceeds maximum entry count %s",
                MAX_PROPFIND_ENTRIES,
            )
            raise TargetUnavailableError(
                "WebDAV multistatus response contains too many entries "
                f"(limit {MAX_PROPFIND_ENTRIES})"
            )
        href_node = None
        for child in response_node:
            if _local_name(child.tag) == "href":
                href_node = child
                break
        if href_node is None or not (href_node.text or "").strip():
            logger.debug("Ignoring WebDAV multistatus response without href")
            continue

        is_collection = False
        size = 0
        has_size = False
        mtime: float | None = None
        has_privilege_set = False
        privileges: set[str] = set()
        for propstat in response_node:
            if _local_name(propstat.tag) != "propstat":
                continue
            status_text = ""
            prop_node = None
            for child in propstat:
                local = _local_name(child.tag)
                if local == "status":
                    status_text = child.text or ""
                elif local == "prop":
                    prop_node = child
            if prop_node is None or not _propstat_success(status_text):
                continue
            for prop in prop_node:
                local = _local_name(prop.tag)
                if local == "resourcetype":
                    for nested in prop:
                        if _local_name(nested.tag) == "collection":
                            is_collection = True
                elif local == "getcontentlength":
                    text = (prop.text or "").strip()
                    try:
                        parsed_size = int(text)
                    except ValueError:
                        parsed_size = -1
                    if parsed_size >= 0:
                        size = parsed_size
                        has_size = True
                elif local == "getlastmodified":
                    parsed_mtime = _parse_http_date(prop.text)
                    if parsed_mtime is not None:
                        mtime = parsed_mtime
                elif local == "current-user-privilege-set":
                    has_privilege_set = True
                    for privilege in prop.iter():
                        if _local_name(privilege.tag) != "privilege":
                            continue
                        for action in privilege:
                            privileges.add(_local_name(action.tag).lower())
        entries.append(
            _DAVEntry(
                href=(href_node.text or "").strip(),
                is_collection=is_collection,
                size=size,
                mtime=mtime,
                has_size=has_size,
                has_privilege_set=has_privilege_set,
                privileges=frozenset(privileges),
            )
        )
    return entries


def _is_tls_error(exc: BaseException) -> bool:
    """
    判断异常链是否由 TLS 证书/握手错误导致

    Args:
        exc: 捕获到的异常

    Returns:
        ``True`` 表示应按认证/TLS 错误映射
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLError):
            return True
        message = str(current).lower()
        if "certificate verify failed" in message or "ssl" in message:
            return True
        current = current.__cause__ or current.__context__
    return False


def _map_http_status(status: int, method: str, remote_path: str) -> TargetError:
    """
    把 WebDAV HTTP 状态码映射为项目统一的目标端异常

    Args:
        status: HTTP 状态码
        method: HTTP 方法
        remote_path: 逻辑远程路径（不含凭据）

    Returns:
        对应的 :class:`TargetError` 实例
    """
    context = f"{method} {remote_path}"
    if status == 401:
        return TargetAuthError(f"WebDAV authentication failed (HTTP 401) for {context}")
    if status == 403:
        return TargetPermissionError(
            f"WebDAV permission denied (HTTP 403) for {context}"
        )
    if status == 404:
        return TargetNotFoundError(
            f"WebDAV resource not found (HTTP 404) for {context}"
        )
    if status in {405, 501}:
        return TargetUnsupportedError(
            f"WebDAV operation not supported (HTTP {status}) for {context}"
        )
    if 300 <= status < 400:
        return TargetUnavailableError(
            f"WebDAV redirect not followed (HTTP {status}) for {context}; "
            "check destination.webdav.url"
        )
    if status == 400 or status == 409:
        return TargetUnavailableError(
            f"WebDAV request rejected (HTTP {status}) for {context}"
        )
    if status == 413:
        return TargetUnavailableError(
            f"WebDAV request entity too large (HTTP 413) for {context}"
        )
    if status == 507:
        return TargetUnavailableError(
            f"WebDAV insufficient storage (HTTP 507) for {context}"
        )
    if 500 <= status < 600:
        return TargetUnavailableError(
            f"WebDAV server error (HTTP {status}) for {context}"
        )
    return TargetUnavailableError(
        f"WebDAV request failed (HTTP {status}) for {context}"
    )


class WebDAVClient:
    """封装 httpx 的 WebDAV 协议客户端"""

    def __init__(self, config: WebDAVConfig) -> None:
        """
        构造复用一个连接的同步 HTTP 客户端

        Args:
            config: 已校验的 WebDAV 配置

        Raises:
            WebDAVExtraMissingError: 未安装 httpx
            ValueError: CA 文件无法加载
        """
        httpx = load_httpx()
        self._httpx: Any = httpx
        self.config = config
        self._base_url = config.url
        self._base_path = unquote(urlsplit(config.url).path).rstrip("/")
        ssl_context = self._build_ssl_context()
        self._default_timeout = httpx.Timeout(
            connect=_DEFAULT_CONNECT_TIMEOUT,
            read=_DEFAULT_READ_TIMEOUT,
            write=_DEFAULT_WRITE_TIMEOUT,
            pool=_DEFAULT_POOL_TIMEOUT,
        )
        self._client: Any = httpx.Client(
            verify=ssl_context,
            follow_redirects=False,
            trust_env=config.use_env_proxy,
            timeout=self._default_timeout,
            headers={
                "User-Agent": "nas-photosync-webdav/1.0",
                "Accept-Encoding": "identity",
            },
        )
        self._auth: Any = None
        self._auth_kind: str | None = None
        if config.auth == "basic":
            self._auth = httpx.BasicAuth(config.username, config.password)
            self._auth_kind = "basic"
        elif config.auth == "digest":
            self._auth = httpx.DigestAuth(config.username, config.password)
            self._auth_kind = "digest"

    def _build_ssl_context(self) -> ssl.SSLContext:
        """
        根据配置构造 TLS 上下文

        Returns:
            SSLContext

        Raises:
            ValueError: CA 文件解析失败
        """
        if not self.config.verify_tls:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            return context
        context = ssl.create_default_context()
        if self.config.ca_file:
            try:
                context.load_verify_locations(cafile=self.config.ca_file)
            except (OSError, ssl.SSLError) as exc:
                raise ValueError(
                    f"failed to load WebDAV ca_file {self.config.ca_file}: {exc}"
                ) from exc
        return context

    def close(self) -> None:
        """关闭底层 HTTP 连接池"""
        self._client.close()

    def _extensions(self) -> dict[str, Any]:
        """返回每个请求附带的 httpx 扩展（例如 SNI 主机名覆盖）"""
        if self.config.tls_server_name:
            return {"sni_hostname": self.config.tls_server_name}
        return {}

    def url_for(self, remote_path: str) -> str:
        """
        把逻辑远程路径映射为包含 URL 前缀的绝对 URL

        Args:
            remote_path: 逻辑远程路径

        Returns:
            绝对 URL 字符串
        """
        normalized = normalize_remote_path(remote_path)
        if normalized == "/":
            return self._base_url + "/"
        return self._base_url + _encode_remote_path(normalized)

    def _timeout_for(self, timeout: float | None) -> Any:
        """
        返回请求使用的 httpx 超时对象

        Args:
            timeout: 单次请求超时秒数；``None`` 使用固定默认超时

        Returns:
            httpx.Timeout 实例
        """
        if timeout is None:
            return self._default_timeout
        value = max(0.001, float(timeout))
        connect = min(_DEFAULT_CONNECT_TIMEOUT, value)
        pool = min(_DEFAULT_POOL_TIMEOUT, value)
        return self._httpx.Timeout(
            connect=connect,
            read=value,
            write=value,
            pool=pool,
        )

    def _negotiate_auth(self, response: Any) -> None:
        """
        根据 401 的 WWW-Authenticate 挑战选择认证方式并缓存

        Args:
            response: 返回 401 的 httpx 响应

        Raises:
            TargetAuthError: 服务端未提供受支持的认证方式
        """
        challenges = response.headers.get_list("www-authenticate")
        text = " ".join(challenges).lower()
        if "digest" in text:
            self._auth = self._httpx.DigestAuth(
                self.config.username, self.config.password
            )
            self._auth_kind = "digest"
        elif "basic" in text:
            self._auth = self._httpx.BasicAuth(
                self.config.username, self.config.password
            )
            self._auth_kind = "basic"
        else:
            raise TargetAuthError(
                "WebDAV server requires authentication but offered no supported scheme"
            )
        logger.debug("WebDAV authentication scheme selected: %s", self._auth_kind)

    def request(
        self,
        method: str,
        remote_path: str,
        *,
        headers: dict[str, str] | None = None,
        content: bytes | None = None,
        content_factory: Callable[[], Any] | None = None,
        timeout: float | None = None,
        max_response_bytes: int | None = None,
    ) -> Any:
        """
        发送一个 WebDAV 请求并在 auto 模式下按挑战协商认证

        Args:
            method: HTTP 方法
            remote_path: 逻辑远程路径
            headers: 附加请求头
            content: 可重放的固定请求体
            content_factory: 流式请求体工厂；认证重试时会重新调用
            timeout: 超时秒数；``None`` 使用默认超时
            max_response_bytes: 响应体字节上限；未提供时使用较小的默认
                上限（仍走流式有界读取）

        Returns:
            轻量 :class:`_BoundedResponse`

        Raises:
            TargetAuthError: TLS 校验失败或认证挑战不受支持
            TargetUnavailableError: 网络失败、超时或响应超过大小上限
        """
        normalized = normalize_remote_path(remote_path)
        url = self.url_for(normalized)
        request_headers = dict(headers or {})
        request_timeout = self._timeout_for(timeout)
        extensions = self._extensions()
        limit = (
            MAX_DEFAULT_RESPONSE_BYTES
            if max_response_bytes is None
            else max(0, int(max_response_bytes))
        )
        return self._request_bounded(
            method,
            normalized,
            url,
            headers=request_headers,
            content=content,
            content_factory=content_factory,
            request_timeout=request_timeout,
            extensions=extensions,
            max_response_bytes=limit,
        )

    def _request_bounded(
        self,
        method: str,
        normalized: str,
        url: str,
        *,
        headers: dict[str, str],
        content: bytes | None,
        content_factory: Callable[[], Any] | None,
        request_timeout: Any,
        extensions: dict[str, Any],
        max_response_bytes: int,
    ) -> _BoundedResponse:
        """
        使用流式响应发送请求并限制响应体字节数

        Args:
            method: HTTP 方法
            normalized: 规范化后的逻辑远程路径
            url: 完整请求 URL
            headers: 请求头
            content: 固定请求体
            content_factory: 流式请求体工厂
            request_timeout: httpx 超时对象
            extensions: httpx 请求扩展
            max_response_bytes: 允许读取的最大响应体字节数

        Returns:
            轻量有界响应对象

        Raises:
            TargetAuthError: TLS 校验失败或认证挑战不受支持
            TargetUnavailableError: 网络失败、超时或响应超过大小上限
        """
        httpx = self._httpx
        for attempt in range(2):
            try:
                payload = content_factory() if content_factory is not None else content
                with self._client.stream(
                    method,
                    url,
                    headers=headers,
                    content=payload,
                    auth=self._auth,
                    timeout=request_timeout,
                    extensions=extensions,
                ) as response:
                    if (
                        response.status_code == 401
                        and self.config.auth == "auto"
                        and self._auth is None
                        and attempt == 0
                    ):
                        self._negotiate_auth(response)
                        continue
                    if method == "HEAD":
                        # HEAD 的 Content-Length 表示目标文件大小而非响应体大小，
                        # 且没有需要读取的 body；忽略大小限制并直接返回状态/头
                        return _BoundedResponse(
                            status_code=response.status_code,
                            headers=response.headers,
                            content=b"",
                        )
                    if 200 <= response.status_code < 300:
                        encoding = _response_encoding(response)
                        if encoding and encoding != "identity":
                            logger.error(
                                "WebDAV %s response for %s uses unsupported "
                                "content encoding %r",
                                method,
                                normalized,
                                encoding,
                            )
                            raise TargetUnavailableError(
                                f"WebDAV {method} response for {normalized} uses "
                                f"unsupported content encoding {encoding!r}"
                            )
                        declared = _content_length(response)
                        if declared is not None and declared > max_response_bytes:
                            logger.error(
                                "WebDAV %s response for %s exceeds size limit "
                                "(%s > %s bytes)",
                                method,
                                normalized,
                                declared,
                                max_response_bytes,
                            )
                            raise TargetUnavailableError(
                                f"WebDAV {method} response for {normalized} "
                                f"exceeds size limit of {max_response_bytes} bytes"
                            )
                        chunks: list[bytes] = []
                        total = 0
                        for chunk in _iter_response_raw(response):
                            total += len(chunk)
                            if total > max_response_bytes:
                                logger.error(
                                    "WebDAV %s response for %s exceeds size limit "
                                    "(%s bytes)",
                                    method,
                                    normalized,
                                    max_response_bytes,
                                )
                                raise TargetUnavailableError(
                                    f"WebDAV {method} response for {normalized} "
                                    "exceeds size limit of "
                                    f"{max_response_bytes} bytes"
                                )
                            chunks.append(chunk)
                        return _BoundedResponse(
                            status_code=response.status_code,
                            headers=response.headers,
                            content=b"".join(chunks),
                        )
                    # 错误/非成功状态不读取可能超大的响应体，调用方只按状态映射
                    return _BoundedResponse(
                        status_code=response.status_code,
                        headers=response.headers,
                        content=b"",
                    )
            except TargetError:
                raise
            except self._httpx.TimeoutException as exc:
                raise TargetUnavailableError(
                    f"WebDAV {method} timed out for {normalized}: {exc}"
                ) from exc
            except TimeoutError as exc:
                raise TargetUnavailableError(
                    f"WebDAV {method} timed out for {normalized}: {exc}"
                ) from exc
            except httpx.HTTPError as exc:
                if _is_tls_error(exc):
                    raise TargetAuthError(
                        f"WebDAV TLS verification failed for {normalized}: {exc}"
                    ) from exc
                raise TargetUnavailableError(
                    f"WebDAV {method} failed for {normalized}: {exc}"
                ) from exc
        raise TargetAuthError(  # pragma: no cover - 循环必然会在第一次重试后返回
            f"WebDAV authentication negotiation failed for {normalized}"
        )

    def iter_content(
        self,
        remote_path: str,
        *,
        timeout: float | None = None,
        chunk_size: int = _CHUNK_SIZE,
        max_bytes: int | None = None,
    ) -> Iterator[bytes]:
        """
        流式 GET 下载远端文件内容

        Args:
            remote_path: 逻辑远程路径
            timeout: 超时秒数；``None`` 使用默认超时
            chunk_size: 每次产出的字节块大小
            max_bytes: 可选的本次响应字节上限；与全局硬上限取较小值

        Yields:
            文件内容块

        Raises:
            TargetError: 状态码、网络、认证、超时或响应超过大小上限
        """
        normalized = normalize_remote_path(remote_path)
        url = self.url_for(normalized)
        request_timeout = self._timeout_for(timeout)
        extensions = self._extensions()
        httpx = self._httpx
        limit = (
            MAX_DOWNLOAD_BYTES
            if max_bytes is None
            else min(max(0, int(max_bytes)), MAX_DOWNLOAD_BYTES)
        )
        for attempt in range(2):
            try:
                with self._client.stream(
                    "GET",
                    url,
                    auth=self._auth,
                    timeout=request_timeout,
                    extensions=extensions,
                ) as response:
                    if (
                        response.status_code == 401
                        and self.config.auth == "auto"
                        and self._auth is None
                        and attempt == 0
                    ):
                        self._negotiate_auth(response)
                        continue
                    if response.status_code != 200:
                        raise _map_http_status(response.status_code, "GET", normalized)
                    encoding = _response_encoding(response)
                    if encoding and encoding != "identity":
                        logger.error(
                            "WebDAV GET %s uses unsupported content encoding %r",
                            normalized,
                            encoding,
                        )
                        raise TargetUnavailableError(
                            f"WebDAV GET {normalized} uses unsupported content "
                            f"encoding {encoding!r}"
                        )
                    declared = _content_length(response)
                    if declared is not None and declared > limit:
                        logger.error(
                            "WebDAV GET %s exceeds size limit (%s > %s bytes)",
                            normalized,
                            declared,
                            limit,
                        )
                        raise TargetUnavailableError(
                            f"WebDAV GET {normalized} exceeds size limit of "
                            f"{limit} bytes"
                        )
                    total = 0
                    for chunk in _iter_response_raw(response, chunk_size):
                        total += len(chunk)
                        if total > limit:
                            logger.error(
                                "WebDAV GET %s exceeds size limit (%s bytes)",
                                normalized,
                                limit,
                            )
                            raise TargetUnavailableError(
                                f"WebDAV GET {normalized} exceeds size limit of "
                                f"{limit} bytes"
                            )
                        yield chunk
                    return
            except TargetError:
                raise
            except self._httpx.TimeoutException as exc:
                raise TargetUnavailableError(
                    f"WebDAV GET timed out for {normalized}: {exc}"
                ) from exc
            except TimeoutError as exc:
                raise TargetUnavailableError(
                    f"WebDAV GET timed out for {normalized}: {exc}"
                ) from exc
            except httpx.HTTPError as exc:
                if _is_tls_error(exc):
                    raise TargetAuthError(
                        f"WebDAV TLS verification failed for {normalized}: {exc}"
                    ) from exc
                raise TargetUnavailableError(
                    f"WebDAV GET failed for {normalized}: {exc}"
                ) from exc
        raise TargetAuthError(  # pragma: no cover - 循环必然会在第一次重试后返回
            f"WebDAV authentication negotiation failed for {normalized}"
        )


class WebDAVBackend:
    """原生 WebDAV 目标后端"""

    def __init__(self, config: WebDAVConfig) -> None:
        """
        保存配置并创建协议客户端

        Args:
            config: 已校验的 WebDAV 连接配置

        Raises:
            WebDAVExtraMissingError: 未安装 httpx
            ValueError: CA 文件无法加载
        """
        self.config = config
        self._client = WebDAVClient(config)
        self._confirmed_dirs: set[str] = set()
        self.temp_dir = TEMP_DIR_NAME
        self.remote_sync_available: bool | None = False
        self._ssh_base_cmd_override: list[str] | None = None
        self.last_connection_error: str | None = None

    def close(self) -> None:
        """释放 HTTP 连接池资源"""
        self._client.close()

    @property
    def capabilities(self) -> TargetCapabilities:
        """WebDAV 后端能力声明"""
        return TargetCapabilities(
            atomic_no_overwrite=True,
            atomic_replace=True,
            remote_hash=False,
            remote_fsync=False,
            recursive_list=True,
            mtime=True,
            remote_shell=False,
            case_sensitive=self.config.case_sensitive,
        )

    def check_known_host(self) -> bool:
        """WebDAV 没有独立主机密钥，返回可信由 TLS 校验承担"""
        return True

    def run_script(self, script: str, timeout: int) -> str | None:
        """WebDAV 不支持远端脚本，返回 ``None``"""
        del script, timeout
        logger.debug("WebDAV backend does not support remote scripts")
        return None

    def run_sync(self, quoted_paths: Sequence[str]) -> None:
        """WebDAV 无 fsync 原语，忽略同步请求"""
        del quoted_paths
        logger.debug("WebDAV backend ignores remote fsync requests")

    def sync_paths(self, paths: Sequence[str]) -> None:
        """WebDAV 无 fsync 原语，尽力同步为空操作"""
        del paths
        logger.debug("WebDAV backend has no fsync; using no-op sync")

    def run_shell(self, command: str, timeout: int = 60) -> str:
        """WebDAV 不支持远端 shell，明确拒绝"""
        del command, timeout
        raise TargetUnsupportedError("WebDAV backend does not support remote shells")

    def run_exiftool(self, photo_root: str, timeout: int) -> str:
        """WebDAV 不支持远端 exiftool，明确拒绝"""
        del photo_root, timeout
        raise TargetUnsupportedError("WebDAV backend does not support remote exiftool")

    def _propfind(
        self,
        remote_path: str,
        depth: str,
        body: bytes = _XML_PROPFIND_BODY,
        *,
        timeout: float | None = None,
    ) -> Any:
        """
        发送 PROPFIND 请求

        Args:
            remote_path: 逻辑远程路径
            depth: ``0`` 或 ``1``
            body: XML 请求体
            timeout: 请求超时秒数；``None`` 使用客户端默认超时

        Returns:
            httpx 响应对象
        """
        return self._client.request(
            "PROPFIND",
            remote_path,
            headers={
                "Depth": str(depth),
                "Content-Type": "application/xml; charset=utf-8",
            },
            content=body,
            timeout=timeout,
            max_response_bytes=MAX_PROPFIND_XML_BYTES,
        )

    def _remote_path_from_href(self, href: str, request_path: str) -> str:
        """
        把 multistatus 中的 href 转换为逻辑远程路径

        Args:
            href: 服务端返回的 href
            request_path: 当前 PROPFIND 请求的逻辑路径

        Returns:
            相对于配置 URL 根的规范化逻辑路径

        Raises:
            TargetUnavailableError: href 落在配置的 URL 根之外
        """
        parsed = urlsplit(href.strip())
        decoded_path = unquote(parsed.path)
        if decoded_path in {".", "./"}:
            return normalize_remote_path(request_path)
        if decoded_path.startswith("./"):
            decoded_path = decoded_path[2:]
        prefix = self._client._base_path
        if not decoded_path.startswith("/"):
            request_full = f"{prefix}{request_path}" if prefix else request_path
            base = request_full if request_full.endswith("/") else request_full + "/"
            decoded_path = base + decoded_path
        try:
            normalized = normalize_remote_path(decoded_path)
        except ValueError as exc:
            raise TargetUnavailableError(
                f"WebDAV response href is invalid: {href!r}: {exc}"
            ) from exc
        if prefix:
            if normalized == prefix:
                return "/"
            if not normalized.startswith(prefix + "/"):
                raise TargetUnavailableError(
                    "WebDAV response href escapes the configured URL root"
                )
            normalized = normalized[len(prefix) :] or "/"
        return normalized

    def _delete_best_effort(self, remote_path: str) -> None:
        """尽力删除临时文件，失败只记录 debug 日志"""
        try:
            self.delete_file(remote_path)
        except Exception as exc:  # noqa: BLE001 - 清理失败不能掩盖主结果
            logger.debug("Failed to remove WebDAV temp file %s: %s", remote_path, exc)

    def ensure_dir(self, remote_dir: str) -> None:
        """
        递归确保远端目录存在

        Args:
            remote_dir: 逻辑远程目录

        Raises:
            TargetError: 认证、权限或服务端错误
        """
        normalized = normalize_remote_path(remote_dir)
        if normalized == "/":
            return
        current = ""
        for segment in [item for item in normalized.split("/") if item]:
            current += "/" + segment
            if current in self._confirmed_dirs:
                continue
            response = self._client.request("MKCOL", current)
            status = response.status_code
            if 200 <= status < 300 or status == 405:
                self._confirmed_dirs.add(current)
                continue
            raise _map_http_status(status, "MKCOL", current)

    def list_files(self, remote_dir: str, suffix: str = "") -> list[RemoteFile]:
        """
        递归列出目录下的文件，跳过顶层 ``.temp`` 目录

        Args:
            remote_dir: 逻辑远程根目录
            suffix: 只保留完整相对路径以该后缀结尾的文件

        Returns:
            按相对路径排序的文件列表

        Raises:
            TargetError: 认证、权限、网络或 XML 解析错误
        """
        root = normalize_remote_path(remote_dir)
        files: list[RemoteFile] = []
        queue: deque[tuple[str, int]] = deque([(root, 0)])
        visited: set[str] = {root}
        listed_entries = 0
        while queue:
            current, depth = queue.popleft()
            if depth > MAX_PROPFIND_DEPTH:
                logger.error(
                    "WebDAV listing exceeded maximum depth %s at %s",
                    MAX_PROPFIND_DEPTH,
                    current,
                )
                raise TargetUnavailableError(
                    "WebDAV directory listing exceeded maximum depth "
                    f"{MAX_PROPFIND_DEPTH}"
                )
            response = self._propfind(current, "1")
            status = response.status_code
            if status == 404:
                if current == root:
                    return []
                continue
            if status not in {200, 207}:
                raise _map_http_status(status, "PROPFIND", current)
            entries = _parse_dav_xml(response.content)
            listed_entries += len(entries)
            if listed_entries > MAX_LISTED_ENTRIES:
                logger.error(
                    "WebDAV listing exceeded maximum entry count %s",
                    MAX_LISTED_ENTRIES,
                )
                raise TargetUnavailableError(
                    "WebDAV directory listing exceeded maximum entry count "
                    f"{MAX_LISTED_ENTRIES}"
                )
            for entry in entries:
                path = self._remote_path_from_href(entry.href, current)
                if path == current:
                    continue
                relative = posixpath.relpath(path, root)
                if relative == ".." or relative.startswith("../"):
                    raise TargetUnavailableError(
                        "WebDAV PROPFIND returned a path outside the requested "
                        "directory"
                    )
                if relative.split("/", 1)[0] == TEMP_DIR_NAME:
                    continue
                if entry.is_collection:
                    if path not in visited:
                        visited.add(path)
                        queue.append((path, depth + 1))
                    continue
                if suffix and not relative.endswith(suffix):
                    continue
                files.append(
                    RemoteFile(
                        path=relative,
                        size=entry.size,
                        mtime=entry.mtime,
                    )
                )
        return sorted(files, key=lambda item: item.path)

    def read_text(self, remote_path: str) -> str:
        """
        读取远端文本文件

        使用流式 GET 并限制响应字节数，避免不可信服务端返回超大账本段或边车
        导致内存耗尽。

        Args:
            remote_path: 逻辑远程路径

        Returns:
            UTF-8 文本内容

        Raises:
            TargetUnavailableError: 文件不存在、超过大小上限、非 UTF-8 或网络错误
            TargetAuthError: 认证失败
            TargetPermissionError: 权限不足
        """
        normalized = normalize_remote_path(remote_path)
        limit = (
            MAX_SIDECAR_RESPONSE_BYTES
            if normalized.endswith(".sha256")
            else MAX_TEXT_RESPONSE_BYTES
        )
        chunks: list[bytes] = []
        total = 0
        iterator = self._client.iter_content(normalized)
        try:
            for chunk in iterator:
                total += len(chunk)
                if total > limit:
                    logger.error(
                        "WebDAV GET %s exceeded text response limit (%s bytes)",
                        normalized,
                        limit,
                    )
                    raise TargetUnavailableError(
                        f"WebDAV GET {normalized} exceeded text response limit of "
                        f"{limit} bytes"
                    )
                chunks.append(chunk)
        finally:
            close = getattr(iterator, "close", None)
            if callable(close):
                close()
        data = b"".join(chunks)
        try:
            text: str = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise TargetUnavailableError(
                f"WebDAV GET {normalized} returned invalid UTF-8: {exc}"
            ) from exc
        return text

    def write_text_atomic(self, remote_path: str, content: str) -> None:
        """
        通过临时文件 PUT + MOVE Overwrite: T 原子替换远端文本

        Args:
            remote_path: 最终逻辑远程路径
            content: 文本内容

        Raises:
            TargetError: 父目录创建、写入或移动失败
        """
        normalized = normalize_remote_path(remote_path)
        parent = posixpath.dirname(normalized)
        if parent and parent != "/":
            self.ensure_dir(parent)
        tmp_path = f"{normalized}.tmp.{uuid.uuid4().hex}"
        try:
            put_response = self._client.request(
                "PUT",
                tmp_path,
                headers={"Content-Type": "text/plain; charset=utf-8"},
                content=content.encode("utf-8"),
            )
            if not 200 <= put_response.status_code < 300:
                raise _map_http_status(put_response.status_code, "PUT", tmp_path)
            destination = self._client.url_for(normalized)
            move_response = self._client.request(
                "MOVE",
                tmp_path,
                headers={
                    "Destination": destination,
                    "Overwrite": "T",
                },
            )
            if not 200 <= move_response.status_code < 300:
                raise _map_http_status(move_response.status_code, "MOVE", normalized)
        except Exception:
            self._delete_best_effort(tmp_path)
            raise

    def delete_file(self, remote_path: str) -> None:
        """
        删除远端文件；404 视为成功

        Args:
            remote_path: 逻辑远程路径

        Raises:
            TargetError: 认证、权限或不支持
        """
        normalized = normalize_remote_path(remote_path)
        response = self._client.request("DELETE", normalized)
        if 200 <= response.status_code < 300 or response.status_code == 404:
            return
        raise _map_http_status(response.status_code, "DELETE", normalized)

    def _exists_with_timeout(
        self,
        remote_path: str,
        *,
        timeout: float | None,
    ) -> bool:
        """
        按指定超时判断远端路径是否存在

        Args:
            remote_path: 逻辑远程路径
            timeout: 请求超时秒数；``None`` 使用客户端默认超时

        Returns:
            存在返回 ``True``；仅 404 返回 ``False``

        Raises:
            TargetError: 认证、权限、网络错误或 PROPFIND 不支持
        """
        normalized = normalize_remote_path(remote_path)
        response = self._propfind(normalized, "0", timeout=timeout)
        status = response.status_code
        if status in {200, 207}:
            return True
        if status == 404:
            return False
        if status in {405, 501}:
            head = self._client.request("HEAD", normalized, timeout=timeout)
            if 200 <= head.status_code < 300:
                return True
            if head.status_code == 404:
                return False
            raise _map_http_status(head.status_code, "HEAD", normalized)
        raise _map_http_status(status, "PROPFIND", normalized)

    def exists(self, remote_path: str) -> bool:
        """
        判断远端路径是否存在

        Args:
            remote_path: 逻辑远程路径

        Returns:
            存在返回 ``True``；仅 404 返回 ``False``

        Raises:
            TargetError: 认证、权限、网络错误或 PROPFIND 不支持
        """
        return self._exists_with_timeout(remote_path, timeout=None)

    def file_exists(self, remote_path: str) -> bool:
        """判断目标文件是否存在（兼容上传引擎接口）"""
        return self.exists(remote_path)

    def download_file(
        self,
        remote_path: str,
        local_path: Path,
        *,
        max_bytes: int | None = None,
    ) -> int:
        """
        通过流式 GET 下载远端文件到本地路径

        写入前逐块检查实际下载字节数，提供不依赖服务端自报大小的硬上限；
        超限时在写入超限块前失败，避免本地临时文件无限增长。

        Args:
            remote_path: 逻辑远端路径
            local_path: 本地目标文件路径
            max_bytes: 可选本次下载字节上限；与全局硬上限取较小值

        Returns:
            实际写入的字节数

        Raises:
            TargetError: 认证、权限、网络、服务端错误或超过大小上限
            OSError: 本地文件写入失败
        """
        normalized = normalize_remote_path(remote_path)
        limit = (
            MAX_DOWNLOAD_BYTES
            if max_bytes is None
            else min(max(0, int(max_bytes)), MAX_DOWNLOAD_BYTES)
        )
        target = Path(local_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        total = 0
        iterator = self._client.iter_content(normalized)
        try:
            with open(target, "wb") as handle:
                for chunk in iterator:
                    total += len(chunk)
                    if total > limit:
                        logger.error(
                            "WebDAV GET %s exceeded download size limit (%s bytes)",
                            normalized,
                            limit,
                        )
                        raise TargetUnavailableError(
                            f"WebDAV GET {normalized} exceeded download size limit "
                            f"of {limit} bytes"
                        )
                    handle.write(chunk)
        finally:
            close = getattr(iterator, "close", None)
            if callable(close):
                close()
        return total

    def _hash_remote_stream(
        self,
        remote_path: str,
        *,
        timeout: float | None = None,
    ) -> str:
        """
        流式下载远端文件并计算 SHA-256

        Args:
            remote_path: 标准化后的逻辑远程路径
            timeout: 超时秒数

        Returns:
            小写十六进制摘要
        """
        digest = hashlib.sha256()
        for chunk in self._client.iter_content(remote_path, timeout=timeout):
            digest.update(chunk)
        return digest.hexdigest()

    def hash_files(
        self,
        remote_dir: str,
        nice: int | None = None,
        ionice_class: int | None = None,
        *,
        extensions: Collection[str] | None = None,
        since: float | None = None,
        max_size: int | None = None,
    ) -> dict[str, str]:
        """
        通过流式下载计算目录下文件的 SHA-256

        Args:
            remote_dir: 逻辑远程目录
            nice: 忽略（无法作用于远端）
            ionice_class: 忽略（无法作用于远端）
            extensions: 只哈希这些扩展名（小写、带点）
            since: 只哈希修改时间不早于该时间戳的文件
            max_size: 只哈希不超过该字节数的文件

        Returns:
            相对路径到小写十六进制摘要的映射

        Raises:
            TargetError: 认证、网络或服务端错误；单文件 404 会跳过
        """
        del nice, ionice_class
        root = normalize_remote_path(remote_dir)
        allowed = {item.lower() for item in extensions} if extensions else None
        candidates: list[RemoteFile] = []
        for item in self.list_files(root):
            if allowed is not None and (
                posixpath.splitext(item.path)[1].lower() not in allowed
            ):
                continue
            if since is not None and item.mtime is not None and item.mtime < since:
                continue
            if max_size is not None and item.size > max_size:
                continue
            candidates.append(item)
        logger.info(
            "WebDAV has no server-side SHA-256; downloading %s file(s) under %s "
            "to compute hashes",
            len(candidates),
            root,
        )
        hashes: dict[str, str] = {}
        for item in candidates:
            remote_path = posixpath.join(root, item.path)
            try:
                hashes[item.path] = self._hash_remote_stream(remote_path)
            except TargetNotFoundError:
                logger.debug(
                    "Skipping disappeared WebDAV file during hash: %s", item.path
                )
                continue
            except TargetError as exc:
                logger.error("Failed to hash WebDAV file %s: %s", item.path, exc)
                raise
        return hashes

    def test_connection(self) -> bool:
        """
        使用轻量 PROPFIND 检查根 URL 可达与认证成功

        Returns:
            ``True`` 表示 WebDAV 根可访问；错误原因记录在日志和
            ``last_connection_error`` 中
        """
        self.last_connection_error = None
        try:
            response = self._propfind("/", "0")
            if response.status_code not in {200, 207}:
                error = _map_http_status(response.status_code, "PROPFIND", "/")
                self.last_connection_error = str(error)
                logger.error("WebDAV connection test failed: %s", error)
                return False
            _parse_dav_xml(response.content)
        except TargetError as exc:
            self.last_connection_error = str(exc)
            logger.error("WebDAV connection test failed: %s", exc)
            return False
        return True

    def probe_writable(self, remote_path: str) -> str:
        """
        通过 current-user-privilege-set 推断最近存在目录是否可写

        Args:
            remote_path: 目标目录逻辑路径

        Returns:
            ``writable`` / ``unwritable`` / ``unknown``
        """
        candidate = normalize_remote_path(remote_path)
        while True:
            try:
                response = self._propfind(candidate, "0", _XML_PRIVILEGE_BODY)
            except TargetError as exc:
                logger.warning(
                    "Failed to probe WebDAV write privileges for %s: %s",
                    candidate,
                    exc,
                )
                return TARGET_UNKNOWN
            status = response.status_code
            if status == 404:
                if candidate == "/":
                    return TARGET_UNKNOWN
                candidate = posixpath.dirname(candidate) or "/"
                continue
            if status not in {200, 207}:
                logger.warning(
                    "WebDAV privilege PROPFIND returned HTTP %s for %s",
                    status,
                    candidate,
                )
                return TARGET_UNKNOWN
            try:
                entries = _parse_dav_xml(response.content)
            except TargetError as exc:
                logger.warning(
                    "Failed to parse WebDAV privilege response for %s: %s",
                    candidate,
                    exc,
                )
                return TARGET_UNKNOWN
            for entry in entries:
                try:
                    entry_path = self._remote_path_from_href(entry.href, candidate)
                except TargetError:
                    continue
                if entry_path != candidate:
                    continue
                if not entry.has_privilege_set:
                    return TARGET_UNKNOWN
                if entry.privileges & {"write", "write-content"}:
                    return TARGET_WRITABLE
                return TARGET_UNWRITABLE
            return TARGET_UNKNOWN

    @staticmethod
    def _iter_fd_chunks(fd: int, deadline: float) -> Iterator[bytes]:
        """
        从已校验文件描述符按块读取上传内容

        Args:
            fd: 已打开且校验为普通文件的本地文件描述符
            deadline: 单调时钟截止时间

        Yields:
            文件内容块

        Raises:
            TimeoutError: 超过上传总耗时预算
        """
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError("WebDAV upload exceeded timeout budget")
            chunk = os.read(fd, _CHUNK_SIZE)
            if not chunk:
                break
            yield chunk

    def _iter_upload_chunks(self, local_path: Path, deadline: float) -> Iterator[bytes]:
        """
        按块读取本地文件用于流式上传，并检查总耗时预算

        以 ``O_NOFOLLOW`` 打开并校验普通文件后从同一 fd 读取，避免上传
        期间路径被替换为符号链接。

        Args:
            local_path: 本地文件路径
            deadline: 单调时钟截止时间

        Yields:
            文件内容块

        Raises:
            TimeoutError: 超过上传总耗时预算
        """
        fd = open_regular_file(
            local_path,
            os.O_RDONLY,
            enforce_mode=None,
            purpose="upload source file",
        )
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            yield from self._iter_fd_chunks(fd, deadline)
        finally:
            os.close(fd)

    def upload(
        self, local_path: Path, remote_path: str, timeout: int
    ) -> tuple[bool, str | None]:
        """
        以流式 PUT 上传单个文件到远端临时路径

        源文件以 ``O_NOFOLLOW`` 打开并校验为普通文件，上传请求始终从该
        已校验 fd 流式读取；请求结束后再次校验同一 fd 的元数据快照，避免
        上传期间文件被修改或替换。

        Args:
            local_path: 本地文件路径
            remote_path: 远端目标路径
            timeout: 单文件超时秒数

        Returns:
            ``(是否成功, 错误信息)``；失败时尽力删除远端临时文件
        """
        try:
            normalized = normalize_remote_path(remote_path)
            fd = open_regular_file(
                local_path,
                os.O_RDONLY,
                enforce_mode=None,
                purpose="upload source file",
            )
        except (OSError, ValueError) as exc:
            return False, str(exc)
        try:
            info = os.fstat(fd)
            size = info.st_size
            snapshot = (
                info.st_size,
                info.st_mtime_ns,
                info.st_ino,
                info.st_dev,
            )
            deadline = time.monotonic() + max(0.0, float(timeout))

            def make_stream() -> Iterator[bytes]:
                """为每次请求尝试重置 fd 偏移并返回新的流式迭代器"""
                os.lseek(fd, 0, os.SEEK_SET)
                return self._iter_fd_chunks(fd, deadline)

            try:
                response = self._client.request(
                    "PUT",
                    normalized,
                    headers={
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(size),
                    },
                    content_factory=make_stream,
                    timeout=timeout,
                )
                if not 200 <= response.status_code < 300:
                    error = str(
                        _map_http_status(response.status_code, "PUT", normalized)
                    )
                    self._delete_best_effort(normalized)
                    return False, error
                after = os.fstat(fd)
                if (
                    after.st_size,
                    after.st_mtime_ns,
                    after.st_ino,
                    after.st_dev,
                ) != snapshot:
                    self._delete_best_effort(normalized)
                    return False, "Local file changed during upload"
                return True, None
            except Exception as exc:  # noqa: BLE001 - 单文件失败返回结构化错误
                self._delete_best_effort(normalized)
                return False, str(exc)
        except OSError as exc:
            self._delete_best_effort(normalized)
            return False, str(exc)
        finally:
            os.close(fd)

    def upload_many(
        self, items: Sequence[tuple[Path, str]], timeout: int
    ) -> tuple[bool, str | None]:
        """顺序上传多个文件并复用 HTTP 连接"""
        for local_path, remote_path in items:
            ok, error = self.upload(local_path, remote_path, timeout)
            if not ok:
                return False, error
        return True, None

    def _classify_uncertain_move(
        self,
        temp_path: str,
        final_path: str,
        detail: str,
    ) -> tuple[str, str | None]:
        """
        MOVE 结果不确定时探测最终/临时文件并分类

        Args:
            temp_path: 标准化临时文件路径
            final_path: 标准化最终文件路径
            detail: 原始不确定错误描述

        Returns:
            ``("new", None)`` / ``("exists", None)`` / ``("retry", detail)`` /
            ``("error", 错误信息)``
        """
        try:
            final_exists = self._exists_with_timeout(
                final_path,
                timeout=_EXISTS_PROBE_TIMEOUT,
            )
            temp_exists = self._exists_with_timeout(
                temp_path,
                timeout=_EXISTS_PROBE_TIMEOUT,
            )
        except (TargetError, ValueError) as exc:
            logger.warning(
                "Failed to inspect WebDAV rename state for %s after %s: %s",
                final_path,
                detail,
                exc,
            )
            return "error", f"{detail}; 无法确认远端改名结果: {exc}"
        if final_exists and not temp_exists:
            logger.warning(
                "WebDAV MOVE result was uncertain (%s) but the target exists; "
                "treating as success: %s",
                detail,
                final_path,
            )
            return "new", None
        if final_exists and temp_exists:
            logger.warning(
                "WebDAV MOVE result was uncertain (%s) and both target and temp "
                "exist: %s",
                detail,
                final_path,
            )
            return "exists", None
        if temp_exists:
            logger.warning(
                "WebDAV MOVE did not complete (%s); temp still exists and target "
                "is absent: %s",
                detail,
                final_path,
            )
            return "retry", detail
        return "error", detail

    def place_no_overwrite(
        self,
        temp_path: str,
        final_path: str,
        *,
        timeout: float | None = None,
    ) -> tuple[str, str | None]:
        """
        预检查后使用 MOVE Overwrite: F 放置最终文件，目标存在时绝不覆盖

        超时、断连或服务端 5xx/408/429 时通过短超时 PROPFIND 探测最终文件
        与临时文件状态，区分成功、已存在、可安全重试与无法判断；明确错误
        响应直接返回，不重试。

        Args:
            temp_path: 临时文件逻辑路径
            final_path: 最终文件逻辑路径
            timeout: 单次 MOVE 尝试超时秒数；``None`` 使用客户端默认超时

        Returns:
            ``("new", None)`` / ``("exists", None)`` / ``("retry", 错误信息)`` /
            ``("error", 错误信息)``
        """
        try:
            normalized_temp = normalize_remote_path(temp_path)
            normalized_final = normalize_remote_path(final_path)
            if self.exists(normalized_final):
                return "exists", None
        except (TargetError, ValueError) as exc:
            return "error", str(exc)
        effective_timeout = None if timeout is None else max(0.001, float(timeout))
        try:
            destination = self._client.url_for(normalized_final)
            response = self._client.request(
                "MOVE",
                normalized_temp,
                headers={
                    "Destination": destination,
                    "Overwrite": "F",
                },
                timeout=effective_timeout,
            )
        except TargetUnavailableError as exc:
            return self._classify_uncertain_move(
                normalized_temp,
                normalized_final,
                str(exc),
            )
        except Exception as exc:  # noqa: BLE001 - 认证/权限等明确错误按失败处理
            return "error", str(exc)
        status = response.status_code
        if 200 <= status < 300:
            return "new", None
        if status == 412:
            return "exists", None
        if status in {408, 429} or 500 <= status < 600:
            detail = str(_map_http_status(status, "MOVE", normalized_final))
            return self._classify_uncertain_move(
                normalized_temp,
                normalized_final,
                detail,
            )
        return "error", str(_map_http_status(status, "MOVE", normalized_final))

    @staticmethod
    def _parse_size_text(text: str | None) -> int | None:
        """解析 Content-Length 文本为非负整数"""
        if text is None:
            return None
        trimmed = text.strip()
        if not trimmed or not trimmed.isdigit():
            return None
        return int(trimmed)

    def remote_size(self, remote_path: str) -> int | None:
        """
        读取远端文件大小，优先 HEAD Content-Length，回退 PROPFIND

        Args:
            remote_path: 逻辑远程路径

        Returns:
            字节数；无法读取时返回 ``None``
        """
        try:
            normalized = normalize_remote_path(remote_path)
            response = self._client.request("HEAD", normalized)
            status = response.status_code
            if 200 <= status < 300:
                size = self._parse_size_text(response.headers.get("content-length"))
                if size is not None:
                    return size
                # HEAD 成功但缺少/非法 Content-Length，继续回退 PROPFIND
            elif status == 404:
                return None
            elif status not in {405, 501}:
                logger.debug("WebDAV HEAD returned HTTP %s for %s", status, normalized)
                return None
            propfind = self._propfind(normalized, "0")
            if propfind.status_code not in {200, 207}:
                return None
            for entry in _parse_dav_xml(propfind.content):
                if self._remote_path_from_href(entry.href, normalized) == normalized:
                    return entry.size if entry.has_size else None
        except (TargetError, ValueError) as exc:
            logger.debug("Failed to read WebDAV file size for %s: %s", remote_path, exc)
            return None
        return None

    def sha256(self, remote_path: str, timeout: int | None = None) -> str | None:
        """
        流式下载远端文件并计算 SHA-256

        Args:
            remote_path: 逻辑远程路径
            timeout: 超时秒数

        Returns:
            小写十六进制摘要；失败时记录日志并返回 ``None``
        """
        try:
            normalized = normalize_remote_path(remote_path)
            return self._hash_remote_stream(normalized, timeout=timeout)
        except (TargetError, ValueError) as exc:
            logger.warning(
                "Failed to compute WebDAV SHA-256 for %s: %s", remote_path, exc
            )
            return None

    def remove_temp_files(self, names: Sequence[str], chunk_chars: int = 30000) -> int:
        """
        删除 ``.temp`` 下的指定临时文件，仅接受纯 basename

        Args:
            names: 临时文件名（不含目录）
            chunk_chars: 兼容参数，WebDAV 不使用命令长度分块

        Returns:
            实际删除（2xx）的文件数量；404 忽略
        """
        del chunk_chars
        base = str(getattr(self, "temp_dir", TEMP_DIR_NAME) or TEMP_DIR_NAME)
        removed = 0
        for name in names:
            if (
                not name
                or name in {".", ".."}
                or "/" in name
                or "\\" in name
                or "\x00" in name
            ):
                logger.debug("Ignoring invalid WebDAV temp file name: %r", name)
                continue
            remote_path = f"{base}/{name}"
            try:
                response = self._client.request(
                    "DELETE", normalize_remote_path(remote_path)
                )
            except (TargetError, ValueError) as exc:
                logger.debug(
                    "Failed to remove WebDAV temp file %s: %s", remote_path, exc
                )
                continue
            if 200 <= response.status_code < 300:
                removed += 1
            elif response.status_code != 404:
                logger.debug(
                    "Failed to remove WebDAV temp file %s: HTTP %s",
                    remote_path,
                    response.status_code,
                )
        return removed

    def remove_temp_chunk(self, quoted_paths: Sequence[str]) -> int:
        """
        解析引号内的远端临时路径后逐个删除并计数

        Args:
            quoted_paths: 带或不带单/双引号的远端路径列表

        Returns:
            实际删除（2xx）的文件数量
        """
        removed = 0
        for raw in quoted_paths:
            text = str(raw).strip()
            if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
                text = text[1:-1]
            if not text:
                continue
            try:
                normalized = normalize_remote_path(text)
                response = self._client.request("DELETE", normalized)
            except (TargetError, ValueError) as exc:
                logger.debug("Failed to remove WebDAV temp path %s: %s", raw, exc)
                continue
            if 200 <= response.status_code < 300:
                removed += 1
        return removed

    def cleanup_stale_temp(self, temp_dir: str, max_age_hours: float) -> int:
        """
        清理临时目录中 mtime 可解析且早于阈值的直接子文件

        Args:
            temp_dir: 临时目录逻辑路径
            max_age_hours: 保留小时数；<= 0 关闭

        Returns:
            成功删除的文件数量
        """
        if max_age_hours <= 0:
            return 0
        try:
            normalized_dir = normalize_remote_path(temp_dir)
            response = self._propfind(normalized_dir, "1")
            if response.status_code == 404:
                return 0
            if response.status_code not in {200, 207}:
                logger.warning(
                    "WebDAV temp cleanup PROPFIND returned HTTP %s for %s",
                    response.status_code,
                    normalized_dir,
                )
                return 0
            entries = _parse_dav_xml(response.content)
        except (TargetError, ValueError) as exc:
            logger.warning("Failed to list WebDAV temp directory %s: %s", temp_dir, exc)
            return 0
        deadline = time.time() - max_age_hours * 3600
        removed = 0
        for entry in entries:
            if entry.is_collection:
                continue
            try:
                path = self._remote_path_from_href(entry.href, normalized_dir)
            except TargetError:
                continue
            if path == normalized_dir:
                continue
            if posixpath.dirname(path) != normalized_dir:
                continue
            if entry.mtime is None or entry.mtime >= deadline:
                continue
            try:
                self.delete_file(path)
            except TargetError as exc:
                logger.debug("Failed to delete stale WebDAV temp %s: %s", path, exc)
                continue
            removed += 1
        if removed:
            logger.info(
                "Removed %s stale WebDAV temp file(s) older than %.1f h",
                removed,
                max_age_hours,
            )
        return removed

    def run_sftp_batch(
        self, commands: list[str], timeout: int
    ) -> subprocess.CompletedProcess[bytes]:
        """WebDAV 没有 SFTP 批处理接口"""
        del commands, timeout
        raise TargetUnsupportedError("WebDAV backend does not support SFTP batches")

    def upload_one_sftp(
        self, local_path: Path, remote_path: str, timeout: int
    ) -> tuple[bool, str | None]:
        """兼容单文件传输接口，委托给流式 PUT 上传"""
        return self.upload(local_path, remote_path, timeout)
