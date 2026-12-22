"""
外部命令钩子调度

把同步结果映射为稳定事件，并通过 stdin JSON 和环境变量触发用户配置的
外部命令。钩子用于无头通知推送、同步后触发相册扫描等集成动作，不内置
任何第三方服务适配器。
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from nas_photosync.app.config import Config
from nas_photosync.app.config_models import HookCommandSettings
from nas_photosync.core.events import utc_now_iso
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.core.version import __version__
from nas_photosync.ledger.client import load_or_create_host_id
from nas_photosync.platforms.command import CommandOutcome, run_hook_command

logger = logging.getLogger(__name__)

# 外部钩子事件名；作为稳定契约，不随界面语言翻译
HOOK_EVENT_SUCCESS = "success"
HOOK_EVENT_NO_PHOTOS = "no_photos"
HOOK_EVENT_PARTIAL = "partial"
HOOK_EVENT_FAILURE = "failure"
HOOK_EVENT_DRY_RUN = "dry_run"
HOOK_EVENT_STARTED = "started"
HOOK_EVENT_EJECTED = "ejected"

# watch 控制流失败写入 JSON status 的稳定值
HOOK_WATCH_STATUS_CONFIG_ERROR = "watch_config_error"
HOOK_WATCH_STATUS_PREFLIGHT_FAILED = "watch_preflight_failed"
HOOK_WATCH_STATUS_TIMEOUT = "watch_timeout"

# 日志中 stderr/错误文本的最大记录长度，避免刷屏
MAX_HOOK_LOG_CHARS = 2000


def classify_sync_event(result: SyncResult, *, dry_run: bool = False) -> str | None:
    """
    把同步结果分类为外部钩子事件

    良性跳过不产生事件；dry-run 只产生 ``dry_run`` 事件，避免普通的成功或
    失败订阅在只扫描模式下被误触发。

    Args:
        result: 同步结果
        dry_run: 是否为只扫描不上传的 dry-run

    Returns:
        事件名；不应触发钩子时返回 ``None``
    """
    if result.benign:
        return None
    if dry_run:
        return HOOK_EVENT_DRY_RUN
    if result.status in {SyncStatus.SUCCESS, SyncStatus.NO_PHOTOS}:
        if result.uploaded > 0:
            return HOOK_EVENT_SUCCESS
        return HOOK_EVENT_NO_PHOTOS
    if result.uploaded > 0:
        return HOOK_EVENT_PARTIAL
    return HOOK_EVENT_FAILURE


def _stringify(value: Any) -> str:
    """把 JSON 字段转换为环境变量字符串"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _build_environment(payload: dict[str, Any]) -> dict[str, str]:
    """
    构造子进程环境变量

    Args:
        payload: 结构化事件载荷

    Returns:
        继承当前环境并附加 ``NASPHOTOSYNC_*`` 字段的映射
    """
    env = dict(os.environ)
    env.update(
        {
            "NASPHOTOSYNC_EVENT": _stringify(payload["event"]),
            "NASPHOTOSYNC_STATUS": _stringify(payload["status"]),
            "NASPHOTOSYNC_EXIT_CODE": _stringify(payload["exit_code"]),
            "NASPHOTOSYNC_DRY_RUN": _stringify(payload["dry_run"]),
            "NASPHOTOSYNC_BENIGN": _stringify(payload["benign"]),
            "NASPHOTOSYNC_UPLOADED": _stringify(payload["uploaded"]),
            "NASPHOTOSYNC_FAILED": _stringify(payload["failed"]),
            "NASPHOTOSYNC_MOUNT_POINT": _stringify(payload["mount_point"]),
            "NASPHOTOSYNC_HOST_ID": _stringify(payload["host_id"]),
            "NASPHOTOSYNC_VERSION": _stringify(payload["version"]),
        }
    )
    return env


def _truncate_output(text: str) -> str:
    """截断日志用文本，避免超长输出刷屏"""
    stripped = text.strip()
    if len(stripped) <= MAX_HOOK_LOG_CHARS:
        return stripped
    return stripped[:MAX_HOOK_LOG_CHARS] + "..."


def _sync_payload(
    result: SyncResult,
    event: str,
    *,
    dry_run: bool,
    host_id: str,
    version: str,
) -> dict[str, Any]:
    """
    构造同步结果事件载荷

    Args:
        result: 同步结果
        event: 已分类的事件名
        dry_run: 是否为 dry-run
        host_id: 本机账本主机标识
        version: 程序版本

    Returns:
        JSON 可序列化的载荷字典
    """
    return {
        "event": event,
        "status": result.status.value,
        "exit_code": result.exit_code,
        "dry_run": dry_run,
        "benign": result.benign,
        "uploaded": result.uploaded,
        "failed": result.failed,
        "verified": result.verified,
        "size_only": result.size_only,
        "verification_mode": result.verification_mode,
        "mount_point": str(result.mount_point)
        if result.mount_point is not None
        else None,
        "device": result.device,
        "detail": result.detail,
        "host_id": host_id,
        "version": version,
        "time": utc_now_iso(),
    }


def _watch_failure_payload(
    *,
    status: str,
    exit_code: int,
    detail: str,
    host_id: str,
    version: str,
) -> dict[str, Any]:
    """
    构造 watch 控制流失败事件载荷

    Args:
        status: 稳定的 watch 控制流状态名
        exit_code: watch 将返回的退出码
        detail: 英文技术细节
        host_id: 本机账本主机标识
        version: 程序版本

    Returns:
        JSON 可序列化的载荷字典
    """
    return {
        "event": HOOK_EVENT_FAILURE,
        "status": status,
        "exit_code": exit_code,
        "dry_run": False,
        "benign": False,
        "uploaded": 0,
        "failed": 0,
        "verified": 0,
        "size_only": 0,
        "verification_mode": "off",
        "mount_point": None,
        "device": None,
        "detail": detail,
        "host_id": host_id,
        "version": version,
        "time": utc_now_iso(),
    }


def _lifecycle_payload(
    event: str,
    *,
    mount_point: Path,
    device: str | None,
    host_id: str,
    version: str,
) -> dict[str, Any]:
    """
    构造生命周期事件载荷

    生命周期事件沿用同步结果事件的完整字段集合，避免为 ``started`` /
    ``ejected`` 维护第二套 schema；计数为 0，校验模式为 ``off``，不属于
    dry-run 或良性跳过。

    Args:
        event: 生命周期事件名（``started`` 或 ``ejected``）
        mount_point: 实际处理的相机卡挂载点
        device: 显式提供的设备名；未提供时为 ``None``
        host_id: 本机账本主机标识
        version: 程序版本

    Returns:
        JSON 可序列化的载荷字典
    """
    return {
        "event": event,
        "status": event,
        "exit_code": 0,
        "dry_run": False,
        "benign": False,
        "uploaded": 0,
        "failed": 0,
        "verified": 0,
        "size_only": 0,
        "verification_mode": "off",
        "mount_point": str(mount_point),
        "device": device,
        "detail": "",
        "host_id": host_id,
        "version": version,
        "time": utc_now_iso(),
    }


class HookDispatcher:
    """按已校验配置触发匹配事件的外部命令"""

    def __init__(
        self,
        hooks: Sequence[HookCommandSettings],
        *,
        host_id: str,
        version: str = __version__,
    ) -> None:
        """
        初始化调度器

        Args:
            hooks: 已校验的钩子配置序列
            host_id: 写入事件载荷的主机标识
            version: 写入事件载荷的程序版本
        """
        self.hooks = tuple(hooks)
        self.host_id = host_id
        self.version = version

    def emit_sync_result(self, result: SyncResult, *, dry_run: bool = False) -> None:
        """
        根据同步结果触发匹配的外部命令

        Args:
            result: 同步结果
            dry_run: 是否为 dry-run
        """
        event = classify_sync_event(result, dry_run=dry_run)
        if event is None:
            return
        payload = _sync_payload(
            result,
            event,
            dry_run=dry_run,
            host_id=self.host_id,
            version=self.version,
        )
        self._dispatch(event, payload)

    def emit_started(self, *, mount_point: Path, device: str | None) -> None:
        """
        触发相机卡同步开始事件

        Args:
            mount_point: 实际处理的相机卡挂载点
            device: 显式提供的设备名；未提供时为 ``None``
        """
        payload = _lifecycle_payload(
            HOOK_EVENT_STARTED,
            mount_point=mount_point,
            device=device,
            host_id=self.host_id,
            version=self.version,
        )
        self._dispatch(HOOK_EVENT_STARTED, payload)

    def emit_ejected(self, *, mount_point: Path, device: str | None) -> None:
        """
        触发相机卡自动卸载完成事件

        Args:
            mount_point: 已实际卸载的相机卡挂载点
            device: 显式提供的设备名；未提供时为 ``None``
        """
        payload = _lifecycle_payload(
            HOOK_EVENT_EJECTED,
            mount_point=mount_point,
            device=device,
            host_id=self.host_id,
            version=self.version,
        )
        self._dispatch(HOOK_EVENT_EJECTED, payload)

    def emit_watch_failure(
        self,
        *,
        status: str,
        exit_code: int,
        detail: str = "",
    ) -> None:
        """
        触发 watch 控制流失败事件

        Args:
            status: 稳定的 watch 控制流状态名
            exit_code: watch 将返回的退出码
            detail: 英文技术细节
        """
        payload = _watch_failure_payload(
            status=status,
            exit_code=exit_code,
            detail=detail,
            host_id=self.host_id,
            version=self.version,
        )
        self._dispatch(HOOK_EVENT_FAILURE, payload)

    def _dispatch(self, event: str, payload: dict[str, Any]) -> None:
        """
        串行执行订阅了指定事件的命令

        Args:
            event: 事件名
            payload: 事件载荷
        """
        matching = [
            (index, hook)
            for index, hook in enumerate(self.hooks, start=1)
            if event in hook.events
        ]
        if not matching:
            return
        # stdin 保持纯 ASCII 安全：Windows PowerShell 5.1 从管道读取时按 OEM
        # 代码页解码，非 ASCII 字符会被错误解码；标准 JSON 解析器会把
        # \uXXXX 转义还原为原文。
        stdin_text = json.dumps(payload, ensure_ascii=True) + "\n"
        env = _build_environment(payload)
        for index, hook in matching:
            try:
                outcome = run_hook_command(
                    hook.command,
                    stdin_text=stdin_text,
                    env=env,
                    timeout_sec=hook.timeout_sec,
                )
            except Exception as exc:  # noqa: BLE001 - 钩子异常不得影响同步
                logger.warning(
                    "Hook #%s (%s) raised an unexpected error for event %s: %s",
                    index,
                    os.path.basename(hook.command[0]),
                    event,
                    _truncate_output(str(exc)),
                )
                continue
            self._log_outcome(
                index,
                event,
                hook.command[0],
                hook.timeout_sec,
                outcome,
            )

    def _log_outcome(
        self,
        index: int,
        event: str,
        command: str,
        timeout_sec: float,
        outcome: CommandOutcome,
    ) -> None:
        """
        记录一次钩子执行结果

        Args:
            index: 钩子在配置中的序号（从 1 开始）
            event: 触发事件
            command: 命令的可执行部分
            timeout_sec: 该钩子的超时秒数
            outcome: 执行结果
        """
        executable = os.path.basename(command)
        if outcome.succeeded:
            logger.debug(
                "Hook #%s (%s) succeeded for event %s", index, executable, event
            )
            return
        if outcome.timed_out:
            logger.warning(
                "Hook #%s (%s) timed out after %.1f seconds for event %s",
                index,
                executable,
                timeout_sec,
                event,
            )
        elif outcome.error:
            logger.warning(
                "Hook #%s (%s) failed to start for event %s: %s",
                index,
                executable,
                event,
                _truncate_output(outcome.error),
            )
        else:
            logger.warning(
                "Hook #%s (%s) exited with code %s for event %s",
                index,
                executable,
                outcome.returncode,
                event,
            )
        if outcome.stderr.strip():
            logger.debug("Hook #%s stderr: %s", index, _truncate_output(outcome.stderr))


def build_hook_dispatcher(
    config: Config,
    *,
    host_id: str | None = None,
) -> HookDispatcher:
    """
    按配置构建外部命令钩子调度器

    只有配置了至少一条有效钩子时才解析或生成主机标识，避免未启用钩子时
    对本地状态目录产生额外访问。

    Args:
        config: 配置对象
        host_id: 已解析的主机标识；为空时按配置读取或自动生成

    Returns:
        :class:`HookDispatcher` 实例
    """
    hooks = config.hook_command_settings()
    if not hooks:
        return HookDispatcher((), host_id="")
    resolved_host_id = host_id
    if resolved_host_id is None:
        resolved_host_id = load_or_create_host_id(
            config.ledger_local_dir, config.ledger_host_id
        )
    return HookDispatcher(hooks, host_id=resolved_host_id)


def emit_sync_result_hooks(
    config: Config,
    result: SyncResult,
    *,
    dry_run: bool,
    host_id: str | None = None,
) -> None:
    """
    根据同步结果触发外部命令钩子

    Args:
        config: 配置对象
        result: 同步结果
        dry_run: 是否为 dry-run
        host_id: 已解析的主机标识
    """
    dispatcher = build_hook_dispatcher(config, host_id=host_id)
    dispatcher.emit_sync_result(result, dry_run=dry_run)


def emit_ejected_hooks(
    config: Config,
    result: SyncResult,
    *,
    host_id: str | None = None,
    device: str | None = None,
) -> None:
    """
    在同步结果事件之后触发 ``ejected`` 外部命令钩子

    只有同步流水线实际成功自动卸载相机卡（``result.ejected`` 为真）时才
    触发；卸载失败、``source.eject: never``、dry-run 与 Windows 均为假。

    Args:
        config: 配置对象
        result: 同步结果，需包含挂载点与 ejected 状态
        host_id: 已解析的主机标识
        device: 优先使用的设备名；为 ``None`` 时回退到 ``result.device``
    """
    if not result.ejected or result.mount_point is None:
        return
    dispatcher = build_hook_dispatcher(config, host_id=host_id)
    dispatcher.emit_ejected(
        mount_point=result.mount_point,
        device=device if device is not None else result.device,
    )


def emit_watch_failure_hooks(
    config: Config,
    *,
    status: str,
    exit_code: int,
    detail: str = "",
) -> None:
    """
    触发 watch 控制流失败事件的外部命令钩子

    Args:
        config: 配置对象
        status: 稳定的 watch 控制流状态名
        exit_code: watch 将返回的退出码
        detail: 英文技术细节
    """
    dispatcher = build_hook_dispatcher(config)
    dispatcher.emit_watch_failure(
        status=status,
        exit_code=exit_code,
        detail=detail,
    )
