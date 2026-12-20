"""
交互式配置向导

实现 ``nasphotosync config init --interactive`` 的字段询问、校验、已有配置
预填、变更摘要、只读连通性探测与原子保存。模块不直接绑定终端，通过注入的
输入/输出函数便于测试。
"""

from __future__ import annotations

import builtins
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from nas_photosync.app.config import (
    LEGACY_ONLY_CONFIG_KEYS,
    Config,
    deprecated_config_keys,
)
from nas_photosync.app.config_validation import (
    WIZARD_BACKENDS,
    missing_required_fields,
    validate_local_directory,
    validate_remote_path,
    validate_sftp_host,
    validate_sftp_key_path,
    validate_sftp_username,
    validate_timezone,
    validate_webdav_password_file,
    validate_webdav_url,
    validate_webdav_username,
)
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.fsutil import atomic_write_bytes
from nas_photosync.core.i18n import tr
from nas_photosync.platforms.timezone import detect_local_timezone

InputFn = Callable[[str], str]
OutputFn = Callable[[str], None]

# 向导负责的字段路径（用于编辑模式变更摘要）
_SFTP_KEYS = (
    "destination.sftp.host",
    "destination.sftp.username",
    "destination.sftp.key_path",
    "destination.photos_root",
    "destination.ledger_root",
)
_LOCAL_KEYS = (
    "destination.local.photos_dir",
    "destination.local.ledger_dir",
)
_WEBDAV_KEYS = (
    "destination.webdav.url",
    "destination.webdav.username",
    "destination.webdav.password_file",
    "destination.photos_root",
    "destination.ledger_root",
)
_COMMON_KEYS = ("destination.backend", "timezone")


def _dict_get(mapping: dict[str, Any], dotted: str) -> Any:
    """
    按点号路径读取配置值

    Args:
        mapping: 配置字典
        dotted: 点号路径

    Returns:
        配置值；缺失时返回 ``None``
    """
    value: Any = mapping
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def _dict_set(mapping: dict[str, Any], dotted: str, value: Any) -> None:
    """
    按点号路径写入配置值，自动创建中间字典与缺失的顶层分组

    Args:
        mapping: 配置字典
        dotted: 点号路径
        value: 待写入的值
    """
    parts = dotted.split(".")
    current = mapping
    for part in parts[:-1]:
        child = current.get(part)
        if not isinstance(child, dict):
            child = {}
            current[part] = child
        current = child
    current[parts[-1]] = value


def _is_usable(value: Any) -> bool:
    """
    判断旧值是否可作为预填值

    Args:
        value: 配置中的原始值

    Returns:
        ``True`` 表示非空且不是旧模板占位符
    """
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text:
        return False
    if text in {"YOUR_NAS_HOST", "YOUR_NAS_USER", "https://YOUR_NAS_HOST:5006"}:
        return False
    return "YOUR_NAS_HOST" not in text and "YOUR_NAS_USER" not in text


def _old_value(config: Config, dotted: str) -> str | None:
    """
    读取配置中的旧值，用于显示和回车保持

    Args:
        config: 配置对象
        dotted: 点号路径

    Returns:
        可用的旧值；未配置或为占位符时返回 ``None``
    """
    if dotted in {"destination.photos_root", "destination.ledger_root"}:
        # 本地后端可能只填了 local.* 目录，回退到对应全局键
        if config.destination_backend == "local":
            local_key = (
                "photos_dir" if dotted == "destination.photos_root" else "ledger_dir"
            )
            local = config.destination.get("local", {})
            if isinstance(local, dict):
                local_value = local.get(local_key)
                if _is_usable(local_value):
                    return str(local_value).strip()
    value = _dict_get(config._config, dotted)
    return str(value).strip() if _is_usable(value) else None


def _write_output(output_fn: OutputFn, message: str) -> None:
    """
    输出一行提示

    Args:
        output_fn: 输出函数
        message: 已翻译的提示文本
    """
    output_fn(message)


def _ask_text(
    output_fn: OutputFn,
    input_fn: InputFn,
    *,
    title: str,
    description: str,
    current: str | None,
    example: str | None,
    validator: Callable[[str], str],
) -> str:
    """
    询问一个文本字段，直到校验通过

    Args:
        output_fn: 输出函数
        input_fn: 输入函数
        title: 字段标题
        description: 字段说明
        current: 当前值或默认值；没有时为空
        example: 示例值，仅用于显示
        validator: 单字段校验函数

    Returns:
        校验通过后的值
    """
    while True:
        _write_output(output_fn, title)
        _write_output(output_fn, f"  {description}")
        if example:
            _write_output(output_fn, f"  {tr('Example: %(value)s', value=example)}")
        if current is not None:
            prompt = tr("Current value: %(value)s (press Enter to keep)", value=current)
            _write_output(output_fn, f"  {prompt}")
        else:
            _write_output(
                output_fn,
                f"  {tr('Required: enter a value')}",
            )
        try:
            raw = input_fn("> ")
        except EOFError:
            raise KeyboardInterrupt from None
        text = raw.strip()
        if not text:
            if current is None:
                _write_output(output_fn, f"  {tr('This field is required')}")
                continue
            text = current
        try:
            return validator(text)
        except ValueError as exc:
            _write_output(
                output_fn, f"  {tr('Invalid value: %(error)s', error=str(exc))}"
            )


def _ask_choice(
    output_fn: OutputFn,
    input_fn: InputFn,
    *,
    title: str,
    options: tuple[tuple[str, str], ...],
    current: str | None,
) -> str:
    """
    询问单选字段，回车保持当前值或第一项

    Args:
        output_fn: 输出函数
        input_fn: 输入函数
        title: 问题标题
        options: ``(值, 说明)`` 列表
        current: 当前值

    Returns:
        选中的值
    """
    values = [value for value, _ in options]
    default = current if current in values else values[0]
    _write_output(output_fn, title)
    for index, (value, label) in enumerate(options, start=1):
        _write_output(output_fn, f"  [{index}] {label} ({value})")
    default_index = values.index(default) + 1
    prompt = tr(
        "Current value: [%(index)d] %(value)s (press Enter to keep)",
        index=default_index,
        value=default,
    )
    _write_output(output_fn, f"  {prompt}")
    while True:
        try:
            raw = input_fn("> ").strip()
        except EOFError:
            raise KeyboardInterrupt from None
        if not raw:
            return default
        if raw in values:
            return raw
        if raw.isdigit():
            index = int(raw)
            if 1 <= index <= len(values):
                return values[index - 1]
        _write_output(
            output_fn, f"  {tr('Invalid choice; enter a number from the list')}"
        )


def _ask_confirm(output_fn: OutputFn, input_fn: InputFn, title: str) -> bool:
    """
    询问确认，默认是

    Args:
        output_fn: 输出函数
        input_fn: 输入函数
        title: 问题文本

    Returns:
        用户是否确认
    """
    while True:
        try:
            raw = input_fn(f"{title} [Y/n] ").strip().lower()
        except EOFError:
            raise KeyboardInterrupt from None
        if raw in {"", "y", "yes"}:
            return True
        if raw in {"n", "no"}:
            return False
        _write_output(output_fn, tr("Please answer y or n"))


def _probe_target(config: Config) -> tuple[bool, str]:
    """
    对候选配置执行只读目标连通性探测

    只调用后端现有的 ``test_connection()``（SSH echo test 或 WebDAV
    PROPFIND Depth: 0），不创建目录、不上传文件。local 后端没有网络环节，
    直接返回成功。

    Args:
        config: 候选配置

    Returns:
        ``(是否连通, 失败原因摘要)``
    """
    if config.destination_backend == "local":
        return True, ""
    from nas_photosync.app.runtime import build_backend

    backend_obj: Any = None
    try:
        backend_obj = build_backend(config)
        reachable = bool(backend_obj.test_connection())
        if reachable:
            return True, ""
        reason = getattr(backend_obj, "last_connection_error", None)
        return False, reason if isinstance(reason, str) and reason else "unreachable"
    except Exception as exc:  # noqa: BLE001 - 探测失败不应让向导崩溃
        return False, str(exc)
    finally:
        close_backend = getattr(backend_obj, "close", None)
        if callable(close_backend):
            try:
                close_backend()
            except Exception:  # noqa: BLE001 - 清理失败不影响向导结果
                pass


def _load_existing(config_path: Path) -> tuple[Config, bool, bool]:
    """
    读取已有配置或构造默认配置，不写入磁盘

    Args:
        config_path: 配置文件路径

    Returns:
        ``(配置对象, 是否已有配置, 是否需要写回旧版迁移格式)``

    Raises:
        ValueError: 已有文件不是合法 YAML 映射
    """
    if not config_path.exists():
        return Config(str(config_path), create_if_missing=False), False, False
    with open(config_path, encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle)
    if not isinstance(loaded, dict):
        raise ValueError("configuration file is not a YAML mapping")
    legacy = (
        bool(LEGACY_ONLY_CONFIG_KEYS.intersection(loaded))
        or loaded.get("config_version") != 2
        or bool(deprecated_config_keys(loaded))
    )
    return Config(str(config_path), create_if_missing=False), True, legacy


def _prompt_backend_fields(
    config: Config,
    backend: str,
    output_fn: OutputFn,
    input_fn: InputFn,
) -> None:
    """
    询问指定后端的必填字段并写入配置对象

    Args:
        config: 待修改的配置对象
        backend: 目标后端
        output_fn: 输出函数
        input_fn: 输入函数
    """
    destination = config._config.setdefault("destination", {})
    if backend == "sftp":
        sftp = destination.setdefault("sftp", {})
        sftp["host"] = _ask_text(
            output_fn,
            input_fn,
            title=tr("NAS host name or IP address"),
            description=tr("The host name or IP of your NAS on the local network."),
            current=_old_value(config, "destination.sftp.host"),
            example="192.168.1.10",
            validator=validate_sftp_host,
        )
        sftp["username"] = _ask_text(
            output_fn,
            input_fn,
            title=tr("NAS SSH username"),
            description=tr("The NAS user that owns or can write the photo directory."),
            current=_old_value(config, "destination.sftp.username"),
            example="photos",
            validator=validate_sftp_username,
        )
        sftp["key_path"] = _ask_text(
            output_fn,
            input_fn,
            title=tr("SSH private key file"),
            description=tr(
                "Private key used to log in to the NAS; permissions must be "
                "0600 on POSIX."
            ),
            current=_old_value(config, "destination.sftp.key_path")
            or "~/.ssh/id_ed25519",
            example="~/.ssh/id_ed25519",
            validator=validate_sftp_key_path,
        )
        destination["photos_root"] = _ask_text(
            output_fn,
            input_fn,
            title=tr("NAS photo directory"),
            description=tr(
                "Absolute directory on the NAS where photos and videos are stored."
            ),
            current=_old_value(config, "destination.photos_root"),
            example="/volume1/Photos",
            validator=lambda value: validate_remote_path(
                value, "destination.photos_root"
            ),
        )
        destination["ledger_root"] = _ask_text(
            output_fn,
            input_fn,
            title=tr("NAS ledger directory"),
            description=tr(
                "Absolute directory on the NAS for the append-only ledger; keep "
                "it outside the photo directory."
            ),
            current=_old_value(config, "destination.ledger_root"),
            example="/volume1/.nas-photosync/ledger",
            validator=lambda value: validate_remote_path(
                value, "destination.ledger_root"
            ),
        )
    elif backend == "local":
        local = destination.setdefault("local", {})
        photos_dir = _ask_text(
            output_fn,
            input_fn,
            title=tr("Local photo directory"),
            description=tr(
                "Absolute local path (or mounted NAS folder) where photos are stored."
            ),
            current=_old_value(config, "destination.photos_root"),
            example="/mnt/nas/Photos",
            validator=lambda value: validate_local_directory(
                value, "destination.local.photos_dir"
            ),
        )
        local["photos_dir"] = photos_dir
        ledger_dir = _ask_text(
            output_fn,
            input_fn,
            title=tr("Local ledger directory"),
            description=tr(
                "Absolute local path for the ledger; keep it outside the photo "
                "directory."
            ),
            current=_old_value(config, "destination.ledger_root"),
            example="/mnt/nas/.nas-photosync/ledger",
            validator=lambda value: validate_local_directory(
                value, "destination.local.ledger_dir"
            ),
        )
        local["ledger_dir"] = ledger_dir
    else:
        webdav = destination.setdefault("webdav", {})
        allow_http = bool(config.webdav_allow_insecure_http)
        webdav["url"] = _ask_text(
            output_fn,
            input_fn,
            title=tr("WebDAV URL"),
            description=tr(
                "WebDAV root URL; use https:// unless you explicitly enabled "
                "insecure HTTP in your config."
            ),
            current=_old_value(config, "destination.webdav.url"),
            example="https://192.168.1.10:5006",
            validator=lambda value: validate_webdav_url(
                value, allow_insecure_http=allow_http
            ),
        )
        webdav["username"] = _ask_text(
            output_fn,
            input_fn,
            title=tr("WebDAV username"),
            description=tr("Username for WebDAV authentication."),
            current=_old_value(config, "destination.webdav.username"),
            example="your-nas-user",
            validator=validate_webdav_username,
        )
        webdav["password_file"] = _ask_text(
            output_fn,
            input_fn,
            title=tr("WebDAV password file"),
            description=tr(
                "Path to a password file you created yourself (single line, "
                "chmod 600 on POSIX). For your privacy and security, this wizard "
                "never asks for or writes your password."
            ),
            current=_old_value(config, "destination.webdav.password_file"),
            example="~/.config/nas-photosync/webdav.pass",
            validator=validate_webdav_password_file,
        )
        destination["photos_root"] = _ask_text(
            output_fn,
            input_fn,
            title=tr("WebDAV photo directory"),
            description=tr(
                "Logical absolute directory under the WebDAV URL for photos."
            ),
            current=_old_value(config, "destination.photos_root") or "/Photos",
            example="/Photos",
            validator=lambda value: validate_remote_path(
                value, "destination.photos_root"
            ),
        )
        destination["ledger_root"] = _ask_text(
            output_fn,
            input_fn,
            title=tr("WebDAV ledger directory"),
            description=tr(
                "Logical absolute directory under the WebDAV URL for the ledger."
            ),
            current=_old_value(config, "destination.ledger_root")
            or "/.nas-photosync/ledger",
            example="/.nas-photosync/ledger",
            validator=lambda value: validate_remote_path(
                value, "destination.ledger_root"
            ),
        )


def _format_change(value: Any) -> str:
    """
    格式化变更摘要中的字段值

    Args:
        value: 配置值

    Returns:
        可读字符串
    """
    if value is None or value == "":
        return tr("(not set)")
    return escape_control_characters(str(value))


def run_config_wizard(
    config_path: Path,
    *,
    profile: str | None = None,
    input_fn: InputFn | None = None,
    output_fn: OutputFn | None = None,
) -> int:
    """
    运行交互式配置向导

    Args:
        config_path: 配置文件路径
        profile: 可选预选后端；``nas-docker`` 不支持交互向导
        input_fn: 输入函数，默认使用 ``input``
        output_fn: 输出函数，默认使用 ``print``

    Returns:
        退出码：0 保存成功或无需修改；1 用户取消或保存被拒绝；2 错误
    """
    ask = input_fn or builtins.input
    emit = output_fn or print

    # CLI 的 --profile 使用 client-sftp / client-local / client-webdav 模板名；
    # 同时接受直接的后端名，便于内部调用与测试。
    profile_to_backend = {
        "client-sftp": "sftp",
        "client-local": "local",
        "client-webdav": "webdav",
    }
    requested_profile = profile
    if profile in profile_to_backend:
        profile = profile_to_backend[profile]
    if requested_profile is not None and (profile not in WIZARD_BACKENDS):
        emit(
            tr(
                "Profile %(profile)s cannot be used with --interactive: Docker "
                "configurations are mounted read-only; generate a template on the "
                "NAS host with config init --profile nas-docker.",
                profile=escape_control_characters(str(requested_profile)),
            )
        )
        return 2

    try:
        config, existed, legacy = _load_existing(config_path)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        emit(
            tr(
                "Error: cannot read configuration %(path)s: %(error)s",
                path=escape_control_characters(str(config_path)),
                error=escape_control_characters(str(exc)),
            )
        )
        return 2

    display_path = escape_control_characters(str(config_path))
    if existed:
        emit(
            tr(
                "Editing existing configuration: %(path)s (only wizard fields "
                "are changed)",
                path=display_path,
            )
        )
        if legacy:
            emit(
                tr(
                    "Warning: legacy or deprecated configuration keys detected; "
                    "a .bak backup will be created before saving."
                )
            )
    else:
        emit(tr("No configuration found; creating: %(path)s", path=display_path))

    before = {
        key: _dict_get(config._config, key)
        for key in (*_COMMON_KEYS, *_SFTP_KEYS, *_LOCAL_KEYS, *_WEBDAV_KEYS)
    }
    before_timezone = config._config.get("timezone")

    # 为候选配置构建独立副本，避免中断时污染已加载配置
    candidate_data = yaml.safe_load(yaml.dump(config._config, allow_unicode=True))
    candidate = Config(str(config_path), create_if_missing=False)
    candidate._config = candidate_data if isinstance(candidate_data, dict) else {}

    try:
        if profile is not None:
            backend = profile
        else:
            old_backend = candidate.destination_backend
            backend = _ask_choice(
                emit,
                ask,
                title=tr("Choose how NAS PhotoSync stores photos:"),
                options=(
                    (
                        "sftp",
                        tr("SSH/SFTP (recommended; requires SSH on your NAS)"),
                    ),
                    (
                        "local",
                        tr("Local directory or mounted NAS folder"),
                    ),
                    (
                        "webdav",
                        tr("WebDAV (requires the webdav optional dependency)"),
                    ),
                ),
                current=old_backend if old_backend in WIZARD_BACKENDS else None,
            )
        _dict_set(candidate._config, "destination.backend", backend)
        _prompt_backend_fields(candidate, backend, emit, ask)

        if existed and _is_usable(before_timezone):
            current_timezone = str(before_timezone)
        else:
            detected = detect_local_timezone()
            current_timezone = detected or "Asia/Shanghai"
            if detected is None:
                emit(
                    tr(
                        "Could not detect the system time zone; using Asia/Shanghai "
                        "as the default. You can change it below."
                    )
                )
        timezone = _ask_text(
            emit,
            ask,
            title=tr("Photo time zone"),
            description=tr(
                "IANA time zone used when photos have no time zone information."
            ),
            current=current_timezone,
            example="Asia/Shanghai",
            validator=validate_timezone,
        )
        _dict_set(candidate._config, "timezone", timezone)
    except KeyboardInterrupt:
        emit(tr("Cancelled; configuration was not changed."))
        return 1

    # 最终离线配置校验
    missing = missing_required_fields(candidate)
    if missing:
        for item in missing:
            emit(f"  {tr('Error: %(error)s', error=item.message)}")
        return 2

    # 只读连通性探测（local 跳过）
    reachable, reason = _probe_target(candidate)
    if not reachable:
        emit(
            tr(
                "Warning: connectivity check failed: %(reason)s. "
                "The configuration will still be saved; run nasphotosync doctor "
                "to troubleshoot.",
                reason=escape_control_characters(reason),
            )
        )

    after = {
        key: _dict_get(candidate._config, key)
        for key in (*_COMMON_KEYS, *_SFTP_KEYS, *_LOCAL_KEYS, *_WEBDAV_KEYS)
    }
    changes = [
        (key, before[key], after[key])
        for key in after
        if before.get(key) != after.get(key)
    ]
    if before_timezone != candidate._config.get("timezone"):
        changes.append(("timezone", before_timezone, candidate._config.get("timezone")))

    if existed and not changes:
        emit(tr("Configuration unchanged: %(path)s", path=display_path))
        return 0

    if changes:
        emit(tr("Changes to be saved:"))
        for key, old, new in changes:
            emit(f"  {key}: {_format_change(old)} -> {_format_change(new)}")

    if existed and changes:
        try:
            if not _ask_confirm(emit, ask, tr("Save these changes?")):
                emit(tr("Cancelled; configuration was not changed."))
                return 1
        except KeyboardInterrupt:
            emit(tr("Cancelled; configuration was not changed."))
            return 1
    else:
        emit(tr("Saving configuration..."))

    try:
        if existed and legacy:
            backup = config_path.with_suffix(config_path.suffix + ".bak")
            atomic_write_bytes(backup, config_path.read_bytes(), mode=0o600)
            emit(
                tr(
                    "Backup written: %(path)s",
                    path=escape_control_characters(str(backup)),
                )
            )
        candidate.save()
    except OSError as exc:
        emit(
            tr(
                "Error: failed to save configuration: %(error)s",
                error=escape_control_characters(str(exc)),
            )
        )
        return 2

    emit(tr("Saved configuration: %(path)s", path=display_path))
    emit(tr("Next steps:"))
    emit("  nasphotosync doctor")
    emit("  nasphotosync inspect")
    emit("  nasphotosync watch")
    return 0
