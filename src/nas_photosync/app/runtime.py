"""
运行时组件构建

把配置转换为账本、缓存、远程后端和上传器实例，供 CLI 和同步流水线复用。
所有配置到组件的映射集中在本模块，避免主流程与命令入口各自装配。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from nas_photosync.app.config import Config
from nas_photosync.app.config_models import NotificationSettings
from nas_photosync.app.config_parsers import _parse_bool
from nas_photosync.app.hooks import build_hook_dispatcher
from nas_photosync.core.verify import VerifyMode
from nas_photosync.ledger.client import (
    LedgerClient,
    LedgerPaths,
    load_or_create_host_id,
)
from nas_photosync.media.renamer import PhotoRenamer
from nas_photosync.media.scanner import PhotoScanner
from nas_photosync.media.timezone import CaptureTimeResolver
from nas_photosync.platforms.feedback import Feedback
from nas_photosync.platforms.notify import DesktopNotifier
from nas_photosync.platforms.session import detect_desktop_session
from nas_photosync.platforms.sound import SoundPlayer
from nas_photosync.source.detector import SDCardDetector
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.storage.manifest import ManifestStore
from nas_photosync.sync.card_verify import CardVerifier
from nas_photosync.sync.manifest_sync import open_manifest
from nas_photosync.sync.pipeline import SyncDeps
from nas_photosync.sync.preview import PreviewDeps
from nas_photosync.target import TargetBackend
from nas_photosync.target import (
    TargetUnsupportedError as TargetUnsupportedError,
)
from nas_photosync.target.local import LocalBackend
from nas_photosync.target.sftp import SSHBackend, SSHConfig
from nas_photosync.target.uploader import (
    RenamePolicy,
    UploadEngine,
    UploadTimeouts,
)
from nas_photosync.target.webdav import (
    WebDAVBackend,
    WebDAVConfig,
    load_password_file,
    normalize_webdav_url,
    validate_ca_file,
)
from nas_photosync.target.webdav import (
    WebDAVExtraMissingError as WebDAVExtraMissingError,
)

logger = logging.getLogger(__name__)


class TargetConfigError(ValueError):
    """目标后端配置校验失败（可由用户修正的配置错误）"""


@dataclass
class Runtime:
    """一组运行时组件"""

    config: Config
    store: LedgerStore
    backend: TargetBackend
    paths: LedgerPaths
    ledger: LedgerClient
    uploader: UploadEngine
    host_id: str

    @property
    def ssh_config(self) -> SSHConfig | None:
        """SSH 后端时返回连接参数；本地后端返回 ``None``"""
        value = getattr(self.backend, "config", None)
        return value if isinstance(value, SSHConfig) else None

    def close(self) -> None:
        """释放存储与目标后端连接资源"""
        self.store.close()
        close_backend = getattr(self.backend, "close", None)
        if callable(close_backend):
            close_backend()

    def __enter__(self) -> Runtime:
        """进入上下文并返回自身"""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """退出上下文，释放账本缓存资源"""
        self.close()


def build_ssh_config(config: Config) -> SSHConfig:
    """
    根据配置构建 SSH 连接参数

    布尔安全开关统一通过 ``_parse_bool`` 解析：YAML ``null``、字符串
    ``"false"`` 或其他非法值回退为安全默认 ``True`` 并记录告警。显式配置
    ``strict_host_key_checking: false`` 或 ``batch_mode: false`` 按 fail-closed
    原则直接拒绝，保持“主机密钥始终校验、不支持交互式提示”的项目承诺。

    Args:
        config: 配置对象

    Returns:
        已校验的 :class:`SSHConfig`

    Raises:
        ValueError: 安全开关被显式关闭、主机/用户名为空或包含不安全字符、
            字段类型非法
    """
    nas_config = config.nas
    strict_host_key_checking = _parse_bool(
        nas_config.get("strict_host_key_checking", True),
        "destination.sftp.strict_host_key_checking",
        True,
    )
    if not strict_host_key_checking:
        logger.warning(
            "destination.sftp.strict_host_key_checking: false is not allowed; "
            "host key verification must remain enabled"
        )
        raise ValueError(
            "destination.sftp.strict_host_key_checking: false is not allowed; "
            "host key verification must remain enabled: true"
        )
    batch_mode = _parse_bool(
        nas_config.get("batch_mode", True),
        "destination.sftp.batch_mode",
        True,
    )
    if not batch_mode:
        logger.warning(
            "destination.sftp.batch_mode: false is not allowed; interactive "
            "SSH prompts are not supported"
        )
        raise ValueError(
            "destination.sftp.batch_mode: false is not allowed; batch_mode "
            "must remain true to prevent interactive SSH prompts"
        )
    host = nas_config.get("host", "")
    username = nas_config.get("username", "")
    if not isinstance(host, str):
        raise ValueError(
            f"destination.sftp.host must be a string, got {type(host).__name__}"
        )
    if not isinstance(username, str):
        raise ValueError(
            f"destination.sftp.username must be a string, got {type(username).__name__}"
        )
    port_value = nas_config.get("port")
    if isinstance(port_value, bool) or not isinstance(port_value, int):
        raise ValueError(
            "destination.sftp.port must be an integer between 1 and 65535, "
            f"got {port_value!r}"
        )
    if not 1 <= port_value <= 65535:
        raise ValueError(
            f"destination.sftp.port must be between 1 and 65535, got {port_value!r}"
        )
    port = port_value
    return SSHConfig(
        host=host,
        port=port,
        username=username,
        key_path=str(nas_config["key_path"]),
        known_hosts=str(nas_config.get("known_hosts", "~/.ssh/known_hosts")),
        strict_host_key_checking=strict_host_key_checking,
        batch_mode=batch_mode,
    )


def build_webdav_config(config: Config) -> WebDAVConfig:
    """
    根据配置构建并校验 WebDAV 连接参数

    Args:
        config: 配置对象

    Returns:
        已校验的 :class:`WebDAVConfig`

    Raises:
        ValueError: URL、用户名、密码文件、CA 文件或 TLS 组合配置非法
    """
    allow_insecure_http = config.webdav_allow_insecure_http
    url = normalize_webdav_url(
        config.webdav_url,
        allow_insecure_http=allow_insecure_http,
    )
    username = config.webdav_username
    if not username:
        raise ValueError("destination.webdav.username is required")
    password = load_password_file(config.webdav_password_file)
    ca_file = validate_ca_file(config.webdav_ca_file)
    verify_tls = config.webdav_verify_tls
    tls_server_name = config.webdav_tls_server_name
    if tls_server_name and not verify_tls:
        raise ValueError(
            "destination.webdav.tls_server_name requires "
            "destination.webdav.verify_tls: true"
        )
    if not verify_tls:
        logger.warning(
            "destination.webdav.verify_tls is false; TLS certificate verification "
            "is disabled"
        )
    if allow_insecure_http and url.startswith("http://"):
        logger.warning(
            "destination.webdav.allow_insecure_http is true; WebDAV credentials "
            "will be sent over plaintext HTTP"
        )
    return WebDAVConfig(
        url=url,
        username=username,
        password=password,
        verify_tls=verify_tls,
        ca_file=ca_file,
        tls_server_name=tls_server_name,
        allow_insecure_http=allow_insecure_http,
        auth=config.webdav_auth,
        case_sensitive=config.webdav_case_sensitive,
        use_env_proxy=config.webdav_use_env_proxy,
    )


def build_ledger_paths(config: Config) -> tuple[LedgerPaths, str]:
    """根据配置构建账本路径与主机 ID"""
    ledger_config = config.ledger
    local_dir = config.ledger_local_dir
    outbox_dir = config.ledger_outbox_dir
    host_id = load_or_create_host_id(
        local_dir,
        config.ledger_host_id,
    )
    paths = LedgerPaths(
        remote_root=config.ledger_root,
        local_root=local_dir,
        outbox_dir=outbox_dir,
        host_id=host_id,
        verify_segments=bool(ledger_config.get("verify_segments", True)),
        segment_max_events=int(ledger_config.get("segment_max_events", 500)),
    )
    return paths, host_id


def build_backend(
    config: Config,
    *,
    ssh_config: SSHConfig | None = None,
    webdav_config: WebDAVConfig | None = None,
) -> TargetBackend:
    """
    根据配置构建目标后端

    Args:
        config: 配置对象
        ssh_config: 已校验的 SSH 配置；``None`` 时根据配置构建。供
            ``doctor`` 复用预检结果，避免重复校验与重复告警
        webdav_config: 已校验的 WebDAV 配置；``None`` 时根据配置构建。供
            ``doctor`` 复用预检结果，避免重复校验与重复告警

    Returns:
        目标后端实例

    Raises:
        TargetConfigError: 后端不受支持（如 smb/ftp）、配置缺失或后端配置校验失败
        WebDAVExtraMissingError: WebDAV 可选依赖 httpx 未安装
    """
    from nas_photosync.app.config_validation import missing_required_fields

    missing_fields = missing_required_fields(config)
    if missing_fields:
        raise TargetConfigError(
            "missing required configuration: "
            + ", ".join(item.key for item in missing_fields)
            + "; run `nasphotosync config init --interactive`"
        )
    backend = config.destination_backend
    if backend == "local":
        return LocalBackend(None)
    try:
        if backend == "sftp":
            resolved_ssh_config = (
                ssh_config if ssh_config is not None else build_ssh_config(config)
            )
            return SSHBackend(resolved_ssh_config)
        if backend == "webdav":
            resolved_webdav_config = (
                webdav_config
                if webdav_config is not None
                else build_webdav_config(config)
            )
            return WebDAVBackend(resolved_webdav_config)
    except (OSError, ValueError) as exc:
        # 配置校验错误统一包装为可被 CLI 转换为用户错误（退出码 2）的
        # 专用异常，同时保留 ValueError 基类以兼容既有调用与测试。
        raise TargetConfigError(str(exc)) from None
    raise TargetConfigError(
        f"destination.backend {backend!r} is not supported; use 'webdav' or "
        "'local' with an operating-system mount instead; supported backends: "
        "'sftp', 'local', 'webdav'"
    )


def build_uploader(
    config: Config,
    backend: TargetBackend,
    *,
    host_id: str = "",
) -> UploadEngine:
    """
    根据配置和目标后端构建上传引擎

    Args:
        config: 配置对象
        backend: 目标后端
        host_id: 账本主机标识；用于隔离多主机的远端临时文件

    Returns:
        已装配的上传引擎
    """
    return UploadEngine(
        backend=backend,
        remote_path=str(config.photo_root),
        verify_mode=config.upload_verify_mode,
        verify_sample_percent=config.upload_verify_sample_percent,
        remote_fsync=config.upload_remote_fsync,
        timeouts=UploadTimeouts(
            mode=config.upload_timeout_mode,
            base_sec=config.upload_timeout_base_sec,
            min_speed_mib_s=config.upload_min_speed_mib_s,
            max_sec=config.upload_timeout_max_sec,
        ),
        rename_policy=RenamePolicy(
            timeout_sec=config.rename_timeout_sec,
            retries=config.rename_retries,
            retry_backoff_sec=config.rename_retry_backoff_sec,
        ),
        temp_max_age_hours=config.upload_temp_max_age_hours,
        host_id=host_id,
        require_atomic_rename=config.require_atomic_rename,
    )


def build_notifier(config: Config) -> DesktopNotifier:
    """
    根据配置构建桌面通知器

    只探测桌面会话和通知设置，不创建声音后端，供 ``watch`` 预检失败、
    等待超时等场景使用。

    Args:
        config: 配置对象

    Returns:
        :class:`DesktopNotifier` 实例
    """
    settings = config.notification_settings()
    return DesktopNotifier(
        mode=settings.mode,
        session=detect_desktop_session(),
        default_timeout_sec=settings.timeout_sec,
    )


def _build_feedback_backends(
    config: Config,
) -> tuple[SoundPlayer, DesktopNotifier, NotificationSettings]:
    """
    构建声音与通知后端并返回通知设置

    桌面会话只探测一次，同时供声音和通知后端使用，避免两个通道看到不一致
    的会话状态。

    Args:
        config: 配置对象

    Returns:
        ``(声音播放器, 桌面通知器, 通知设置)``
    """
    sound_settings = config.sound_settings()
    notification_settings = config.notification_settings()
    session = detect_desktop_session()

    sound = SoundPlayer(
        mode=sound_settings.mode,
        volume=sound_settings.volume,
        success_pattern=sound_settings.success_pattern,
        failure_pattern=sound_settings.failure_pattern,
        session=session,
    )
    notifier = DesktopNotifier(
        mode=notification_settings.mode,
        session=session,
        default_timeout_sec=notification_settings.timeout_sec,
    )
    return sound, notifier, notification_settings


def build_feedback_backends(config: Config) -> tuple[SoundPlayer, DesktopNotifier]:
    """
    根据配置构建声音与通知后端，供 ``feedback-test`` 诊断复用

    Args:
        config: 配置对象

    Returns:
        ``(声音播放器, 桌面通知器)``
    """
    sound, notifier, _ = _build_feedback_backends(config)
    return sound, notifier


def build_feedback(config: Config) -> Feedback:
    """
    根据配置构建声音与桌面通知反馈

    桌面会话只探测一次，同时供声音和通知后端使用；无会话时后端自行降级。

    Args:
        config: 配置对象

    Returns:
        :class:`Feedback` 实例
    """
    sound, notifier, notification_settings = _build_feedback_backends(config)

    raw_log_path = str(config.logging.get("file", "") or "").strip()
    log_path = str(Path(raw_log_path).expanduser()) if raw_log_path else ""

    return Feedback(
        sound=sound,
        notifier=notifier,
        notify_no_photos=notification_settings.notify_no_photos,
        notify_started=notification_settings.notify_started,
        notify_ejected=notification_settings.notify_ejected,
        show_mount_point=notification_settings.show_mount_point,
        log_path=log_path,
    )


def build_sync_deps(config: Config) -> SyncDeps:
    """
    构建同步流水线依赖

    存储、账本与清单通过工厂延迟创建，保持非相机卡场景不访问 NAS 的行为。
    """
    paths, host_id = build_ledger_paths(config)
    backend = build_backend(config)

    def make_store() -> LedgerStore:
        """延迟创建本地账本缓存"""
        return LedgerStore(str(config.database_path))

    def make_ledger(store: LedgerStore) -> LedgerClient:
        """延迟创建 NAS 账本客户端"""
        return LedgerClient(backend, paths, store)

    def make_manifest(create: bool) -> ManifestStore | None:
        """延迟打开卡片清单；``create=False`` 时不存在返回 ``None``"""
        return open_manifest(config.manifest_path, create=create)

    return SyncDeps(
        config=config,
        detector=SDCardDetector(),
        scanner=PhotoScanner(
            include_videos=config.include_videos,
            timezone=config.timezone,
        ),
        uploader=build_uploader(config, backend, host_id=host_id),
        feedback=build_feedback(config),
        renamer=PhotoRenamer(timezone=config.timezone, layout=config.photo_layout),
        resolver=CaptureTimeResolver(default_timezone=config.timezone),
        backend=backend,
        paths=paths,
        host_id=host_id,
        store_factory=make_store,
        ledger_factory=make_ledger,
        manifest_factory=make_manifest,
        journal_dir=config.journal_dir,
        lifecycle_hooks=build_hook_dispatcher(config, host_id=host_id),
    )


def build_preview_deps(config: Config) -> PreviewDeps:
    """
    构建 ``preview`` 所需的本地依赖

    预览完全不访问 NAS：这里不构建目标后端、不生成账本路径或主机 ID，
    也不构造账本客户端/上传器，只装配源卡识别、扫描与重命名组件。

    Args:
        config: 配置对象

    Returns:
        :class:`PreviewDeps`
    """
    return PreviewDeps(
        config=config,
        detector=SDCardDetector(),
        scanner=PhotoScanner(
            include_videos=config.include_videos,
            timezone=config.timezone,
        ),
        renamer=PhotoRenamer(timezone=config.timezone, layout=config.photo_layout),
        resolver=CaptureTimeResolver(default_timezone=config.timezone),
        database_path=config.database_path,
        manifest_path=config.manifest_path,
    )


def build_runtime(config: Config) -> Runtime:
    """
    根据配置构建维护命令使用的运行时组件

    Args:
        config: 配置对象

    Returns:
        Runtime
    """
    paths, host_id = build_ledger_paths(config)
    backend = build_backend(config)
    store = LedgerStore(str(config.database_path))
    ledger = LedgerClient(backend, paths, store)
    uploader = build_uploader(config, backend, host_id=host_id)

    return Runtime(
        config=config,
        store=store,
        backend=backend,
        paths=paths,
        ledger=ledger,
        uploader=uploader,
        host_id=host_id,
    )


@dataclass
class CardVerifySession:
    """``verify-card`` 的组件会话

    Attributes:
        verifier: 卡片核验器
        store: 本地账本缓存
        manifest: 本地卡片清单；full 模式或清单不可用时为 ``None``
    """

    verifier: CardVerifier
    store: LedgerStore
    manifest: ManifestStore | None

    def __enter__(self) -> CardVerifier:
        """进入上下文并返回核验器"""
        return self.verifier

    def __exit__(self, *exc_info: object) -> None:
        """退出上下文，关闭清单和账本缓存"""
        if self.manifest is not None:
            self.manifest.close()
        self.store.close()


def build_card_verify_session(
    config: Config,
    *,
    mode: VerifyMode,
    offline: bool,
) -> CardVerifySession:
    """
    构建 ``verify-card`` 所需的组件

    Args:
        config: 配置对象
        mode: full 或 quick
        offline: 是否跳过账本客户端

    Returns:
        :class:`CardVerifySession`
    """
    paths, host_id = build_ledger_paths(config)
    backend = build_backend(config)
    store = LedgerStore(str(config.database_path))
    ledger = None if offline else LedgerClient(backend, paths, store)
    manifest = (
        open_manifest(config.manifest_path, create=False)
        if mode == VerifyMode.QUICK
        else None
    )
    verifier = CardVerifier(
        scanner=PhotoScanner(
            include_videos=True,
            timezone=config.timezone,
        ),
        store=store,
        backend=backend,
        ledger=ledger,
        manifest=manifest,
        photo_root=str(config.photo_root),
        videos_enabled=config.include_videos,
        outbox_dir=paths.outbox_dir,
        host_id=host_id,
        case_sensitive=backend.capabilities.case_sensitive,
        verified_ttl_days=config.verified_ttl_days,
    )
    return CardVerifySession(verifier=verifier, store=store, manifest=manifest)
