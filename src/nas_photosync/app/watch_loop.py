"""
``watch --loop`` 常驻流程

用于 NAS 本机或 Docker 容器：等待一张相机卡、同步一次，然后等待卡片移除，
再继续等待下一张卡。与单次 ``watch`` 共享预检、锁、通知和同步函数注入点。
"""

from __future__ import annotations

import logging
import signal
import threading
from collections.abc import Callable
from pathlib import Path
from typing import cast

from nas_photosync.app.config import Config
from nas_photosync.app.config_parsers import _parse_watch_override
from nas_photosync.app.hooks import (
    HOOK_WATCH_STATUS_CONFIG_ERROR,
    HOOK_WATCH_STATUS_PREFLIGHT_FAILED,
    HOOK_WATCH_STATUS_TIMEOUT,
)
from nas_photosync.app.runner import run
from nas_photosync.app.watch import (
    _apply_eject_override,
    _emit_watch_hook,
    _monotonic,
    _notify_watch_issue,
    _preflight,
    _scan_candidates,
    _sleep,
    _sleep_interruptible,
    _sync_lock,
    _wait_for_card,
)
from nas_photosync.core.i18n import tr
from nas_photosync.core.results import SyncResult
from nas_photosync.platforms.locking import LockBusyError, LockPathError
from nas_photosync.platforms.notify import Notification
from nas_photosync.source.detector import SDCardDetector

logger = logging.getLogger(__name__)

# 等待卡片移除时的轮询间隔下限
REMOVAL_POLL_INTERVAL = 0.5


def _wait_for_removal(
    config: Config,
    detector: SDCardDetector,
    mount_point: Path,
    *,
    settle_sec: float,
    interval: float,
    policy: str,
    should_stop: Callable[[], bool],
) -> None:
    """
    等待卡片从候选卷中消失并稳定一段时间

    Args:
        config: 配置对象
        detector: 卡检测器
        mount_point: 已同步的挂载点
        settle_sec: 消失后确认时间
        interval: 轮询间隔
        policy: 识别策略
        should_stop: 停止信号检查
    """
    absent_since: float | None = None
    poll = max(REMOVAL_POLL_INTERVAL, interval)
    while not should_stop():
        # 这里只是轮询"卡是否还在"，命中不需要每秒记一条 INFO
        candidates = _scan_candidates(
            config,
            detector,
            mount_point,
            policy=policy,
            log_detection=False,
        )
        if candidates:
            absent_since = None
        else:
            if absent_since is None:
                absent_since = _monotonic()
                logger.info("Card removed; confirming before waiting for the next one")
            elif _monotonic() - absent_since >= settle_sec:
                return
        if _sleep_interruptible(poll, should_stop, sleep_func=_sleep):
            return


def watch_loop(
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
    max_iterations: int | None = None,
) -> int:
    """
    常驻等待并同步多张卡

    Args:
        config: 配置对象
        mount_point: 显式挂载点；``None`` 时使用配置或自动发现
        timeout: 单次等待超时；``None`` 使用配置
        interval: 轮询间隔；``None`` 使用配置
        eject: 卸载覆盖
        full_hash: 强制全量哈希
        verify_sample: 本次滚动校验数量
        dry_run: 只扫描和分类
        sync_func: 同步函数注入点
        notify_func: 通知函数注入点
        max_iterations: 最大同步次数；``None`` 表示无限（测试可限制）

    Returns:
        进程退出码：0 正常停止、1 同步失败、2 配置/环境错误、3 等待超时、
        130 用户中断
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
        return 2

    poll_interval = (
        settings.poll_interval_sec
        if interval is None
        else _parse_watch_override(interval)
    )
    wait_timeout = (
        settings.timeout_sec if timeout is None else _parse_watch_override(timeout)
    )
    loop_interval = settings.loop_interval_sec
    removed_settle = settings.removed_settle_sec

    if poll_interval is None:
        logger.error("Poll interval must be a finite number within range: %r", interval)
        _emit_watch_hook(
            config,
            status=HOOK_WATCH_STATUS_CONFIG_ERROR,
            exit_code=2,
            detail=f"poll interval must be a finite number within range: {interval!r}",
        )
        return 2
    if wait_timeout is None:
        logger.error("Wait timeout must be a finite number within range: %r", timeout)
        _emit_watch_hook(
            config,
            status=HOOK_WATCH_STATUS_CONFIG_ERROR,
            exit_code=2,
            detail=f"wait timeout must be a finite number within range: {timeout!r}",
        )
        return 2
    if poll_interval <= 0:
        logger.error("Poll interval must be greater than 0: %s", poll_interval)
        _emit_watch_hook(
            config,
            status=HOOK_WATCH_STATUS_CONFIG_ERROR,
            exit_code=2,
            detail=f"poll interval must be greater than 0: {poll_interval:g}",
        )
        return 2
    if wait_timeout < 0:
        logger.error(
            "Wait timeout must be greater than or equal to 0: %s", wait_timeout
        )
        _emit_watch_hook(
            config,
            status=HOOK_WATCH_STATUS_CONFIG_ERROR,
            exit_code=2,
            detail=(
                f"wait timeout must be greater than or equal to 0: {wait_timeout:g}"
            ),
        )
        return 2
    if not _apply_eject_override(config, eject):
        _notify_watch_issue(
            config,
            notify_func,
            tr("watch argument error"),
            tr("Invalid eject option; check --no-eject and related arguments."),
            hook_status=HOOK_WATCH_STATUS_CONFIG_ERROR,
            hook_detail="invalid eject option",
        )
        return 2
    if not _preflight(config):
        _notify_watch_issue(
            config,
            notify_func,
            tr("watch preflight failed"),
            tr("Preflight failed; check the terminal log."),
            hook_status=HOOK_WATCH_STATUS_PREFLIGHT_FAILED,
            hook_detail="watch preflight failed",
        )
        return 2

    if mount_point is None and config.source_mount_point:
        mount_point = Path(config.source_mount_point).expanduser()

    detector = SDCardDetector()
    policy = "manual" if mount_point is not None else "balanced"
    sync = sync_func if sync_func is not None else cast(Callable[..., SyncResult], run)

    stop_requested = False
    stop_code = 0
    stop_signal: int | None = None

    def _handle_stop(signum: int, _frame: object) -> None:
        """只记录停止标志与退出码；不在信号处理器内记录日志，SIGINT 返回 130"""
        nonlocal stop_requested, stop_code, stop_signal
        stop_requested = True
        stop_code = 130 if signum == signal.SIGINT else 0
        stop_signal = signum

    installed: list[tuple[int, object]] = []
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGINT):
            installed.append((sig, signal.signal(sig, _handle_stop)))

    def _should_stop() -> bool:
        """返回是否收到停止信号"""
        return stop_requested

    try:
        iterations = 0
        while not stop_requested:
            candidate = _wait_for_card(
                config,
                detector,
                mount_point=mount_point,
                timeout=wait_timeout,
                interval=poll_interval,
                settle_sec=settings.settle_sec,
                policy=policy,
                should_stop=_should_stop,
            )
            if stop_requested:
                return stop_code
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
                        "no camera SD card detected after waiting "
                        f"{wait_timeout:g} seconds"
                    ),
                )
                return 3

            logger.info("Starting sync: %s", candidate)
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
                    "Another NAS PhotoSync job is running; waiting for the next "
                    "loop iteration"
                )
                if _sleep_interruptible(loop_interval, _should_stop, sleep_func=_sleep):
                    return stop_code
                continue
            except KeyboardInterrupt:
                logger.info("Interrupted by user; exiting watch loop")
                return 130

            logger.info("Sync result: %s", result.status.value)
            iterations += 1
            if max_iterations is not None and iterations >= max_iterations:
                return 0

            _wait_for_removal(
                config,
                detector,
                candidate,
                settle_sec=removed_settle,
                interval=poll_interval,
                policy=policy,
                should_stop=_should_stop,
            )
            if stop_requested:
                return stop_code
            if _sleep_interruptible(loop_interval, _should_stop, sleep_func=_sleep):
                return stop_code

        return stop_code
    finally:
        for signum, previous in installed:
            signal.signal(signum, previous)  # type: ignore[arg-type]
        if stop_requested:
            logger.info(
                "Received signal %s; watch loop exiting with code %s",
                stop_signal,
                stop_code,
            )
