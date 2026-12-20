"""
配置必填项校验与向导字段校验

集中定义交互式配置向导使用的单字段校验规则，以及运行时对必填字段是否
已配置的检查，避免向导、doctor 与运行预检各自维护一套不一致的规则。
"""

from __future__ import annotations

import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from nas_photosync.core.filenames import contains_control_character

# 旧版模板写入的占位符；读取旧配置时视为“尚未配置”
LEGACY_PLACEHOLDERS: frozenset[str] = frozenset(
    {
        "YOUR_NAS_HOST",
        "YOUR_NAS_USER",
        "https://YOUR_NAS_HOST:5006",
    }
)

# 交互向导支持的目标后端
WIZARD_BACKENDS: tuple[str, ...] = ("sftp", "local", "webdav")


@dataclass(frozen=True)
class MissingField:
    """一条未配置的必填字段"""

    key: str
    message: str


def _is_placeholder(value: str) -> bool:
    """
    判断值是否为旧版模板里的占位符

    Args:
        value: 已去除首尾空白的配置值

    Returns:
        ``True`` 表示是占位符，应视为未配置
    """
    if value in LEGACY_PLACEHOLDERS:
        return True
    return "YOUR_NAS_HOST" in value or "YOUR_NAS_USER" in value


def raw_string(mapping: dict[str, Any], key: str) -> str:
    """
    读取字典中的字符串字段并去除首尾空白

    Args:
        mapping: 配置字典
        key: 字段名

    Returns:
        去除首尾空白后的字符串；缺失或非字符串返回空字符串
    """
    value = mapping.get(key, "")
    return value.strip() if isinstance(value, str) else ""


def _configured(mapping: dict[str, Any], key: str) -> bool:
    """
    判断字段是否已配置且不是 legacy 占位符

    Args:
        mapping: 配置字典
        key: 字段名

    Returns:
        ``True`` 表示字段非空且不是占位符
    """
    if key not in mapping:
        return False
    value = mapping[key]
    if isinstance(value, str):
        text = value.strip()
        return bool(text) and not _is_placeholder(text)
    # 非字符串类型交给后端配置校验报告类型错误，不视为“未配置”
    return value is not None


def missing_required_fields(config: Any) -> list[MissingField]:
    """
    返回配置中缺失的必填字段

    按当前目标后端检查；仅检查真正需要用户提供的字段，不检查有真实
    默认值的字段。

    Args:
        config: :class:`Config` 或兼容对象

    Returns:
        未配置必填字段列表
    """
    backend = config.destination_backend
    destination = config.destination
    sftp = destination.get("sftp", {})
    local = destination.get("local", {})
    webdav = destination.get("webdav", {})
    if not isinstance(sftp, dict):
        sftp = {}
    if not isinstance(local, dict):
        local = {}
    if not isinstance(webdav, dict):
        webdav = {}

    missing: list[MissingField] = []

    def require(mapping: dict[str, Any], key: str, dotted: str) -> None:
        """记录缺失的必填字段"""
        if not _configured(mapping, key):
            missing.append(
                MissingField(
                    dotted,
                    f"{dotted} is not configured; run "
                    "`nasphotosync config init --interactive`",
                )
            )

    if backend == "sftp":
        require(sftp, "host", "destination.sftp.host")
        require(sftp, "username", "destination.sftp.username")
        require(sftp, "key_path", "destination.sftp.key_path")
        require(destination, "photos_root", "destination.photos_root")
        require(destination, "ledger_root", "destination.ledger_root")
    elif backend == "local":
        if not _configured(local, "photos_dir") and not _configured(
            destination, "photos_root"
        ):
            missing.append(
                MissingField(
                    "destination.local.photos_dir",
                    "destination.local.photos_dir is not configured; run "
                    "`nasphotosync config init --interactive`",
                )
            )
        if not _configured(local, "ledger_dir") and not _configured(
            destination, "ledger_root"
        ):
            missing.append(
                MissingField(
                    "destination.local.ledger_dir",
                    "destination.local.ledger_dir is not configured; run "
                    "`nasphotosync config init --interactive`",
                )
            )
    elif backend == "webdav":
        require(webdav, "url", "destination.webdav.url")
        require(webdav, "username", "destination.webdav.username")
        require(webdav, "password_file", "destination.webdav.password_file")
        require(destination, "photos_root", "destination.photos_root")
        require(destination, "ledger_root", "destination.ledger_root")
    return missing


def _check_ssh_field(value: str, label: str, forbidden: str) -> str:
    """
    校验 SSH 主机或用户名字段

    Args:
        value: 用户输入
        label: 字段名，用于错误信息
        forbidden: 额外拒绝的字符集合

    Returns:
        去除首尾空白后的合法值

    Raises:
        ValueError: 字段为空、以 ``-`` 开头或包含非法字符
    """
    text = value.strip()
    if not text or _is_placeholder(text):
        raise ValueError(f"{label} is required")
    if text.startswith("-"):
        raise ValueError(f"{label} must not start with '-'")
    if contains_control_character(text) or any(char.isspace() for char in text):
        raise ValueError(f"{label} must not contain whitespace or control characters")
    for char in forbidden:
        if char in text:
            raise ValueError(f"{label} contains forbidden character {char!r}")
    return text


def validate_sftp_host(value: str) -> str:
    """
    校验 SFTP 主机名或 IP

    Args:
        value: 用户输入

    Returns:
        合法主机名

    Raises:
        ValueError: 校验失败
    """
    return _check_ssh_field(value, "destination.sftp.host", "/\\@")


def validate_sftp_username(value: str) -> str:
    """
    校验 SFTP 用户名

    Args:
        value: 用户输入

    Returns:
        合法用户名

    Raises:
        ValueError: 校验失败
    """
    return _check_ssh_field(value, "destination.sftp.username", "/\\@:")


def validate_webdav_username(value: str) -> str:
    """
    校验 WebDAV 用户名

    Args:
        value: 用户输入

    Returns:
        去除首尾空白后的用户名

    Raises:
        ValueError: 为空或包含控制字符
    """
    text = value.strip()
    if not text:
        raise ValueError("destination.webdav.username is required")
    if contains_control_character(text):
        raise ValueError(
            "destination.webdav.username must not contain control characters"
        )
    return text


def validate_remote_path(value: str, label: str) -> str:
    """
    校验远端绝对逻辑路径

    Args:
        value: 用户输入
        label: 字段名，用于错误信息

    Returns:
        去除首尾空白后的绝对路径

    Raises:
        ValueError: 为空、不是绝对路径或包含非法字符
    """
    text = value.strip()
    if not text:
        raise ValueError(f"{label} is required")
    if not text.startswith("/"):
        raise ValueError(f"{label} must be an absolute POSIX path starting with '/'")
    if contains_control_character(text):
        raise ValueError(f"{label} must not contain control characters")
    return text


def validate_local_directory(value: str, label: str) -> str:
    """
    校验本地照片/账本目录

    要求展开 ``~`` 后为绝对路径，且最近存在的祖先目录可写；目录本身
    可以尚不存在，由同步流程创建。

    Args:
        value: 用户输入
        label: 字段名，用于错误信息

    Returns:
        展开后的绝对路径字符串

    Raises:
        ValueError: 为空、非绝对路径、含控制字符或不可写
    """
    text = value.strip()
    if not text:
        raise ValueError(f"{label} is required")
    if contains_control_character(text):
        raise ValueError(f"{label} must not contain control characters")
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ValueError(f"{label} must be an absolute path")
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    if not probe.exists():
        raise ValueError(f"{label} has no existing parent directory")
    if not os.access(probe, os.W_OK):
        raise ValueError(f"{label} is not writable: {probe}")
    return str(path)


def validate_timezone(value: str) -> str:
    """
    校验 IANA 时区名

    Args:
        value: 用户输入

    Returns:
        合法的 IANA 时区名

    Raises:
        ValueError: 时区名为空或不合法
    """
    text = value.strip()
    if not text:
        raise ValueError("timezone is required")
    try:
        ZoneInfo(text)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(
            f"timezone must be a valid IANA time zone name, for example "
            f"Asia/Shanghai: {text!r}"
        ) from exc
    return text


def validate_sftp_key_path(value: str) -> str:
    """
    校验 SSH 私钥路径

    Args:
        value: 用户输入

    Returns:
        去除首尾空白后的原始路径（保留 ``~`` 写法）

    Raises:
        ValueError: 路径为空、不存在、不是普通文件、不可读或 POSIX 权限过宽
    """
    text = value.strip()
    if not text:
        raise ValueError("destination.sftp.key_path is required")
    if contains_control_character(text):
        raise ValueError(
            "destination.sftp.key_path must not contain control characters"
        )
    path = Path(text).expanduser()
    try:
        info = path.stat()
    except OSError as exc:
        raise ValueError(
            f"SSH private key does not exist or is unreadable: {path}"
        ) from exc
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"SSH private key is not a regular file: {path}")
    if not os.access(path, os.R_OK):
        raise ValueError(f"SSH private key is not readable: {path}")
    if sys.platform != "win32" and stat.S_IMODE(info.st_mode) & 0o077:
        mode_text = oct(stat.S_IMODE(info.st_mode))
        raise ValueError(
            f"SSH private key permissions are too open ({mode_text}); "
            f"run chmod 600 {path}"
        )
    return text


def validate_webdav_url(value: str, *, allow_insecure_http: bool) -> str:
    """
    校验并规范化 WebDAV URL

    Args:
        value: 用户输入
        allow_insecure_http: 是否允许明文 HTTP

    Returns:
        规范化后的 URL

    Raises:
        ValueError: URL 不合法或协议不被允许
    """
    from nas_photosync.target.webdav import normalize_webdav_url

    return normalize_webdav_url(value, allow_insecure_http=allow_insecure_http)


def validate_webdav_password_file(value: str) -> str:
    """
    校验用户自行准备的 WebDAV 密码文件

    只做文件类型、权限与内容格式校验，不保存或回显文件中的密码内容。

    Args:
        value: 用户输入

    Returns:
        去除首尾空白后的密码文件路径

    Raises:
        ValueError: 路径为空、文件缺失、权限过宽、属主不符或内容格式非法
    """
    from nas_photosync.target.webdav import load_password_file

    text = value.strip()
    if not text:
        raise ValueError("destination.webdav.password_file is required")
    load_password_file(text)
    return text
