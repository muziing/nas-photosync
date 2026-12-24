"""
``watch`` 单次流程

用户在本地终端运行 ``nasphotosync watch`` 后，程序启动并等待相机 SD 卡插入：

1. 启动预检：确认 OpenSSH 命令、SSH 私钥与 ``known_hosts``；
2. 立即扫描一次候选挂载点，因此启动时已插卡也会被处理；
3. 未发现有效卡时按轮询间隔重复扫描，空闲期间不持有操作锁；
4. 首次识别有效卡后等待 ``settle_sec`` 再确认一次，避免挂载尚未稳定；
5. 多张有效卡按路径排序取第一张，其余记录日志后忽略；
6. 在持有操作锁的情况下调用 :func:`nas_photosync.app.runner.run` 同步一次；
7. 按 ``--no-eject`` 或配置执行卸载，随后退出，不继续等待下一张卡。

退出码：成功 0、同步失败 1、配置/环境错误 2、等待超时 3、Ctrl+C 130。
"""

from __future__ import annotations

import logging
import shutil
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nas_photosync.app.config import Config
from nas_photosync.app.config_models import WatchSettings
from nas_photosync.app.config_parsers import _parse_watch_override
from nas_photosync.app.hooks import (
    HOOK_WATCH_STATUS_CONFIG_ERROR,
    HOOK_WATCH_STATUS_PREFLIGHT_FAILED,
    HOOK_WATCH_STATUS_TIMEOUT,
    emit_watch_failure_hooks,
)
from nas_photosync.app.runner import run
from nas_photosync.app.runtime import build_notifier
from nas_photosync.core.i18n import tr
from nas_photosync.core.results import SyncResult
from nas_photosync.platforms.locking import (
    LockBusyError,
    LockPathError,
    operation_lock,
)
from nas_photosync.platforms.notify import Notification
from nas_photosync.source.detector import SDCardDetector
from nas_photosync.source.mounts import list_candidate_mounts

logger = logging.getLogger(__name__)

# watch 启动预检需要的 OpenSSH 命令
REQUIRED_OPENSSH_COMMANDS = ("ssh", "sftp", "ssh-keygen")

# 可中断等待的单段最大休眠秒数，用于缩短 SIGTERM 响应延迟
INTERRUPTIBLE_SLEEP_STEP = 0.25


def _emit_watch_hook(
    config: Config,
    *,
    status: str,
    exit_code: int,
    detail: str = "",
) -> None:
    """
    触发 watch 控制流失败的外部命令钩子

    Args:
        config: 配置对象
        status: 稳定的控制流状态名
        exit_code: watch 将返回的退出码
        detail: 英文技术细节
    """
    try:
        emit_watch_failure_hooks(
            config,
            status=status,
            exit_code=exit_code,
            detail=detail,
        )
    except Exception as exc:  # noqa: BLE001 - 外部钩子不得影响 watch 退出码
        logger.warning("Failed to emit watch hook event: %s", exc)


def _notify_watch_issue(
    config: Config,
    notify_func: Callable[[Notification], None] | None,
    title: str,
    body: str,
    *,
    hook_status: str,
    urgency: str = "critical",
    hook_exit_code: int = 2,
    hook_detail: str = "",
) -> None:
    """
    发送 watch 预检失败或等待超时通知，并触发外部命令钩子

    Args:
        config: 配置对象
        notify_func: 通知函数注入点；``None`` 时按配置构建
        title: 不含应用名前缀的标题
        body: 通知正文
        hook_status: 外部钩子的稳定状态名
        urgency: 紧急度
        hook_exit_code: 外部钩子载荷中的退出码
        hook_detail: 外部钩子载荷中的英文技术细节
    """
    notification = Notification(
        title=tr("NAS PhotoSync: %(title)s", title=title),
        body=body,
        urgency=urgency,
    )
    try:
        if notify_func is not None:
            notify_func(notification)
        else:
            build_notifier(config).notify(notification)
    except Exception as exc:  # noqa: BLE001 - 通知不得影响 watch 退出码
        logger.debug("Failed to send watch notification: %s", exc)
    _emit_watch_hook(
        config,
        status=hook_status,
        exit_code=hook_exit_code,
        detail=hook_detail,
    )


def _monotonic() -> float:
    """获取单调时钟，单独封装便于测试替换"""
    return time.monotonic()


def _sleep(seconds: float) -> None:
    """休眠指定秒数，单独封装便于测试替换"""
    time.sleep(seconds)


def _sleep_interruptible(
    seconds: float,
    should_stop: Callable[[], bool],
    *,
    sleep_func: Callable[[float], None] | None = None,
) -> bool:
    """
    分段休眠，并在收到停止请求时尽快返回

    Args:
        seconds: 计划休眠秒数（非负）
        should_stop: 停止标志检查函数
        sleep_func: 休眠实现；``None`` 时使用模块内 :func:`_sleep`

    Returns:
        ``True`` 表示休眠前或休眠期间已请求停止
    """
    if should_stop():
        return True
    sleep = _sleep if sleep_func is None else sleep_func
    remaining = max(0.0, seconds)
    while True:
        step = min(remaining, INTERRUPTIBLE_SLEEP_STEP)
        sleep(step)
        if remaining <= step:
            return should_stop()
        remaining -= step
        if should_stop():
            return True


def _check_openssh_commands() -> list[str]:
    """
    检查 OpenSSH 命令是否可用

    Returns:
        缺失的命令列表；全部可用时为空列表
    """
    return [
        command
        for command in REQUIRED_OPENSSH_COMMANDS
        if shutil.which(command) is None
    ]


def _is_file(path: Path) -> bool:
    """判断路径是否为文件，权限不足或读取失败时返回 ``False``"""
    try:
        return path.is_file()
    except OSError:
        return False


def _preflight(config: Config) -> bool:
    """
    启动预检

    只检查本地环境，不访问网络，也不要求 NAS 在线。OpenSSH 命令缺失
    直接判定为环境错误；私钥或 ``known_hosts`` 缺失只告警，真正同步时
    由 :func:`nas_photosync.app.runner.run` 返回失败。

    Args:
        config: 配置对象

    Returns:
        ``True`` 表示可以继续等待；``False`` 表示环境错误，应退出 2
    """
    from nas_photosync.app.config_validation import missing_required_fields

    missing_fields = missing_required_fields(config)
    if missing_fields:
        logger.error(
            "Missing required configuration: %s. Run "
            "`nasphotosync config init --interactive`.",
            ", ".join(item.key for item in missing_fields),
        )
        return False

    backend = config.destination_backend
    if backend == "local":
        return True
    if backend == "webdav":
        from nas_photosync.target.webdav import (
            WebDAVExtraMissingError,
            load_httpx,
        )

        try:
            load_httpx()
        except WebDAVExtraMissingError as exc:
            logger.error("%s", exc)
            return False
        from nas_photosync.app.runtime import build_webdav_config

        try:
            build_webdav_config(config)
        except (OSError, ValueError) as exc:
            logger.error("Invalid WebDAV configuration: %s", exc)
            return False
        return True
    if backend in {"smb", "ftp"}:
        logger.error(
            "destination.backend %r is not supported; use 'webdav' or "
            "'local' with an operating-system mount instead",
            backend,
        )
        return False

    from nas_photosync.app.runtime import build_ssh_config

    try:
        build_ssh_config(config)
    except (OSError, ValueError) as exc:
        logger.error("Invalid SFTP configuration: %s", exc)
        return False

    missing = _check_openssh_commands()
    if missing:
        logger.error(
            "Missing OpenSSH command: %s. Install the OpenSSH Client and retry.",
            ", ".join(missing),
        )
        return False

    nas = config.nas
    key_path = Path(str(nas.get("key_path", ""))).expanduser()
    if not _is_file(key_path):
        logger.warning("SSH private key not found: %s; sync will fail", key_path)

    known_hosts = Path(str(nas.get("known_hosts", "~/.ssh/known_hosts"))).expanduser()
    if not _is_file(known_hosts):
        logger.warning("known_hosts not found: %s; sync will fail", known_hosts)

    return True


def _is_valid_card(
    detector: SDCardDetector,
    mount_point: Path,
    *,
    policy: str = "balanced",
    log: bool = True,
    include_videos: bool = True,
) -> bool:
    """
    使用 watch 语义判断路径是否为相机卡

    Args:
        detector: SD 卡检测器
        mount_point: 待检查路径
        policy: ``balanced``（自动枚举）或 ``manual``（显式路径）
        log: 是否以 INFO 记录命中结果；轮询调用应传 ``False``
        include_videos: 视频是否参与识别

    Returns:
        是否为有效相机卡
    """
    return detector.detect_camera_sd_card(
        mount_point,
        policy=policy,
        log=log,
        include_videos=include_videos,
    )


def _scan_candidates(
    config: Config,
    detector: SDCardDetector,
    mount_point: Path | None,
    *,
    policy: str = "balanced",
    log_detection: bool = True,
) -> list[Path]:
    """
    扫描当前有效候选卡

    Args:
        config: 配置对象
        detector: SD 卡检测器
        mount_point: 显式挂载点；非 ``None`` 时只检查该路径
        policy: 识别策略
        log_detection: 命中时是否以 INFO 记录；常驻轮询应传 ``False``

    Returns:
        已排序的有效挂载点列表；显式挂载点无效时为空
    """
    if mount_point is None and config.source_mount_point:
        mount_point = Path(config.source_mount_point).expanduser()
    include_videos = config.include_videos
    if mount_point is not None:
        if _is_valid_card(
            detector,
            mount_point,
            policy=policy,
            log=log_detection,
            include_videos=include_videos,
        ):
            return [mount_point]
        return []

    candidates = list_candidate_mounts(
        scan_roots=config.source_scan_roots,
        discovery=config.source_discovery,
    )
    return [
        path
        for path in candidates
        if _is_valid_card(
            detector,
            path,
            policy=policy,
            log=log_detection,
            include_videos=include_videos,
        )
    ]


def _confirm_settle(
    detector: SDCardDetector,
    mount_point: Path,
    settle_sec: float,
    *,
    policy: str = "balanced",
    include_videos: bool = True,
    should_stop: Callable[[], bool] | None = None,
) -> bool:
    """
    等待挂载稳定后再次确认候选卡

    Args:
        detector: SD 卡检测器
        mount_point: 候选挂载点
        settle_sec: 稳定等待秒数
        policy: 识别策略
        include_videos: 视频是否参与识别
        should_stop: 停止信号检查；提供时稳定等待可被中断

    Returns:
        二次确认是否仍为有效相机卡；等待期间收到停止请求时返回 ``False``
    """
    if settle_sec > 0:
        logger.info(
            "Waiting %.1f seconds for the mount to settle: %s", settle_sec, mount_point
        )
        if should_stop is None:
            _sleep(settle_sec)
        elif _sleep_interruptible(settle_sec, should_stop):
            return False
    return _is_valid_card(
        detector,
        mount_point,
        policy=policy,
        log=False,
        include_videos=include_videos,
    )


def _wait_for_card(
    config: Config,
    detector: SDCardDetector,
    *,
    mount_point: Path | None,
    timeout: float,
    interval: float,
    settle_sec: float,
    policy: str = "balanced",
    should_stop: Callable[[], bool] | None = None,
) -> Path | None:
    """
    轮询等待有效相机卡

    Args:
        config: 配置对象
        detector: SD 卡检测器
        mount_point: 显式挂载点；非 ``None`` 时只检查该路径
        timeout: 超时秒数；``0`` 表示无限等待
        interval: 轮询间隔秒数
        settle_sec: 首次识别后的稳定等待秒数
        policy: 识别策略
        should_stop: 停止信号检查；提供时等待可被中断

    Returns:
        已通过稳定确认的挂载点；超时或收到停止请求时返回 ``None``

    Raises:
        KeyboardInterrupt: 用户按下 Ctrl+C
    """
    deadline = None if timeout <= 0 else _monotonic() + timeout
    waiting_logged = False
    logged_candidate: Path | None = None

    while True:
        if should_stop is not None and should_stop():
            return None
        candidates = _scan_candidates(
            config,
            detector,
            mount_point,
            policy=policy,
            log_detection=False,
        )
        if candidates:
            chosen = candidates[0]
            for ignored in candidates[1:]:
                logger.info("Ignoring other candidate cards: %s", ignored)
            # 同一个候选卡只在首次命中时记录，稳定等待期间不重复刷屏
            if chosen != logged_candidate:
                logger.info("Camera card detected: %s", chosen)
                logged_candidate = chosen
            if _confirm_settle(
                detector,
                chosen,
                settle_sec,
                policy=policy,
                include_videos=config.include_videos,
                should_stop=should_stop,
            ):
                return chosen
            if should_stop is not None and should_stop():
                return None
            logger.info(
                "Card removed or invalid during settle wait; continuing to wait"
            )
            waiting_logged = False
            logged_candidate = None
        else:
            logged_candidate = None
            if not waiting_logged:
                # 空闲时只记录一次，避免每秒刷屏
                logger.info("Waiting for an SD card...")
                waiting_logged = True

        if deadline is None:
            if should_stop is None:
                _sleep(interval)
            elif _sleep_interruptible(interval, should_stop):
                return None
            continue

        remaining = deadline - _monotonic()
        if remaining <= 0:
            return None
        delay = min(interval, remaining)
        if should_stop is None:
            _sleep(delay)
        elif _sleep_interruptible(delay, should_stop):
            return None


@contextmanager
def _sync_lock(config: Config) -> Iterator[None]:
    """
    为同步阶段获取非阻塞操作锁

    本阶段只支持单卡处理：如果已有 NAS PhotoSync 任务在运行，立即抛出
    :class:`LockBusyError`，由调用方输出警告并退出，不排队等待。

    Args:
        config: 配置对象

    Yields:
        ``None``

    Raises:
        LockBusyError: 已有其他 NAS PhotoSync 任务持有锁
    """
    with operation_lock(config.lock_path, blocking=False):
        yield


def _apply_eject_override(config: Config, eject: bool | None) -> bool:
    """
    应用本次运行的卸载覆盖

    Args:
        config: 配置对象
        eject: ``None`` 表示使用配置；``False`` 强制不卸载；``True``
            强制尝试卸载

    Returns:
        是否成功应用
    """
    if eject is None:
        return True
    try:
        config.override_eject_after_sync("always" if eject else "never")
    except ValueError as exc:
        logger.error("Invalid eject option: %s", exc)
        return False
    return True


@dataclass(frozen=True)
class _WatchRunOptions:
    """watch 启动前的已校验配置与参数

    Attributes:
        settings: 已校验的 watch 配置
        poll_interval: 轮询间隔秒数
        wait_timeout: 等待超时秒数
    """

    settings: WatchSettings
    poll_interval: float
    wait_timeout: float


def _prepare_watch_run(
    config: Config,
    *,
    timeout: float | None,
    interval: float | None,
    eject: bool | None,
    notify_func: Callable[[Notification], None] | None,
) -> _WatchRunOptions | None:
    """
    校验 watch 配置、数值覆盖并执行启动预检

    校验失败时统一记录日志、发送通知并触发外部钩子；调用方直接返回退出码 2。

    Args:
        config: 配置对象
        timeout: 等待超时覆盖；``None`` 使用配置值
        interval: 轮询间隔覆盖；``None`` 使用配置值
        eject: 卸载覆盖；``None`` 使用配置值
        notify_func: 通知函数注入点；``None`` 时按配置构建

    Returns:
        校验通过时返回 :class:`_WatchRunOptions`；失败时返回 ``None``
    """
    try:
        settings = config.watch_settings()
    except ValueError as exc:
        logger.error("Invalid watch configuration: %s", exc)
        _notify_watch_issue(
            config,
            notify_func,
            tr("watch configuration error"),
            str(exc),
            hook_status=HOOK_WATCH_STATUS_CONFIG_ERROR,
            hook_detail=str(exc),
        )
        return None

    poll_interval = (
        settings.poll_interval_sec
        if interval is None
        else _parse_watch_override(interval)
    )
    wait_timeout = (
        settings.timeout_sec if timeout is None else _parse_watch_override(timeout)
    )

    if poll_interval is None:
        logger.error("Poll interval must be a finite number within range: %r", interval)
        _notify_watch_issue(
            config,
            notify_func,
            tr("watch argument error"),
            tr("Poll interval must be a finite number within range"),
            hook_status=HOOK_WATCH_STATUS_CONFIG_ERROR,
            hook_detail=(
                f"poll interval must be a finite number within range: {interval!r}"
            ),
        )
        return None
    if wait_timeout is None:
        logger.error("Wait timeout must be a finite number within range: %r", timeout)
        _notify_watch_issue(
            config,
            notify_func,
            tr("watch argument error"),
            tr("Wait timeout must be a finite number within range"),
            hook_status=HOOK_WATCH_STATUS_CONFIG_ERROR,
            hook_detail=(
                f"wait timeout must be a finite number within range: {timeout!r}"
            ),
        )
        return None
    if poll_interval <= 0:
        logger.error(
            "Poll interval must be greater than 0, current value: %s", poll_interval
        )
        _notify_watch_issue(
            config,
            notify_func,
            tr("watch argument error"),
            tr(
                "Poll interval must be greater than 0, current value: %(value)g",
                value=poll_interval,
            ),
            hook_status=HOOK_WATCH_STATUS_CONFIG_ERROR,
            hook_detail=f"poll interval must be greater than 0: {poll_interval:g}",
        )
        return None
    if wait_timeout < 0:
        logger.error(
            "Wait timeout must be greater than or equal to 0, current value: %s",
            wait_timeout,
        )
        _notify_watch_issue(
            config,
            notify_func,
            tr("watch argument error"),
            tr(
                "Wait timeout must be greater than or equal to 0, "
                "current value: %(value)g",
                value=wait_timeout,
            ),
            hook_status=HOOK_WATCH_STATUS_CONFIG_ERROR,
            hook_detail=(
                f"wait timeout must be greater than or equal to 0: {wait_timeout:g}"
            ),
        )
        return None
    if not _apply_eject_override(config, eject):
        _notify_watch_issue(
            config,
            notify_func,
            tr("watch argument error"),
            tr("Invalid eject option; check --no-eject and related arguments."),
            hook_status=HOOK_WATCH_STATUS_CONFIG_ERROR,
            hook_detail="invalid eject option",
        )
        return None
    if not _preflight(config):
        _notify_watch_issue(
            config,
            notify_func,
            tr("watch preflight failed"),
            tr("Preflight failed; check the terminal log."),
            hook_status=HOOK_WATCH_STATUS_PREFLIGHT_FAILED,
            hook_detail="watch preflight failed",
        )
        return None
    return _WatchRunOptions(
        settings=settings,
        poll_interval=poll_interval,
        wait_timeout=wait_timeout,
    )


def watch_once(
    config: Config,
    *,
    mount_point: Path | None = None,
    timeout: float | None = None,
    interval: float | None = None,
    eject: bool | None = None,
    full_hash: bool = False,
    verify_sample: int | None = None,
    dry_run: bool = False,
    sync_func: Callable[..., SyncResult] | None = None,
    notify_func: Callable[[Notification], None] | None = None,
) -> int:
    """
    等待一张相机卡并同步一次

    Args:
        config: 配置对象
        mount_point: 显式挂载点；传入时只检查该路径
        timeout: 等待超时秒数；``None`` 使用配置值，``0`` 表示无限
        interval: 轮询间隔秒数；``None`` 使用配置值
        eject: 卸载覆盖；``None`` 使用配置，``False`` 不卸载，
            ``True`` 强制尝试卸载
        full_hash: 强制对所有照片计算完整 SHA-256
        verify_sample: 本次滚动校验数量；``None`` 使用配置
        dry_run: 只扫描和分类，不哈希、不上传
        sync_func: 同步函数注入点；``None`` 使用默认的
            :func:`nas_photosync.app.runner.run`，便于测试替换
        notify_func: 通知函数注入点；``None`` 时按配置构建通知器

    Returns:
        进程退出码：0 成功、1 同步失败、2 配置/环境错误、3 等待超时、
        130 用户中断
    """
    options = _prepare_watch_run(
        config,
        timeout=timeout,
        interval=interval,
        eject=eject,
        notify_func=notify_func,
    )
    if options is None:
        return 2
    settings = options.settings
    poll_interval = options.poll_interval
    wait_timeout = options.wait_timeout

    if mount_point is None and config.source_mount_point:
        mount_point = Path(config.source_mount_point).expanduser()

    detector = SDCardDetector()
    policy = "manual" if mount_point is not None else "balanced"

    try:
        candidate = _wait_for_card(
            config,
            detector,
            mount_point=mount_point,
            timeout=wait_timeout,
            interval=poll_interval,
            settle_sec=settings.settle_sec,
            policy=policy,
        )
    except KeyboardInterrupt:
        logger.info("Interrupted by user; exiting watch")
        return 130

    if candidate is None:
        logger.error("Wait timed out; no valid camera SD card detected")
        _notify_watch_issue(
            config,
            notify_func,
            tr("wait timed out"),
            tr(
                "No camera SD card detected after waiting %(seconds)g seconds.",
                seconds=wait_timeout,
            ),
            hook_status=HOOK_WATCH_STATUS_TIMEOUT,
            urgency="normal",
            hook_exit_code=3,
            hook_detail=(
                f"no camera SD card detected after waiting {wait_timeout:g} seconds"
            ),
        )
        return 3

    logger.info("Starting sync: %s", candidate)
    result: SyncResult
    sync = sync_func if sync_func is not None else cast(Callable[..., SyncResult], run)
    try:
        with _sync_lock(config):
            result = sync(
                mount_point=candidate,
                config=config,
                policy=policy,
                full_hash=full_hash,
                verify_sample=verify_sample,
                dry_run=dry_run,
            )
    except LockPathError as exc:
        logger.error("Cannot use local operation lock: %s", exc)
        return 2
    except LockBusyError:
        logger.warning(
            "Another NAS PhotoSync job is running; multi-card/concurrency is "
            "not supported, skipping this insert"
        )
        return 1
    except KeyboardInterrupt:
        logger.info("Interrupted by user; exiting watch")
        return 130

    logger.info("Sync result: %s", result.status.value)
    return result.exit_code
