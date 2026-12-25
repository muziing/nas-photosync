"""远程后端参数解析、隔离根准备与清理。"""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from .isolation import validate_text
from .models import (
    MARKER_NAME,
    REMOTE_ROOT_TOKEN,
    SftpSettings,
    SmokeError,
    WebDavSettings,
)
from .runner import Runner, _run_process

DEFAULT_COMMAND_TIMEOUT = 300.0


def validate_remote_root(value: str, name: str) -> str:
    """
    校验远程隔离测试根路径。

    要求绝对 POSIX 路径、不含 ``.``/``..``、不能是根目录，且名称必须包含
    ``smoke``，避免误指向真实照片目录或账本目录。
    """
    text = validate_text(value, name)
    if not text.startswith("/"):
        raise SmokeError(f"{name} 必须是绝对 POSIX 路径: {text!r}")
    segments = [segment for segment in text.split("/") if segment]
    if not segments:
        raise SmokeError(f"{name} 不能是根目录 /")
    for segment in segments:
        if segment in {".", ".."}:
            raise SmokeError(f"{name} 不允许包含 . 或 .. 路径段: {text!r}")
    normalized = "/" + "/".join(segments)
    if REMOTE_ROOT_TOKEN not in normalized.casefold():
        raise SmokeError(
            f"{name} 必须包含 {REMOTE_ROOT_TOKEN!r} 以表明是隔离测试目录: {normalized}"
        )
    return normalized


def _load_config_section(path_text: str, backend: str) -> dict[str, Any]:
    """只读加载现有 v2 配置中的 ``destination.<backend>`` 连接参数。"""
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - 正常通过 uv 运行时不会发生
        raise SmokeError("读取现有配置需要 PyYAML，请通过 uv run 执行脚本") from exc
    path = Path(path_text).expanduser()
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise SmokeError(f"无法读取配置文件 {path}: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise SmokeError(f"配置文件不是合法 YAML {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise SmokeError(f"配置文件顶层不是映射: {path}")
    destination = data.get("destination")
    if not isinstance(destination, dict):
        raise SmokeError(f"配置缺少 destination 段: {path}")
    section = destination.get(backend)
    if not isinstance(section, dict):
        raise SmokeError(f"配置缺少 destination.{backend} 段: {path}")
    return section


def _pick(
    cli_value: object | None,
    section: dict[str, Any],
    key: str,
    default: Any = None,
) -> Any:
    """优先使用命令行值，其次使用配置文件值，最后回退默认值。"""
    if cli_value is not None:
        return cli_value
    if key in section:
        return section[key]
    return default


def _parse_bool(value: object, default: bool) -> bool:
    """把配置中的布尔值规范化为 bool，非法值回退默认值。"""
    if isinstance(value, bool):
        return value
    return default


def resolve_sftp_settings(args: argparse.Namespace) -> SftpSettings | None:
    """解析并校验 SFTP 连接参数。"""
    if "sftp" not in args.backends:
        return None
    section = _load_config_section(args.sftp_config, "sftp") if args.sftp_config else {}
    host = validate_text(str(_pick(args.sftp_host, section, "host", "")), "SFTP 主机")
    for bad in ("/", "\\", "@", " "):
        if bad in host or host.startswith("-"):
            raise SmokeError(f"SFTP 主机包含非法字符或前缀: {host!r}")
    username = validate_text(
        str(_pick(args.sftp_user, section, "username", "")), "SFTP 用户名"
    )
    for bad in ("/", "\\", "@", ":"):
        if bad in username or username.startswith("-"):
            raise SmokeError(f"SFTP 用户名包含非法字符或前缀: {username!r}")
    raw_port = _pick(args.sftp_port, section, "port", 22)
    try:
        port = int(raw_port)
    except (TypeError, ValueError) as exc:
        raise SmokeError(f"SFTP 端口非法: {raw_port!r}") from exc
    if not 1 <= port <= 65535:
        raise SmokeError(f"SFTP 端口必须在 1-65535 之间: {port}")
    key_path = str(_pick(args.sftp_key, section, "key_path", "~/.ssh/id_ed25519"))
    known_hosts = str(
        _pick(args.sftp_known_hosts, section, "known_hosts", "~/.ssh/known_hosts")
    )
    key_path = validate_text(key_path, "SFTP 私钥路径")
    known_hosts = validate_text(known_hosts, "SFTP known_hosts 路径")
    expanded_key = Path(key_path).expanduser()
    if not expanded_key.is_file():
        raise SmokeError(f"SFTP 私钥文件不存在: {expanded_key}")
    if not Path(known_hosts).expanduser().is_file():
        raise SmokeError(f"SFTP known_hosts 不存在: {Path(known_hosts).expanduser()}")
    if not args.sftp_remote_root:
        raise SmokeError("使用 sftp 后端时必须提供 --sftp-remote-root")
    return SftpSettings(
        host=host,
        port=port,
        username=username,
        key_path=key_path,
        known_hosts=known_hosts,
    )


def resolve_webdav_settings(args: argparse.Namespace) -> WebDavSettings | None:
    """解析并校验 WebDAV 连接参数。"""
    if "webdav" not in args.backends:
        return None
    section = (
        _load_config_section(args.webdav_config, "webdav") if args.webdav_config else {}
    )
    url = validate_text(str(_pick(args.webdav_url, section, "url", "")), "WebDAV URL")
    username = validate_text(
        str(_pick(args.webdav_user, section, "username", "")), "WebDAV 用户名"
    )
    password_file = validate_text(
        str(_pick(args.webdav_password_file, section, "password_file", "")),
        "WebDAV 密码文件",
    )
    ca_file = str(_pick(args.webdav_ca_file, section, "ca_file", "") or "")
    if ca_file:
        ca_file = validate_text(ca_file, "WebDAV CA 文件")
    tls_server_name = str(
        _pick(args.webdav_server_name, section, "tls_server_name", "") or ""
    )
    if tls_server_name:
        tls_server_name = validate_text(tls_server_name, "WebDAV TLS 主机名")
    settings = WebDavSettings(
        url=url,
        username=username,
        password_file=password_file,
        verify_tls=_parse_bool(section.get("verify_tls"), True),
        ca_file=ca_file,
        tls_server_name=tls_server_name,
        allow_insecure_http=_parse_bool(section.get("allow_insecure_http"), False),
        auth=str(section.get("auth", "auto") or "auto"),
        case_sensitive=_parse_bool(section.get("case_sensitive"), True),
        use_env_proxy=_parse_bool(section.get("use_env_proxy"), False),
    )
    probe = load_webdav_probe()
    try:
        scheme, _, _, _, _ = probe._parse_url(settings.url)
    except probe.ProbeError as exc:
        raise SmokeError(f"WebDAV URL 非法: {exc}") from exc
    if scheme == "http" and not settings.allow_insecure_http:
        raise SmokeError(
            "WebDAV URL 使用明文 HTTP，但配置未显式 allow_insecure_http: true"
        )
    if not args.webdav_remote_root:
        raise SmokeError("使用 webdav 后端时必须提供 --webdav-remote-root")
    return settings


def load_webdav_probe() -> Any:
    """导入 probes/ 下的 WebDAV 探测脚本，复用安全密码读取与 TLS 客户端。"""
    probes_dir = str(Path(__file__).resolve().parent.parent / "probes")
    if probes_dir not in sys.path:
        sys.path.insert(0, probes_dir)
    import webdav_probe

    return webdav_probe


def _sftp_ssh_base(settings: SftpSettings) -> list[str]:
    """构造严格主机密钥校验的 SSH 命令前缀。"""
    ssh = shutil.which("ssh")
    if ssh is None:
        raise SmokeError("使用 sftp 后端需要系统 OpenSSH Client（未找到 ssh）")
    return [
        ssh,
        "-i",
        str(Path(settings.key_path).expanduser()),
        "-p",
        str(settings.port),
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        f"UserKnownHostsFile={Path(settings.known_hosts).expanduser()}",
        f"{settings.username}@{settings.host}",
    ]


def setup_sftp_root(
    runner: Runner,
    settings: SftpSettings,
    remote_root: str,
) -> None:
    """创建全新的 SFTP 隔离根目录、标记文件与空 photos/ledger 子目录。"""
    base = _sftp_ssh_base(settings)
    root_q = shlex.quote(remote_root)
    marker_q = shlex.quote(f"{remote_root}/{MARKER_NAME}")
    photos_q = shlex.quote(f"{remote_root}/photos")
    ledger_q = shlex.quote(f"{remote_root}/ledger")
    create = (
        f"if [ -e {root_q} ]; then echo 'remote root already exists' >&2; exit 3; fi; "
        f"mkdir -- {root_q} && : > {marker_q} && "
        f"mkdir -- {photos_q} {ledger_q}"
    )
    runner.run(
        f"准备 SFTP 隔离根目录 {remote_root}",
        [*base, create],
        expect=(0,),
    )


def cleanup_sftp_root(
    runner: Runner | None,
    settings: SftpSettings,
    remote_root: str,
) -> bool:
    """删除带有标记的 SFTP 隔离根目录；标记缺失时拒绝删除。"""
    try:
        base = _sftp_ssh_base(settings)
    except SmokeError as exc:
        print(f"清理失败：{exc}", file=sys.stderr)
        return False
    root_q = shlex.quote(remote_root)
    marker_q = shlex.quote(f"{remote_root}/{MARKER_NAME}")
    command = (
        f"if [ -f {marker_q} ]; then rm -rf -- {root_q}; "
        f"elif [ ! -e {root_q} ]; then exit 0; "
        f"else echo 'cleanup marker missing; refusing to delete' >&2; exit 4; fi"
    )
    try:
        if runner is not None:
            runner.run(
                f"清理 SFTP 隔离根目录 {remote_root}",
                [*base, command],
                expect=(0,),
            )
            return True
        result = _run_process(
            [*base, command],
            timeout=DEFAULT_COMMAND_TIMEOUT,
            env=os.environ.copy(),
        )
        if result.returncode != 0:
            print(
                f"清理失败：SFTP 目录 {remote_root}: {result.stderr.strip()}",
                file=sys.stderr,
            )
            return False
        return True
    except (OSError, SmokeError, subprocess.SubprocessError) as exc:
        print(f"清理失败：SFTP 目录 {remote_root}: {exc}", file=sys.stderr)
        return False


def _webdav_client(settings: WebDavSettings) -> Any:
    """构造复用 webdav_probe TLS/认证处理的小型 WebDAV 客户端。"""
    probe = load_webdav_probe()
    scheme, host, port, netloc, base_path = probe._parse_url(settings.url)
    password = probe._load_password_file(settings.password_file)
    ca_file = str(Path(settings.ca_file).expanduser()) if settings.ca_file else None
    context = probe._make_ssl_context(
        verify=settings.verify_tls,
        ca_file=ca_file,
    )
    return probe.WebDAVClient(
        scheme=scheme,
        host=host,
        port=port,
        netloc=netloc,
        base_path=base_path,
        username=settings.username,
        password=password,
        timeout=30.0,
        ssl_context=context,
        tls_server_name=settings.tls_server_name or None,
    )


def snapshot_sftp_tree(settings: SftpSettings, remote_root: str) -> list[str]:
    """
    返回 SFTP 隔离根下的目录与文件快照，用于验证零写入。

    Args:
        settings: SFTP 连接参数
        remote_root: 隔离根目录

    Returns:
        按名称排序的 ``类型|相对路径|大小`` 行列表

    Raises:
        SmokeError: SSH 命令失败或超时
    """
    base = _sftp_ssh_base(settings)
    root_q = shlex.quote(remote_root)
    command = (
        f"if [ ! -d {root_q} ]; then exit 5; fi; "
        f"find {root_q} -printf '%y|%P|%s\\n' | LC_ALL=C sort"
    )
    try:
        result = _run_process(
            [*base, command],
            timeout=DEFAULT_COMMAND_TIMEOUT,
            env=os.environ.copy(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SmokeError(f"无法读取 SFTP 快照 {remote_root}: {exc}") from exc
    if result.returncode != 0:
        raise SmokeError(
            f"无法读取 SFTP 快照 {remote_root}: "
            f"{result.stderr.strip() or result.returncode}"
        )
    return [line for line in result.stdout.splitlines() if line.strip()]


def snapshot_webdav_tree(settings: WebDavSettings, remote_root: str) -> list[str]:
    """
    递归读取 WebDAV 隔离根目录快照，用于验证零写入。

    Args:
        settings: WebDAV 连接参数
        remote_root: WebDAV 逻辑根目录

    Returns:
        按名称排序的 ``d:路径`` / ``f:路径`` 列表

    Raises:
        SmokeError: PROPFIND 或 XML 解析失败
    """
    probe = load_webdav_probe()
    try:
        client = _webdav_client(settings)
    except probe.ProbeError as exc:
        raise SmokeError(f"WebDAV 参数/密码文件错误: {exc}") from exc
    entries: list[str] = [f"d:{remote_root}"]

    def walk(path: str) -> None:
        """递归收集目录下的子集合与文件路径。"""
        for child, is_collection in _webdav_propfind_children(client, probe, path):
            if is_collection:
                entries.append(f"d:{child}")
                walk(child)
            else:
                entries.append(f"f:{child}")

    walk(remote_root)
    return sorted(entries)


def _webdav_propfind_children(
    client: Any,
    probe: Any,
    path: str,
) -> list[tuple[str, bool]]:
    """PROPFIND Depth: 1 并返回 ``(逻辑子路径, 是否集合)`` 列表。"""
    response = client.request(
        "PROPFIND",
        path,
        headers={
            "Depth": "1",
            "Content-Type": "application/xml; charset=utf-8",
        },
        body_factory=lambda: probe.XML_PROPFIND_BODY,
        read_mode="bytes",
    )
    if response.status == 404:
        return []
    if response.status not in {200, 207}:
        raise SmokeError(
            f"WebDAV PROPFIND {path} 失败: {response.status} {response.reason}"
        )
    try:
        root = ET.fromstring(response.body)
    except ET.ParseError as exc:
        raise SmokeError(f"WebDAV PROPFIND XML 解析失败: {exc}") from exc
    current = unquote(client.join_remote(path)).rstrip("/") or "/"
    children: list[tuple[str, bool]] = []
    for node in root.findall("d:response", probe.XML_NS):
        href = node.findtext("d:href", default="", namespaces=probe.XML_NS)
        if not href:
            continue
        href_path = unquote(urlsplit(href).path).rstrip("/") or "/"
        if href_path == current or not href_path.startswith(current.rstrip("/") + "/"):
            continue
        relative = href_path[len(current.rstrip("/")) + 1 :]
        if not relative:
            continue
        child = path.rstrip("/") + "/" + relative
        collection = (
            node.find(
                "d:propstat/d:prop/d:resourcetype/d:collection",
                probe.XML_NS,
            )
            is not None
        )
        children.append((child, collection))
    return children


def setup_webdav_root(
    runner: Runner,
    settings: WebDavSettings,
    remote_root: str,
) -> None:
    """确认父目录存在并创建全新的 WebDAV 隔离根目录与标记文件。"""
    probe = load_webdav_probe()
    try:
        client = _webdav_client(settings)
    except probe.ProbeError as exc:
        raise SmokeError(f"WebDAV 参数/密码文件错误: {exc}") from exc
    parent = remote_root.rsplit("/", 1)[0] or "/"
    parent_resp = client.request(
        "PROPFIND",
        parent,
        headers={"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
        body_factory=lambda: probe.XML_PROPFIND_BODY,
        read_mode="bytes",
    )
    if parent_resp.status not in {200, 207}:
        raise SmokeError(
            f"WebDAV 隔离根目录的父目录不存在或不可访问: {parent} "
            f"(HTTP {parent_resp.status})"
        )
    exists = client.request(
        "PROPFIND",
        remote_root,
        headers={"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
        body_factory=lambda: probe.XML_PROPFIND_BODY,
        read_mode="bytes",
    )
    if exists.status != 404:
        raise SmokeError(
            f"WebDAV 隔离根目录已存在，拒绝复用: {remote_root} (HTTP {exists.status})"
        )
    runner.log(f"==> 准备 WebDAV 隔离根目录 {remote_root}")
    mkcol = client.request("MKCOL", remote_root, read_mode="discard")
    if mkcol.status not in {200, 201, 204}:
        runner.failures.append("准备 WebDAV 隔离根目录")
        raise SmokeError(f"MKCOL {remote_root} 失败: {mkcol.status} {mkcol.reason}")
    marker_path = f"{remote_root}/{MARKER_NAME}"
    put = client.request(
        "PUT",
        marker_path,
        headers={"Content-Type": "text/plain"},
        body_factory=lambda: b"nas-photosync-smoke\n",
        read_mode="discard",
    )
    if put.status not in {200, 201, 204}:
        runner.failures.append("准备 WebDAV 隔离根目录")
        raise SmokeError(f"写入 WebDAV 标记失败: {put.status} {put.reason}")
    for child in ("photos", "ledger"):
        mkdir = client.request("MKCOL", f"{remote_root}/{child}", read_mode="discard")
        if mkdir.status not in {200, 201, 204, 405}:
            runner.failures.append("准备 WebDAV 隔离根目录")
            raise SmokeError(
                f"MKCOL {remote_root}/{child} 失败: {mkdir.status} {mkdir.reason}"
            )
    runner.log(f"    PASS: 准备 WebDAV 隔离根目录 {remote_root}")


def cleanup_webdav_root(settings: WebDavSettings, remote_root: str) -> bool:
    """确认标记后递归删除 WebDAV 隔离根目录。"""
    probe = load_webdav_probe()
    try:
        client = _webdav_client(settings)
        marker_path = f"{remote_root}/{MARKER_NAME}"
        marker = client.request("GET", marker_path, read_mode="bytes")
        if marker.status != 200 or b"nas-photosync-smoke" not in marker.body:
            root_resp = client.request(
                "PROPFIND",
                remote_root,
                headers={
                    "Depth": "0",
                    "Content-Type": "application/xml; charset=utf-8",
                },
                body_factory=lambda: probe.XML_PROPFIND_BODY,
                read_mode="bytes",
            )
            if root_resp.status != 404:
                print(
                    f"清理失败：WebDAV 标记不存在或内容不符，拒绝删除 {remote_root}",
                    file=sys.stderr,
                )
                return False
            # 根目录本身不存在，清理可视为幂等成功。
            return True

        def delete_tree(path: str) -> None:
            """先递归删除子集合与文件，再删除当前集合。"""
            for child, is_collection in _webdav_propfind_children(client, probe, path):
                if is_collection:
                    delete_tree(child)
                else:
                    response = client.request("DELETE", child, read_mode="discard")
                    if response.status not in {200, 202, 204, 404}:
                        raise SmokeError(
                            f"DELETE {child} 失败: {response.status} {response.reason}"
                        )
                if is_collection:
                    target = child if child.endswith("/") else child + "/"
                    response = client.request("DELETE", target, read_mode="discard")
                    if response.status not in {200, 202, 204, 404}:
                        raise SmokeError(
                            f"DELETE {target} 失败: {response.status} {response.reason}"
                        )

        delete_tree(remote_root)
        delete_root = client.request(
            "DELETE",
            remote_root + "/",
            read_mode="discard",
        )
        if delete_root.status not in {200, 202, 204, 404}:
            raise SmokeError(
                f"DELETE {remote_root}/ 失败: {delete_root.status} {delete_root.reason}"
            )
        check = client.request(
            "PROPFIND",
            remote_root,
            headers={"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
            body_factory=lambda: probe.XML_PROPFIND_BODY,
            read_mode="bytes",
        )
        if check.status != 404:
            raise SmokeError(f"清理后 WebDAV 隔离目录仍存在: HTTP {check.status}")
        return True
    except Exception as exc:  # noqa: BLE001 - 清理失败需报告
        print(f"清理失败：WebDAV 目录 {remote_root}: {exc}", file=sys.stderr)
        return False
