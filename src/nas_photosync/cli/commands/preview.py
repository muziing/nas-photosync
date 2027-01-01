"""
``preview`` 命令

完全离线的本地预览：扫描相机卡、基于本地账本缓存/清单分类，并输出
source → target 预览。不访问 NAS、不构建目标后端、不写任何状态，也不
播放声音、发送通知或触发外部钩子。
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from nas_photosync.app.logging import setup_logging
from nas_photosync.app.services import preview_card
from nas_photosync.cli.commands.preview_output import (
    _preview_payload,
    _print_preview_human,
)
from nas_photosync.cli.context import get_config
from nas_photosync.cli.decorators import _locked
from nas_photosync.cli.output import _print_json
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.i18n import tr
from nas_photosync.core.preview import (
    PREVIEW_DEFAULT_LIMIT,
    PreviewResult,
    PreviewStatus,
)

logger = logging.getLogger(__name__)


@_locked(blocking=True)
def cmd_preview(args: argparse.Namespace) -> int:
    """
    执行本地预览

    Args:
        args: 命令行参数

    Returns:
        退出码：0 预览成功或空卡，1 非相机卡/本地错误，2 参数错误
    """
    config = get_config(args)
    setup_logging(config)
    as_json = bool(getattr(args, "json", False))

    if args.device and args.mount_point:
        detail = "device and --mount-point cannot be used together"
        logger.error("%s", detail)
        result = PreviewResult(
            status=PreviewStatus.ERROR,
            layout=config.photo_layout,
            detail=detail,
        )
        if as_json:
            _print_json(_preview_payload(result, exit_code=2))
        else:
            print(tr("Error: %(error)s", error=escape_control_characters(detail)))
        return 2

    if args.mount_point:
        policy = "manual"
        mount_point: Path | None = Path(args.mount_point).expanduser()
    elif args.device:
        policy = "balanced"
        mount_point = None
    else:
        policy = "strict"
        mount_point = None

    try:
        result = preview_card(
            config,
            device_name=args.device,
            mount_point=mount_point,
            policy=policy,
            full_hash=bool(args.full_hash or args.no_fast_path),
        )
    except Exception as exc:  # noqa: BLE001 - 命令层统一转为结构化结果
        logger.exception("Preview failed")
        result = PreviewResult(
            status=PreviewStatus.ERROR,
            layout=config.photo_layout,
            detail=f"preview failed: {exc}",
        )

    if as_json:
        _print_json(_preview_payload(result))
    else:
        _print_preview_human(
            result,
            limit=int(getattr(args, "limit", PREVIEW_DEFAULT_LIMIT)),
            verbose=bool(getattr(args, "verbose", False)),
        )
    if result.exit_code != 0:
        logger.error("Preview failed: %s", result.detail or result.status.value)
    return result.exit_code
