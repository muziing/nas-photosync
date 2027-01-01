"""
``verify-card`` 命令

只读核验一张相机卡是否已按账本备份到 NAS。命令本身不写卡、不追加账本、
不上传、不卸载；修复动作由 ``sync`` / ``restore`` / ``audit`` 负责。
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from nas_photosync.app.logging import setup_logging
from nas_photosync.app.runtime import TargetConfigError
from nas_photosync.app.services import (
    inspect_card,
    list_candidate_mounts,
    verify_card,
)
from nas_photosync.cli.commands.verify_output import (
    _mode_label as _mode_label,
)
from nas_photosync.cli.commands.verify_output import (
    _print_human as _print_human,
)
from nas_photosync.cli.commands.verify_output import (
    _state_label as _state_label,
)
from nas_photosync.cli.commands.verify_output import (
    _verdict_label as _verdict_label,
)
from nas_photosync.cli.commands.verify_output import (
    _verify_card_error_payload,
    _verify_card_payload,
)
from nas_photosync.cli.context import get_config
from nas_photosync.cli.decorators import _locked
from nas_photosync.cli.output import _print_json
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.i18n import tr
from nas_photosync.core.verify import VerifyMode

logger = logging.getLogger(__name__)


def _resolve_mount(
    args: argparse.Namespace,
) -> tuple[Path | None, int, str, str]:
    """
    解析要核验的挂载点

    Args:
        args: 命令行参数

    Returns:
        ``(挂载点, 退出码, 本地化错误信息, 英文诊断信息)``；成功时退出码为 0
    """
    if args.path:
        path = Path(args.path).expanduser()
        if not path.exists():
            return (
                None,
                2,
                tr("Error: path does not exist: %(path)s", path=path),
                f"path does not exist: {path}",
            )
        if not path.is_dir():
            return (
                None,
                2,
                tr("Error: not a directory: %(path)s", path=path),
                f"not a directory: {path}",
            )
        verdict = inspect_card(path, policy="balanced", include_videos=True)
        if not verdict.is_camera:
            return (
                None,
                1,
                tr("Error: not a camera card: %(path)s", path=path),
                f"not a camera card: {path}",
            )
        return path, 0, "", ""

    candidates = list_candidate_mounts()
    camera = [
        path
        for path in candidates
        if inspect_card(path, policy="balanced", include_videos=True).is_camera
    ]
    if not camera:
        return (
            None,
            1,
            tr("No camera SD card detected"),
            "no camera card detected",
        )
    if len(camera) > 1:
        joined = ", ".join(str(path) for path in camera)
        return (
            None,
            2,
            tr(
                "Multiple camera cards found; specify a path: %(paths)s",
                paths=joined,
            ),
            f"Multiple camera cards found: {joined}",
        )
    return camera[0], 0, "", ""


def _fail(
    args: argparse.Namespace,
    message: str,
    detail: str,
    code: int,
    mount: Path | None,
) -> int:
    """
    输出失败信息

    Args:
        args: 命令行参数
        message: 人类可读错误
        detail: 稳定的英文诊断信息
        code: 退出码
        mount: 已解析的挂载点；可能为 ``None``

    Returns:
        退出码
    """
    if getattr(args, "json", False):
        _print_json(
            _verify_card_error_payload(
                exit_code=code,
                detail=detail,
                mount_point=mount,
                mode=VerifyMode.QUICK if args.quick else VerifyMode.FULL,
                offline=bool(args.offline),
                strict_ignored=bool(args.strict_ignored),
            )
        )
    else:
        print(escape_control_characters(message))
    return code


@_locked(blocking=True)
def cmd_verify_card(args: argparse.Namespace) -> int:
    """只读核验相机卡是否已安全备份"""
    config = get_config(args)
    setup_logging(config)

    mount, code, message, detail = _resolve_mount(args)
    if mount is None:
        return _fail(args, message, detail, code, None)

    mode = VerifyMode.QUICK if args.quick else VerifyMode.FULL
    try:
        result = verify_card(
            config,
            mount_point=mount,
            mode=mode,
            offline=bool(args.offline),
            strict_ignored=bool(args.strict_ignored),
        )
    except TargetConfigError as exc:
        # 配置校验失败属于用户可修正错误：返回用法/配置退出码 2，
        # 不把堆栈或底层异常链暴露给用户。
        logger.error("Invalid target configuration: %s", exc)
        return _fail(
            args,
            tr("Error: cannot verify card: %(error)s", error=exc),
            f"verify-card failed: {exc}",
            2,
            mount,
        )
    except Exception as exc:  # noqa: BLE001 - 命令层统一转成结构化结果
        logger.exception("verify-card failed")
        return _fail(
            args,
            tr("Error: cannot verify card: %(error)s", error=exc),
            f"verify-card failed: {exc}",
            1,
            mount,
        )

    if getattr(args, "json", False):
        _print_json(_verify_card_payload(result))
    else:
        _print_human(result, verbose=bool(getattr(args, "verbose", False)))
    return result.exit_code
