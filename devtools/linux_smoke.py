#!/usr/bin/env python3
"""
Linux 功能冒烟测试脚本

在隔离的临时目录中复用 ``nasphotosync`` 的用户行为，覆盖：

- 配置模板生成与离线预检错误；
- ``inspect`` / ``preview`` / ``feedback-test --check-only``；
- ``local`` / ``sftp`` / ``webdav`` 三种后端的 ``doctor``、在线 dry-run、
  首次同步、状态、核验、审计、对账、账本拉取/导出、缓存重建与二次快速跳过；
- 外部钩子 ``started`` / ``success`` / ``no_photos`` 事件；
- ``watch`` 单次同步与无卡超时退出码；
- 空卡、普通 U 盘、重复内容与同名不同内容冲突（原子不覆盖）；
- 可选的真实 SD 卡只读 ``inspect`` / ``preview`` / ``dry-run``。

所有本地状态、缓存、日志和配置均位于独立测试根目录；远程后端只使用显式
指定且名称包含 ``smoke`` 的全新隔离根目录，写入标记并在结束后清理。默认
不改写真实配置、真实照片目录、真实账本目录，也不会卸载真实 SD 卡。

典型用法::

    # 完全离线：只测试 local 后端，不需要 NAS 或真实 SD 卡
    uv run python devtools/linux_smoke.py

    # 三后端 + 真实卡只读检查（连接参数只从现有配置读取，不修改原配置）
    uv run python devtools/linux_smoke.py \\
      --backends local,sftp,webdav \\
      --real-card /run/media/$USER/DA0C-005E \\
      --sftp-config ~/.config/nas-photosync/config.yaml \\
      --sftp-remote-root "/vol1/1000/.nas-photosync-smoke-$(date +%Y%m%d-%H%M%S)" \\
      --webdav-config ~/.config/nas-photosync/config.yaml \\
      --webdav-remote-root "/WebDAV_Files/.nas-photosync-smoke-$(date +%Y%m%d-%H%M%S)"

退出码：0 全部通过；1 冒烟或清理失败；2 参数或环境错误。
"""

from __future__ import annotations

import argparse
import calendar
import json
import os
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
MARKER_NAME = ".nas-photosync-linux-smoke-marker"
DEFAULT_COMMAND_TIMEOUT = 300.0
REMOTE_ROOT_TOKEN = "smoke"

# 测试用合成媒体内容：JPEG 以 SOI 头开头，NEF 使用最小 TIFF 头，
# 没有 EXIF 时扫描器会按文件修改时间生成目标文件名。
JPEG_TEMPLATE = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    b"NAS PhotoSync Linux smoke JPEG: "
)
NEF_TEMPLATE = b"II*\x00\x08\x00\x00\x00NAS PhotoSync Linux smoke NEF: "


class SmokeError(RuntimeError):
    """冒烟流程中的可预期失败"""


@dataclass(frozen=True)
class SftpSettings:
    """SFTP 连接参数"""

    host: str
    port: int
    username: str
    key_path: str
    known_hosts: str


@dataclass(frozen=True)
class WebDavSettings:
    """WebDAV 连接参数"""

    url: str
    username: str
    password_file: str
    verify_tls: bool = True
    ca_file: str = ""
    tls_server_name: str = ""
    allow_insecure_http: bool = False
    auth: str = "auto"
    case_sensitive: bool = True
    use_env_proxy: bool = False


@dataclass
class CommandResult:
    """一次子进程命令执行结果"""

    name: str
    returncode: int
    stdout: str
    stderr: str
    data: Any = None


@dataclass
class BackendEnv:
    """单个后端测试环境"""

    name: str
    base_dir: Path
    config_path: Path
    hook_log: Path
    cards_dir: Path
    photos_dir: Path | None = None
    ledger_dir: Path | None = None
    remote_root: str | None = None
    cleanup: Callable[[], None] | None = None
    setup: Callable[[], None] | None = None


@dataclass
class CleanupAction:
    """退出前需要执行的清理动作"""

    name: str
    action: Callable[[], bool]


def _configure_stdio() -> None:
    """在非 UTF-8 控制台或管道下避免中文输出触发 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass


def _yaml(value: object) -> str:
    """把 Python 值编码为可安全嵌入 YAML 的双引号字符串或标量。"""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def _validate_text(value: str, name: str) -> str:
    """拒绝空值、换行与控制字符，返回去首尾空白的文本。"""
    text = value.strip()
    if not text:
        raise SmokeError(f"{name} 不能为空")
    for char in text:
        code = ord(char)
        if code < 0x20 or code == 0x7F:
            raise SmokeError(f"{name} 不能包含换行或控制字符")
    return text


def _validate_local_root_text(value: str, name: str) -> str:
    """校验本地临时根路径文本。"""
    return _validate_text(value, name)


def _validate_remote_root(value: str, name: str) -> str:
    """
    校验远程隔离测试根路径。

    要求绝对 POSIX 路径、不含 ``.``/``..``、不能是根目录，且名称必须包含
    ``smoke``，避免误指向真实照片目录或账本目录。
    """
    text = _validate_text(value, name)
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


def _require_mapping(value: object, name: str) -> dict[str, Any]:
    """确保 YAML 节点是字典。"""
    if not isinstance(value, dict):
        raise SmokeError(f"{name} 必须是 YAML 映射")
    return value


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
    cli_value: object | None, section: dict[str, Any], key: str, default: Any = None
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


def _resolve_sftp_settings(args: argparse.Namespace) -> SftpSettings | None:
    """解析并校验 SFTP 连接参数。"""
    if "sftp" not in args.backends:
        return None
    section = _load_config_section(args.sftp_config, "sftp") if args.sftp_config else {}
    host = _validate_text(str(_pick(args.sftp_host, section, "host", "")), "SFTP 主机")
    for bad in ("/", "\\", "@", " "):
        if bad in host or host.startswith("-"):
            raise SmokeError(f"SFTP 主机包含非法字符或前缀: {host!r}")
    username = _validate_text(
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
    key_path = _validate_text(key_path, "SFTP 私钥路径")
    known_hosts = _validate_text(known_hosts, "SFTP known_hosts 路径")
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


def _resolve_webdav_settings(args: argparse.Namespace) -> WebDavSettings | None:
    """解析并校验 WebDAV 连接参数。"""
    if "webdav" not in args.backends:
        return None
    section = (
        _load_config_section(args.webdav_config, "webdav") if args.webdav_config else {}
    )
    url = _validate_text(str(_pick(args.webdav_url, section, "url", "")), "WebDAV URL")
    username = _validate_text(
        str(_pick(args.webdav_user, section, "username", "")), "WebDAV 用户名"
    )
    password_file = _validate_text(
        str(_pick(args.webdav_password_file, section, "password_file", "")),
        "WebDAV 密码文件",
    )
    ca_file = str(_pick(args.webdav_ca_file, section, "ca_file", "") or "")
    if ca_file:
        ca_file = _validate_text(ca_file, "WebDAV CA 文件")
    tls_server_name = str(
        _pick(args.webdav_server_name, section, "tls_server_name", "") or ""
    )
    if tls_server_name:
        tls_server_name = _validate_text(tls_server_name, "WebDAV TLS 主机名")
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
    probe = _load_webdav_probe()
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


def _load_webdav_probe() -> Any:
    """导入同目录的 WebDAV 探测脚本，复用安全密码读取与 TLS 客户端。"""
    devtools_dir = str(Path(__file__).resolve().parent)
    if devtools_dir not in sys.path:
        sys.path.insert(0, devtools_dir)
    import webdav_probe

    return webdav_probe


def _prepare_test_root(value: str | None) -> Path:
    """创建并标记互不污染的本地测试根目录。"""
    if value is None:
        root = Path(tempfile.mkdtemp(prefix="nas-photosync-linux-smoke-"))
    else:
        text = _validate_local_root_text(value, "--test-root")
        root = Path(text).expanduser()
        if root.exists():
            if not root.is_dir():
                raise SmokeError(f"--test-root 不是目录: {root}")
            if any(root.iterdir()):
                raise SmokeError(
                    f"--test-root 必须为空目录或不存在，拒绝清理已有内容: {root}"
                )
        else:
            root.mkdir(parents=True, mode=0o700)
    os.chmod(root, 0o700)
    marker = root / MARKER_NAME
    marker.write_text("nas-photosync-linux-smoke\n", encoding="utf-8")
    os.chmod(marker, 0o600)
    return root


def _detect_cli_command() -> list[str]:
    """确定调用 nasphotosync 的命令前缀，优先使用当前解释器模块入口。"""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    probe = subprocess.run(
        [sys.executable, "-c", "import nas_photosync"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if probe.returncode == 0:
        return [sys.executable, "-m", "nas_photosync"]
    uv = shutil.which("uv")
    if uv is not None:
        return [uv, "run", "--locked", "nasphotosync"]
    raise SmokeError(
        "当前 Python 无法导入 nas_photosync，且未找到 uv；请使用 "
        "`uv run python devtools/linux_smoke.py` 运行"
    )


def _write_fixture_file(path: Path, content: bytes, timestamp: float) -> None:
    """写入合成媒体文件并固定修改时间。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (timestamp, timestamp))


def _prepare_cards(cards_dir: Path) -> dict[str, Path]:
    """创建相机卡、空卡、普通 U 盘与重复内容卡目录。"""
    camera = cards_dir / "camera"
    dcf = camera / "DCIM" / "100NZ502"
    dcf.mkdir(parents=True, exist_ok=True)
    base_ts = float(calendar.timegm((2025, 1, 2, 3, 4, 5)))
    _write_fixture_file(
        dcf / "DSC_0001.JPG",
        JPEG_TEMPLATE + b"DSC_0001\n\xff\xd9",
        base_ts,
    )
    _write_fixture_file(
        dcf / "DSC_0002.JPG",
        JPEG_TEMPLATE + b"DSC_0002\n\xff\xd9",
        base_ts + 60,
    )
    _write_fixture_file(
        dcf / "DSC_0003.NEF",
        NEF_TEMPLATE + b"DSC_0003\n",
        base_ts + 120,
    )
    (camera / "NIKON001.DSC").write_bytes(b"Nikon smoke fixture\n")
    (dcf / "NC_FLLST.DAT").write_bytes(b"auxiliary fixture\n")

    empty = cards_dir / "empty"
    (empty / "DCIM" / "100NZ502").mkdir(parents=True, exist_ok=True)

    usb = cards_dir / "usb"
    (usb / "Documents").mkdir(parents=True, exist_ok=True)
    (usb / "Documents" / "readme.txt").write_text(
        "普通 U 盘模拟目录，不含 DCIM\n", encoding="utf-8"
    )

    duplicate = cards_dir / "duplicate"
    dup_dcf = duplicate / "DCIM" / "100NZ502"
    _write_fixture_file(
        dup_dcf / "DSC_9001.JPG",
        JPEG_TEMPLATE + b"DSC_0001\n\xff\xd9",
        base_ts + 300,
    )
    return {
        "camera": camera,
        "empty": empty,
        "usb": usb,
        "duplicate": duplicate,
    }


def _write_backend_config(
    *,
    config_path: Path,
    backend: str,
    base_dir: Path,
    mount_point: Path,
    hook_log: Path,
    host_id: str,
    sftp: SftpSettings | None,
    sftp_remote_root: str | None,
    webdav: WebDavSettings | None,
    webdav_remote_root: str | None,
) -> None:
    """生成完全隔离的 v2 测试配置（0600 权限）。"""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(config_path.parent, 0o700)
    state_dir = base_dir / "state"
    cache_dir = base_dir / "cache"
    log_file = base_dir / "logs" / "nasphotosync.log"
    hook_command = f"cat >> {shlex.quote(str(hook_log))}"
    lines: list[str] = [
        "config_version: 2",
        "source:",
        f"  mount_point: {_yaml(str(mount_point))}",
        "  scan_roots: []",
        "  discovery: auto",
        "  eject: never",
        "  card_id: auto",
        "  watch:",
        "    poll_interval_sec: 0.1",
        "    settle_sec: 0.1",
        "    timeout_sec: 0",
        "    loop: false",
        "    loop_interval_sec: 1.0",
        "    removed_settle_sec: 0.1",
        "destination:",
        f"  backend: {_yaml(backend)}",
    ]
    if backend == "local":
        lines.extend(
            [
                "  local:",
                f"    photos_dir: {_yaml(str(base_dir / 'photos'))}",
                f"    ledger_dir: {_yaml(str(base_dir / 'ledger'))}",
            ]
        )
    elif backend == "sftp":
        assert sftp is not None and sftp_remote_root is not None
        lines.extend(
            [
                f"  photos_root: {_yaml(sftp_remote_root + '/photos')}",
                f"  ledger_root: {_yaml(sftp_remote_root + '/ledger')}",
                "  sftp:",
                f"    host: {_yaml(sftp.host)}",
                f"    port: {sftp.port}",
                f"    username: {_yaml(sftp.username)}",
                f"    key_path: {_yaml(sftp.key_path)}",
                f"    known_hosts: {_yaml(sftp.known_hosts)}",
                "    strict_host_key_checking: true",
                "    batch_mode: true",
            ]
        )
    elif backend == "webdav":
        assert webdav is not None and webdav_remote_root is not None
        lines.extend(
            [
                f"  photos_root: {_yaml(webdav_remote_root + '/photos')}",
                f"  ledger_root: {_yaml(webdav_remote_root + '/ledger')}",
                "  webdav:",
                f"    url: {_yaml(webdav.url)}",
                f"    username: {_yaml(webdav.username)}",
                f"    password_file: {_yaml(webdav.password_file)}",
                f"    verify_tls: {_yaml(webdav.verify_tls)}",
                f"    ca_file: {_yaml(webdav.ca_file)}",
                f"    tls_server_name: {_yaml(webdav.tls_server_name)}",
                f"    allow_insecure_http: {_yaml(webdav.allow_insecure_http)}",
                f"    auth: {_yaml(webdav.auth)}",
                f"    case_sensitive: {_yaml(webdav.case_sensitive)}",
                f"    use_env_proxy: {_yaml(webdav.use_env_proxy)}",
            ]
        )
    else:  # pragma: no cover - 参数解析已限制后端集合
        raise SmokeError(f"不支持的后端: {backend}")

    lines.extend(
        [
            "photos:",
            "  layout: monthly",
            "media:",
            "  include_videos: true",
            "ledger:",
            f"  host_id: {_yaml(host_id)}",
            "  verify_segments: true",
            "  segment_max_events: 100",
            "transfer:",
            "  strategy: stage",
            "  verify:",
            "    mode: hash",
            "  rename:",
            "    timeout_sec: 10",
            "    retries: 1",
            "    retry_backoff_sec: 0.2",
            "state:",
            f"  dir: {_yaml(str(state_dir))}",
            "cache:",
            f"  dir: {_yaml(str(cache_dir))}",
            "  max_size_gb: 5",
            "  min_free_gb: 1",
            "  retention_days: 7",
            "  cleanup_on_success: true",
            "logging:",
            "  level: INFO",
            f"  file: {_yaml(str(log_file))}",
            "  max_size_mb: 10",
            "  backup_count: 3",
            "feedback:",
            "  sound:",
            "    mode: 'off'",
            "  notifications:",
            "    mode: 'off'",
            "hooks:",
            "  commands:",
            "    - command:",
            "        - /bin/sh",
            "        - -c",
            f"        - {_yaml(hook_command)}",
            "      events:",
            "        - started",
            "        - success",
            "        - no_photos",
            "      timeout_sec: 5",
            "timezone: Asia/Shanghai",
            "language: en",
            "",
        ]
    )
    config_path.write_text("\n".join(lines), encoding="utf-8")
    os.chmod(config_path, 0o600)


def _run_process(
    command: list[str],
    *,
    timeout: float,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """执行外部命令并统一 UTF-8 解码，不自动抛出异常。"""
    return subprocess.run(
        command,
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


class Runner:
    """记录并执行冒烟步骤。"""

    def __init__(
        self,
        *,
        root: Path,
        cli_command: list[str],
        verbose: bool,
        command_timeout: float,
    ) -> None:
        """初始化日志、结果目录与命令环境。"""
        self.root = root
        self.cli_command = cli_command
        self.verbose = verbose
        self.command_timeout = command_timeout
        self.log_path = root / "logs" / "smoke.log"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.log_path.parent, 0o700)
        self.results_dir = root / "results"
        self.results_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.results_dir, 0o700)
        self.env = os.environ.copy()
        self.env["PYTHONUTF8"] = "1"
        # 固定验证输出语言，避免调用者环境或 pytest 全局语言覆盖配置。
        self.env["NASPHOTOSYNC_LANG"] = "en"
        self.step_index = 0
        self.passed = 0
        self.failures: list[str] = []

    def log(self, message: str) -> None:
        """同时输出到终端与冒烟日志文件。"""
        print(message, flush=True)
        with self.log_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(message + "\n")

    def cli(self, config_path: Path, *args: str) -> list[str]:
        """构造带独立配置的命令行。"""
        return [*self.cli_command, "--config", str(config_path), *args]

    def run(
        self,
        name: str,
        command: list[str],
        *,
        expect: tuple[int, ...] = (0,),
        parse_json: bool = False,
    ) -> CommandResult:
        """执行一个命令步骤，校验退出码并可解析 JSON 输出。"""
        self.step_index += 1
        safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_")
        prefix = self.results_dir / f"{self.step_index:02d}-{safe_name}"
        self.log(f"==> {name}")
        if self.verbose:
            self.log("    $ " + shlex.join(command))
        started = time.monotonic()
        try:
            proc = _run_process(
                command,
                timeout=self.command_timeout,
                env=self.env,
            )
        except subprocess.TimeoutExpired as exc:
            self.failures.append(name)
            self.log(f"    FAIL: 超时（{self.command_timeout}s）: {exc}")
            raise SmokeError(f"{name} 执行超时") from exc
        elapsed = time.monotonic() - started
        prefix.with_suffix(".out").write_text(proc.stdout, encoding="utf-8")
        prefix.with_suffix(".err").write_text(proc.stderr, encoding="utf-8")
        self.log(f"    exit={proc.returncode} ({elapsed:.2f}s)")
        if self.verbose and proc.stdout.strip():
            for line in proc.stdout.rstrip().splitlines():
                self.log("    | " + line)
        if self.verbose and proc.stderr.strip():
            for line in proc.stderr.rstrip().splitlines():
                self.log("    ! " + line)
        if proc.returncode not in expect:
            self.failures.append(name)
            self.log(f"    FAIL: 期望退出码 {expect}，实际 {proc.returncode}")
            self._print_failure_output(proc.stdout, proc.stderr)
            raise SmokeError(f"{name} 退出码异常: {proc.returncode}")
        data: Any = None
        if parse_json:
            try:
                data = json.loads(proc.stdout)
            except json.JSONDecodeError as exc:
                self.failures.append(name)
                self.log(f"    FAIL: stdout 不是合法 JSON: {exc}")
                self._print_failure_output(proc.stdout, proc.stderr)
                raise SmokeError(f"{name} 输出不是合法 JSON") from exc
        self.passed += 1
        self.log(f"    PASS: {name}")
        return CommandResult(
            name=name,
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            data=data,
        )

    def run_cli(
        self,
        name: str,
        config_path: Path,
        *args: str,
        expect: tuple[int, ...] = (0,),
        parse_json: bool = False,
    ) -> CommandResult:
        """执行 nasphotosync 子命令步骤。"""
        return self.run(
            name,
            self.cli(config_path, *args),
            expect=expect,
            parse_json=parse_json,
        )

    def expect(self, condition: bool, message: str) -> None:
        """断言条件成立，否则记录失败并抛出 SmokeError。"""
        if not condition:
            self.failures.append(message)
            self.log(f"    FAIL: {message}")
            raise SmokeError(message)

    def _print_failure_output(self, stdout: str, stderr: str) -> None:
        """在失败时打印诊断输出尾部。"""
        for label, text in (("stdout", stdout), ("stderr", stderr)):
            stripped = text.strip()
            if not stripped:
                continue
            lines = stripped.splitlines()
            tail = lines[-30:]
            self.log(f"    --- {label} (last {len(tail)} lines) ---")
            for line in tail:
                self.log("    " + line)


def _hook_events(path: Path) -> list[str]:
    """读取钩子捕获文件中的事件名列表。"""
    if not path.exists():
        return []
    events: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SmokeError(f"钩子输出不是合法 JSONL: {path}: {exc}") from exc
        if isinstance(payload, dict) and isinstance(payload.get("event"), str):
            events.append(payload["event"])
    return events


def _sftp_ssh_base(settings: SftpSettings) -> list[str]:
    """构造严格主机密钥校验的 SSH 命令前缀。"""
    return [
        "ssh",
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


def _setup_sftp_root(
    runner: Runner,
    settings: SftpSettings,
    remote_root: str,
) -> None:
    """创建全新的 SFTP 隔离根目录并写入清理标记。"""
    ssh = shutil.which("ssh")
    if ssh is None:
        raise SmokeError("使用 sftp 后端需要系统 OpenSSH Client（未找到 ssh）")
    base = _sftp_ssh_base(settings)
    base[0] = ssh
    root_q = shlex.quote(remote_root)
    marker_q = shlex.quote(f"{remote_root}/{MARKER_NAME}")
    photos_q = shlex.quote(f"{remote_root}/photos")
    ledger_q = shlex.quote(f"{remote_root}/ledger")
    create = (
        f"if [ -e {root_q} ]; then echo 'remote root already exists' >&2; exit 3; fi; "
        f"mkdir -- {root_q} && : > {marker_q} && "
        f"mkdir -- {photos_q} {ledger_q}"
    )
    result = runner.run(
        f"准备 SFTP 隔离根目录 {remote_root}",
        [*base, create],
        expect=(0,),
    )
    del result


def _cleanup_sftp_root(
    runner: Runner | None,
    settings: SftpSettings,
    remote_root: str,
) -> bool:
    """删除带有标记的 SFTP 隔离根目录；标记缺失时拒绝删除。"""
    ssh = shutil.which("ssh")
    if ssh is None:
        print(f"清理失败：未找到 ssh，无法删除远程目录 {remote_root}", file=sys.stderr)
        return False
    base = _sftp_ssh_base(settings)
    base[0] = ssh
    root_q = shlex.quote(remote_root)
    marker_q = shlex.quote(f"{remote_root}/{MARKER_NAME}")
    command = (
        f"if [ -f {marker_q} ]; then rm -rf -- {root_q}; "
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
            [*base, command], timeout=DEFAULT_COMMAND_TIMEOUT, env=os.environ.copy()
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
    probe = _load_webdav_probe()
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


def _setup_webdav_root(
    runner: Runner,
    settings: WebDavSettings,
    remote_root: str,
) -> None:
    """确认父目录存在并创建全新的 WebDAV 隔离根目录与标记文件。"""
    probe = _load_webdav_probe()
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
        body_factory=lambda: b"nas-photosync-linux-smoke\n",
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


def _cleanup_webdav_root(settings: WebDavSettings, remote_root: str) -> bool:
    """确认标记后递归删除 WebDAV 隔离根目录。"""
    probe = _load_webdav_probe()
    try:
        client = _webdav_client(settings)
        marker_path = f"{remote_root}/{MARKER_NAME}"
        marker = client.request("GET", marker_path, read_mode="bytes")
        if marker.status != 200 or b"nas-photosync-linux-smoke" not in marker.body:
            print(
                f"清理失败：WebDAV 标记不存在或内容不符，拒绝删除 {remote_root}",
                file=sys.stderr,
            )
            return False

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


def _prepare_backend_env(
    *,
    name: str,
    root: Path,
    host_id: str,
    backend: str,
    sftp: SftpSettings | None,
    sftp_remote_root: str | None,
    webdav: WebDavSettings | None,
    webdav_remote_root: str | None,
) -> BackendEnv:
    """创建单个后端的隔离目录、配置与卡片夹具。"""
    base_dir = root / name
    base_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(base_dir, 0o700)
    cards_dir = base_dir / "cards"
    cards = _prepare_cards(cards_dir)
    photos_dir = base_dir / "photos" if backend == "local" else None
    ledger_dir = base_dir / "ledger" if backend == "local" else None
    if photos_dir is not None:
        photos_dir.mkdir(parents=True, exist_ok=True)
        ledger_dir.mkdir(parents=True, exist_ok=True)
    hook_log = base_dir / "hook-events.jsonl"
    hook_log.write_text("", encoding="utf-8")
    config_path = base_dir / "config" / "config.yaml"
    _write_backend_config(
        config_path=config_path,
        backend=backend,
        base_dir=base_dir,
        mount_point=cards["camera"],
        hook_log=hook_log,
        host_id=host_id,
        sftp=sftp,
        sftp_remote_root=sftp_remote_root,
        webdav=webdav,
        webdav_remote_root=webdav_remote_root,
    )
    remote_root = {
        "sftp": sftp_remote_root,
        "webdav": webdav_remote_root,
    }.get(backend)
    return BackendEnv(
        name=name,
        base_dir=base_dir,
        config_path=config_path,
        hook_log=hook_log,
        cards_dir=cards_dir,
        photos_dir=photos_dir,
        ledger_dir=ledger_dir,
        remote_root=remote_root,
    )


def _assert_clean_audit(output: str, expected_files: int) -> None:
    """检查 audit --hash 人类输出中的关键统计。"""
    expected_lines = (
        f"NAS files: {expected_files}",
        f"Ledger locations: {expected_files}",
        "Missing: 0",
        "Changed content: 0",
        "Unregistered: 0",
    )
    for line in expected_lines:
        if line not in output:
            raise SmokeError(
                f"audit --hash 输出缺少预期行: {line!r}; 实际输出: {output!r}"
            )


def _mutate_conflict_photo(camera_dir: Path) -> None:
    """保留文件名与修改时间，只改变一个媒体文件的内容以触发哈希后缀冲突。"""
    target = camera_dir / "DCIM" / "100NZ502" / "DSC_0001.JPG"
    info = target.stat()
    content = target.read_bytes() + b"conflict-content-v2\n"
    target.write_bytes(content)
    os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))


def _run_local_checks(runner: Runner, aux: BackendEnv) -> None:
    """执行全局命令、模板配置、反馈诊断与本地预览检查。"""
    cards = _prepare_cards(aux.cards_dir)
    config = aux.config_path

    template_config = runner.root / "template" / "config.yaml"
    runner.run_cli(
        "config init 模板生成",
        template_config,
        "config",
        "init",
        "--profile",
        "client-local",
    )
    runner.expect(template_config.is_file(), "config init 未生成配置文件")
    runner.expect(
        stat.S_IMODE(template_config.stat().st_mode) == 0o600,
        "config init 生成的配置文件权限不是 0600",
    )
    runner.run_cli(
        "未配置模板 doctor --offline 返回错误",
        template_config,
        "doctor",
        "--offline",
        "--json",
        expect=(1,),
        parse_json=True,
    )

    inspect_camera = runner.run_cli(
        "inspect 识别模拟相机卡",
        config,
        "inspect",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    camera_vol = inspect_camera["volumes"][0]
    runner.expect(
        camera_vol["balanced"]["is_camera"] is True,
        "模拟相机卡 balanced 识别失败",
    )
    runner.expect(
        camera_vol["manual"]["is_camera"] is True,
        "模拟相机卡 manual 识别失败",
    )
    runner.expect(
        camera_vol["balanced"]["media_total"] == 3,
        "模拟相机卡媒体数量不是 3",
    )

    inspect_empty = runner.run_cli(
        "inspect 识别空 DCF 卡",
        config,
        "inspect",
        str(cards["empty"]),
        "--json",
        parse_json=True,
    ).data
    empty_vol = inspect_empty["volumes"][0]
    runner.expect(
        empty_vol["manual"]["is_camera"] is True,
        "空 DCF 卡 manual 识别失败",
    )
    runner.expect(
        empty_vol["balanced"]["reason"] == "empty_dcf_card",
        "空 DCF 卡 balanced 原因不是 empty_dcf_card",
    )

    inspect_usb = runner.run_cli(
        "inspect 忽略普通 U 盘",
        config,
        "inspect",
        str(cards["usb"]),
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    usb_vol = inspect_usb["volumes"][0]
    runner.expect(
        usb_vol["balanced"]["is_camera"] is False,
        "普通 U 盘不应被识别为相机卡",
    )
    runner.expect(
        usb_vol["balanced"]["reason"] == "no_dcim",
        "普通 U 盘拒绝原因不是 no_dcim",
    )

    preview = runner.run_cli(
        "preview 离线预览模拟相机卡",
        config,
        "preview",
        "--mount-point",
        str(cards["camera"]),
        "--json",
        "--limit",
        "0",
        parse_json=True,
    ).data
    runner.expect(preview["status"] == "success", "preview 状态不是 success")
    runner.expect(preview["counts"]["total"] == 3, "preview 总数不是 3")
    runner.expect(preview["counts"]["candidate"] == 3, "preview 候选数不是 3")
    runner.expect(
        not (aux.base_dir / "state" / "cache.db").exists(),
        "preview 不应创建 SQLite 缓存数据库",
    )

    feedback = runner.run_cli(
        "feedback-test --check-only 诊断",
        config,
        "feedback-test",
        "--check-only",
        "--json",
        parse_json=True,
    ).data
    runner.expect(feedback["schema_version"] == 1, "feedback-test schema 版本异常")
    runner.expect(feedback["check_only"] is True, "feedback-test 未标记 check_only")
    runner.expect(feedback["exit_code"] == 0, "feedback-test JSON exit_code 非 0")

    watch_timeout = runner.run_cli(
        "watch 无相机卡超时返回 3",
        config,
        "watch",
        "--mount-point",
        str(cards["usb"]),
        "--timeout",
        "1",
        "--interval",
        "0.1",
        "--no-eject",
        expect=(3,),
    )
    del watch_timeout


def _run_backend_flow(
    runner: Runner,
    env: BackendEnv,
    cleanup_actions: list[CleanupAction],
    *,
    backend: str,
    sftp: SftpSettings | None,
    sftp_remote_root: str | None,
    webdav: WebDavSettings | None,
    webdav_remote_root: str | None,
) -> None:
    """执行单个后端的完整用户行为冒烟流程。"""
    cards = _prepare_cards(env.cards_dir)
    config = env.config_path
    runner.log(f"\n=== 后端 {backend} ===")
    if backend == "sftp":
        assert sftp is not None and sftp_remote_root is not None
        _setup_sftp_root(runner, sftp, sftp_remote_root)
        cleanup_actions.append(
            CleanupAction(
                name=f"sftp:{sftp_remote_root}",
                action=lambda: _cleanup_sftp_root(runner, sftp, sftp_remote_root),
            )
        )
    elif backend == "webdav":
        assert webdav is not None and webdav_remote_root is not None
        _setup_webdav_root(runner, webdav, webdav_remote_root)
        cleanup_actions.append(
            CleanupAction(
                name=f"webdav:{webdav_remote_root}",
                action=lambda: _cleanup_webdav_root(webdav, webdav_remote_root),
            )
        )

    doctor = runner.run_cli(
        f"{backend}: doctor 在线预检",
        config,
        "doctor",
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        doctor["status"] == "ok",
        f"{backend}: doctor 状态不是 ok: {doctor.get('status')}",
    )
    runner.expect(
        doctor["backend"] == backend,
        f"{backend}: doctor 报告后端不一致",
    )

    dry_run = runner.run_cli(
        f"{backend}: sync --dry-run 零写入预演",
        config,
        "sync",
        "--mount-point",
        str(cards["camera"]),
        "--dry-run",
        "--json",
        parse_json=True,
    ).data
    runner.expect(dry_run["exit_code"] == 0, f"{backend}: dry-run 退出码异常")
    runner.expect(dry_run["uploaded"] == 0, f"{backend}: dry-run 不应上传")
    runner.expect(dry_run["failed"] == 0, f"{backend}: dry-run 不应失败")

    sync_first = runner.run_cli(
        f"{backend}: 首次同步 3 张照片",
        config,
        "sync",
        "--mount-point",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(sync_first["status"] == "success", f"{backend}: 首次同步状态异常")
    runner.expect(sync_first["uploaded"] == 3, f"{backend}: 首次同步上传数不是 3")
    runner.expect(sync_first["failed"] == 0, f"{backend}: 首次同步存在失败")
    runner.expect(sync_first["verified"] == 3, f"{backend}: 首次同步哈希核验数不是 3")

    events = _hook_events(env.hook_log)
    runner.expect(
        "started" in events and "success" in events,
        f"{backend}: 外部钩子缺少 started/success 事件: {events}",
    )

    status = runner.run_cli(
        f"{backend}: status 统计",
        config,
        "status",
        "--json",
        parse_json=True,
    ).data
    runner.expect(status["status"] == "ok", f"{backend}: status 状态异常")
    runner.expect(
        status["counts"]["processed"] == 3,
        f"{backend}: status processed 不是 3",
    )
    runner.expect(
        status["counts"]["present"] == 3,
        f"{backend}: status present 不是 3",
    )

    verify_full = runner.run_cli(
        f"{backend}: verify-card 完整核验",
        config,
        "verify-card",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        verify_full["status"] == "safe",
        f"{backend}: verify-card 结论不是 safe: {verify_full.get('status')}",
    )
    runner.expect(
        verify_full["counts"]["backed_up"] == 3,
        f"{backend}: verify-card backed_up 不是 3",
    )

    verify_quick = runner.run_cli(
        f"{backend}: verify-card --quick 快速核验",
        config,
        "verify-card",
        str(cards["camera"]),
        "--quick",
        "--json",
        expect=(0, 1),
        parse_json=True,
    ).data
    # 合成卡没有块设备 UUID，清单不可靠时 --quick 必须安全降级为
    # incomplete 而不是给出虚假的 safe 结论。
    runner.expect(
        verify_quick["status"] in {"likely_safe", "safe", "incomplete"},
        f"{backend}: verify-card --quick 结论异常",
    )
    runner.expect(
        verify_quick["manifest"]["used"] is True,
        f"{backend}: verify-card --quick 未使用卡片清单",
    )

    verify_offline = runner.run_cli(
        f"{backend}: verify-card --offline 离线核验",
        config,
        "verify-card",
        str(cards["camera"]),
        "--offline",
        "--json",
        expect=(0, 1),
        parse_json=True,
    ).data
    runner.expect(
        verify_offline["status"] in {"likely_safe", "safe", "incomplete"},
        f"{backend}: verify-card --offline 结论异常",
    )
    runner.expect(
        verify_offline["remote_checked"] is False,
        f"{backend}: verify-card --offline 不应检查远端",
    )

    audit = runner.run_cli(
        f"{backend}: audit --hash 全量审计",
        config,
        "audit",
        "--hash",
    )
    _assert_clean_audit(audit.stdout, 3)

    reconcile = runner.run_cli(
        f"{backend}: reconcile 对账",
        config,
        "reconcile",
    )
    runner.expect(
        "Reconcile complete: 3 files found" in reconcile.stdout
        and "present=3" in reconcile.stdout
        and "missing=0" in reconcile.stdout,
        f"{backend}: reconcile 输出异常",
    )

    runner.run_cli(
        f"{backend}: ledger pull 拉取账本",
        config,
        "ledger",
        "pull",
    )
    export_path = env.base_dir / "ledger-export.jsonl"
    runner.run_cli(
        f"{backend}: ledger export 导出本地账本",
        config,
        "ledger",
        "export",
        "--out",
        str(export_path),
    )
    runner.expect(export_path.is_file(), f"{backend}: ledger export 未生成文件")
    runner.expect(export_path.stat().st_size > 0, f"{backend}: ledger export 为空")
    runner.expect(
        stat.S_IMODE(export_path.stat().st_mode) == 0o600,
        f"{backend}: ledger export 文件权限不是 0600",
    )

    runner.run_cli(
        f"{backend}: rebuild 从本地镜像重建缓存",
        config,
        "rebuild",
        expect=(0,),
    )
    status_rebuilt = runner.run_cli(
        f"{backend}: rebuild 后 status 检查",
        config,
        "status",
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        status_rebuilt["counts"]["processed"] == 3,
        f"{backend}: rebuild 后 processed 不是 3",
    )

    sync_second = runner.run_cli(
        f"{backend}: 二次同步快速跳过",
        config,
        "sync",
        "--mount-point",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        sync_second["uploaded"] == 0 and sync_second["failed"] == 0,
        f"{backend}: 二次同步不应上传或失败",
    )

    runner.run_cli(
        f"{backend}: watch 已有卡片单次同步",
        config,
        "watch",
        "--mount-point",
        str(cards["camera"]),
        "--no-eject",
        "--timeout",
        "5",
    )

    sync_full_hash = runner.run_cli(
        f"{backend}: sync --full-hash 全量哈希检查",
        config,
        "sync",
        "--mount-point",
        str(cards["camera"]),
        "--full-hash",
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        sync_full_hash["uploaded"] == 0 and sync_full_hash["failed"] == 0,
        f"{backend}: --full-hash 不应重新上传或失败",
    )

    sync_empty = runner.run_cli(
        f"{backend}: 空 DCF 卡同步无照片",
        config,
        "sync",
        "--mount-point",
        str(cards["empty"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        sync_empty["uploaded"] == 0 and sync_empty["failed"] == 0,
        f"{backend}: 空卡不应上传或失败",
    )

    usb_events_before = len(_hook_events(env.hook_log))
    sync_usb = runner.run_cli(
        f"{backend}: 普通 U 盘良性跳过",
        config,
        "sync",
        "--mount-point",
        str(cards["usb"]),
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    runner.expect(
        sync_usb["status"] == "not_camera_card"
        and sync_usb["uploaded"] == 0
        and sync_usb["failed"] == 0
        and sync_usb["exit_code"] == 1,
        f"{backend}: 普通 U 盘未按非相机卡处理: {sync_usb}",
    )
    runner.expect(
        len(_hook_events(env.hook_log)) == usb_events_before,
        f"{backend}: 普通 U 盘不应触发外部钩子",
    )

    sync_duplicate = runner.run_cli(
        f"{backend}: 重复内容去重",
        config,
        "sync",
        "--mount-point",
        str(cards["duplicate"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        sync_duplicate["uploaded"] == 0 and sync_duplicate["failed"] == 0,
        f"{backend}: 重复内容不应上传或失败",
    )

    _mutate_conflict_photo(cards["camera"])
    sync_conflict = runner.run_cli(
        f"{backend}: 同名不同内容冲突不覆盖",
        config,
        "sync",
        "--mount-point",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        sync_conflict["uploaded"] == 1 and sync_conflict["failed"] == 0,
        f"{backend}: 冲突同步应只上传 1 张且不失败",
    )

    audit_conflict = runner.run_cli(
        f"{backend}: 冲突后 audit --hash",
        config,
        "audit",
        "--hash",
    )
    _assert_clean_audit(audit_conflict.stdout, 4)

    status_conflict = runner.run_cli(
        f"{backend}: 冲突后 status 统计",
        config,
        "status",
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        status_conflict["counts"]["processed"] == 4
        and status_conflict["counts"]["present"] == 4,
        f"{backend}: 冲突后 processed/present 不是 4",
    )

    verify_conflict = runner.run_cli(
        f"{backend}: 冲突后 verify-card",
        config,
        "verify-card",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        verify_conflict["status"] == "safe",
        f"{backend}: 冲突后 verify-card 结论不是 safe",
    )

    # 标记当前后端流程完成，清理动作由 main 统一执行。


def _run_real_card_checks(
    runner: Runner,
    aux: BackendEnv,
    real_card: Path,
) -> None:
    """对真实 SD 卡执行只读识别、预览与在线 dry-run。"""
    config = aux.config_path
    inspect_real = runner.run_cli(
        "真实卡 inspect 识别",
        config,
        "inspect",
        str(real_card),
        "--json",
        parse_json=True,
    ).data
    volume = inspect_real["volumes"][0]
    runner.expect(
        volume["balanced"]["is_camera"] is True,
        "真实卡 balanced 识别失败",
    )
    runner.expect(
        volume["balanced"]["media_total"] > 0,
        "真实卡未发现媒体文件",
    )
    preview_real = runner.run_cli(
        "真实卡 preview 离线预览",
        config,
        "preview",
        "--mount-point",
        str(real_card),
        "--json",
        "--limit",
        "0",
        parse_json=True,
    ).data
    runner.expect(
        preview_real["status"] == "success",
        "真实卡 preview 状态不是 success",
    )
    runner.expect(
        preview_real["counts"]["total"] > 0,
        "真实卡 preview 总数为 0",
    )
    dry_real = runner.run_cli(
        "真实卡 sync --dry-run 只读预演",
        config,
        "sync",
        "--mount-point",
        str(real_card),
        "--dry-run",
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        dry_real["status"] == "success"
        and dry_real["uploaded"] == 0
        and dry_real["failed"] == 0,
        "真实卡 dry-run 结果异常",
    )


def _build_parser() -> argparse.ArgumentParser:
    """构造命令行解析器。"""
    parser = argparse.ArgumentParser(
        description=(
            "在隔离目录中运行 NAS PhotoSync Linux 功能冒烟测试；"
            "默认只测试 local 后端且不访问真实 NAS/真实 SD 卡。"
        )
    )
    parser.add_argument(
        "--test-root",
        default=None,
        help="测试根目录（默认自动创建临时目录；已存在时必须为空）",
    )
    parser.add_argument(
        "--backends",
        default="local",
        help="逗号分隔的后端列表：local,sftp,webdav（默认 local）",
    )
    parser.add_argument(
        "--real-card",
        default=None,
        help="可选的真实 SD 卡挂载点，只执行 inspect/preview/dry-run 只读检查",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="结束后保留本地测试根目录与已创建的远程隔离根目录",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="输出每个子命令的完整 stdout/stderr",
    )
    parser.add_argument(
        "--command-timeout",
        type=float,
        default=DEFAULT_COMMAND_TIMEOUT,
        help=f"单条命令超时秒数（默认 {DEFAULT_COMMAND_TIMEOUT:g}）",
    )

    sftp = parser.add_argument_group("SFTP 后端")
    sftp.add_argument(
        "--sftp-config", default=None, help="只读读取 destination.sftp 的现有配置"
    )
    sftp.add_argument("--sftp-host", default=None)
    sftp.add_argument("--sftp-port", type=int, default=None)
    sftp.add_argument("--sftp-user", default=None)
    sftp.add_argument("--sftp-key", default=None)
    sftp.add_argument("--sftp-known-hosts", default=None)
    sftp.add_argument(
        "--sftp-remote-root",
        default=None,
        help="NAS 上的全新隔离根目录（必须包含 smoke，父目录需存在）",
    )

    webdav = parser.add_argument_group("WebDAV 后端")
    webdav.add_argument(
        "--webdav-config", default=None, help="只读读取 destination.webdav 的现有配置"
    )
    webdav.add_argument("--webdav-url", default=None)
    webdav.add_argument("--webdav-user", default=None)
    webdav.add_argument("--webdav-password-file", default=None)
    webdav.add_argument("--webdav-ca-file", default=None)
    webdav.add_argument("--webdav-server-name", default=None)
    webdav.add_argument(
        "--webdav-remote-root",
        default=None,
        help="WebDAV 逻辑根目录（必须包含 smoke，父目录需存在）",
    )
    return parser


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析参数并校验后端列表与超时。"""
    args = _build_parser().parse_args(argv)
    backends = [part.strip() for part in args.backends.split(",") if part.strip()]
    if not backends:
        raise SmokeError("--backends 不能为空")
    seen: list[str] = []
    for backend in backends:
        if backend not in {"local", "sftp", "webdav"}:
            raise SmokeError(f"不支持的后端: {backend}")
        if backend not in seen:
            seen.append(backend)
    args.backends = seen
    if args.command_timeout <= 0:
        raise SmokeError("--command-timeout 必须大于 0")
    if args.real_card is not None:
        real_card = Path(args.real_card).expanduser()
        if not real_card.is_dir():
            raise SmokeError(f"--real-card 目录不存在: {real_card}")
        args.real_card = real_card
    return args


def main(argv: list[str] | None = None) -> int:
    """执行 Linux 功能冒烟测试并返回退出码。"""
    _configure_stdio()
    try:
        args = _parse_args(argv)
    except SmokeError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    if sys.platform != "linux":
        print("错误: 本脚本仅支持 Linux", file=sys.stderr)
        return 2

    try:
        sftp_settings = _resolve_sftp_settings(args)
        webdav_settings = _resolve_webdav_settings(args)
        sftp_remote_root = (
            _validate_remote_root(args.sftp_remote_root, "--sftp-remote-root")
            if sftp_settings is not None
            else None
        )
        webdav_remote_root = (
            _validate_remote_root(args.webdav_remote_root, "--webdav-remote-root")
            if webdav_settings is not None
            else None
        )
        root = _prepare_test_root(args.test_root)
    except (SmokeError, OSError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2

    cleanup_actions: list[CleanupAction] = []
    runner: Runner | None = None
    exit_code = 0
    started_at = time.monotonic()
    try:
        cli_command = _detect_cli_command()
        runner = Runner(
            root=root,
            cli_command=cli_command,
            verbose=args.verbose,
            command_timeout=args.command_timeout,
        )
        runner.log("NAS PhotoSync Linux 功能冒烟测试")
        runner.log(f"时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
        runner.log(
            f"环境: Linux {platform.release()}, Python {platform.python_version()}"
        )
        runner.log(f"项目目录: {REPO_ROOT}")
        runner.log(f"测试根目录: {root}")
        runner.log(f"后端: {', '.join(args.backends)}")

        aux = _prepare_backend_env(
            name="aux-local",
            root=root,
            host_id="smoke-aux-local",
            backend="local",
            sftp=None,
            sftp_remote_root=None,
            webdav=None,
            webdav_remote_root=None,
        )
        _run_local_checks(runner, aux)

        envs: list[BackendEnv] = []
        for backend in args.backends:
            env = _prepare_backend_env(
                name=backend,
                root=root,
                host_id=f"smoke-{backend}",
                backend=backend,
                sftp=sftp_settings,
                sftp_remote_root=sftp_remote_root,
                webdav=webdav_settings,
                webdav_remote_root=webdav_remote_root,
            )
            envs.append(env)
            _run_backend_flow(
                runner,
                env,
                cleanup_actions,
                backend=backend,
                sftp=sftp_settings,
                sftp_remote_root=sftp_remote_root,
                webdav=webdav_settings,
                webdav_remote_root=webdav_remote_root,
            )

        if args.real_card is not None:
            _run_real_card_checks(runner, aux, args.real_card)

        runner.log(
            f"\n全部步骤通过：{runner.passed} 项检查，耗时 "
            f"{time.monotonic() - started_at:.1f}s"
        )
    except SmokeError as exc:
        exit_code = 1
        if runner is not None:
            runner.log(f"\n冒烟失败：{exc}")
        else:
            print(f"冒烟失败：{exc}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 - 脚本边界统一报告
        exit_code = 1
        if runner is not None:
            runner.log(f"\n冒烟异常：{type(exc).__name__}: {exc}")
        else:
            print(f"冒烟异常：{type(exc).__name__}: {exc}", file=sys.stderr)
    finally:
        cleanup_failed = False
        if args.keep:
            if runner is not None:
                runner.log(f"按 --keep 保留测试根目录: {root}")
        else:
            for action in reversed(cleanup_actions):
                try:
                    ok = action.action()
                except Exception as exc:  # noqa: BLE001 - 清理失败不影响其他清理
                    print(f"清理失败：{action.name}: {exc}", file=sys.stderr)
                    ok = False
                if not ok:
                    cleanup_failed = True
            marker = root / MARKER_NAME
            if marker.is_file() and not cleanup_failed:
                shutil.rmtree(root, ignore_errors=True)
            elif not cleanup_failed:
                print(
                    f"清理失败：本地测试根目录标记缺失，拒绝删除 {root}",
                    file=sys.stderr,
                )
                cleanup_failed = True
        if cleanup_failed:
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
