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
from nas_photosync.cli.context import get_config
from nas_photosync.cli.decorators import _locked
from nas_photosync.cli.output import (
    _print_json,
    _verify_card_error_payload,
    _verify_card_payload,
)
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.i18n import tr
from nas_photosync.core.verify import (
    CardVerifyResult,
    FileState,
    VerifyMode,
    VerifyVerdict,
)

logger = logging.getLogger(__name__)


def _verdict_label(verdict: VerifyVerdict) -> str:
    """
    返回结论的人类可读标签

    Args:
        verdict: 核验结论

    Returns:
        已本地化标签
    """
    if verdict == VerifyVerdict.SAFE:
        return tr("SAFE TO FORMAT")
    if verdict == VerifyVerdict.LIKELY_SAFE:
        return tr("LIKELY SAFE")
    if verdict == VerifyVerdict.NOT_SAFE:
        return tr("NOT SAFE")
    if verdict == VerifyVerdict.INCOMPLETE:
        return tr("INCOMPLETE")
    return tr("ERROR")


def _state_label(state: FileState) -> str:
    """
    返回文件状态的人类可读标签

    Args:
        state: 文件状态

    Returns:
        已本地化标签
    """
    if state == FileState.NOT_UPLOADED:
        return tr("Not uploaded")
    if state == FileState.FORGOTTEN:
        return tr("Forgotten")
    if state == FileState.IGNORED:
        return tr("Ignored")
    if state == FileState.MISSING_ON_NAS:
        return tr("Missing on NAS")
    if state == FileState.REMOTE_SIZE_MISMATCH:
        return tr("Remote size mismatch")
    if state == FileState.OUT_OF_SCOPE:
        return tr("Out of scope")
    if state == FileState.UNREADABLE:
        return tr("Unreadable")
    if state == FileState.CHANGED_DURING_SCAN:
        return tr("Changed during scan")
    if state == FileState.UNVERIFIED:
        return tr("Unverified")
    if state == FileState.PRESENCE_UNKNOWN:
        return tr("Presence unknown")
    if state == FileState.EMPTY:
        return tr("Empty")
    return tr("Unknown")


# 人类可读问题输出顺序
_STATE_ORDER = (
    FileState.NOT_UPLOADED,
    FileState.FORGOTTEN,
    FileState.IGNORED,
    FileState.MISSING_ON_NAS,
    FileState.REMOTE_SIZE_MISMATCH,
    FileState.OUT_OF_SCOPE,
    FileState.UNREADABLE,
    FileState.CHANGED_DURING_SCAN,
    FileState.UNVERIFIED,
    FileState.PRESENCE_UNKNOWN,
    FileState.UNKNOWN,
    FileState.EMPTY,
)


def _mode_label(mode: VerifyMode) -> str:
    """
    返回模式的人类可读标签

    Args:
        mode: 核验模式

    Returns:
        已本地化标签
    """
    if mode == VerifyMode.QUICK:
        return tr("quick (manifest only; content not read)")
    return tr("full (card content hashed now)")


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


def _print_human(result: CardVerifyResult, *, verbose: bool = False) -> None:
    """
    打印人类可读核验报告

    Args:
        result: 核验结果
        verbose: 是否列出全部问题条目
    """
    card_id = result.card_id or tr("unknown")
    print(
        tr(
            "Card: %(path)s (%(id)s)",
            path=escape_control_characters(str(result.mount_point)),
            id=escape_control_characters(card_id),
        )
    )
    print(tr("Mode: %(mode)s", mode=_mode_label(result.mode)))
    print(
        tr(
            "Media: %(total)d (jpg=%(jpg)d, raw=%(raw)d, "
            "heif=%(heif)d, video=%(video)d)",
            total=result.media.total,
            jpg=result.media.jpg,
            raw=result.media.raw,
            heif=result.media.heif,
            video=result.media.video,
        )
    )
    print(tr("Backed up: %(n)d", n=result.counts.backed_up))

    for state in _STATE_ORDER:
        count = getattr(result.counts, state.value)
        if not count:
            continue
        print(tr("%(label)s: %(n)d", label=_state_label(state), n=count))
        items = [item for item in result.issues if item.state == state]
        limit = len(items) if verbose else 20
        for item in items[:limit]:
            print(f"  {escape_control_characters(item.relpath)}")
        if count > min(limit, len(items)):
            print(tr("  ... and %(n)d more", n=count - min(limit, len(items))))

    if result.sidecars.total:
        print(
            tr(
                "Sidecar files: %(n)d (not copied by this tool)",
                n=result.sidecars.total,
            )
        )
    if "videos_disabled_by_config" in result.warnings:
        print(tr("Videos are disabled by media.include_videos."))
    if result.outbox_pending:
        print(
            tr(
                "Pending ledger outbox segments: %(n)d",
                n=result.outbox_pending,
            )
        )
    if "unsupported_present" in result.warnings:
        print(tr("Unsupported files are present and not covered by this tool."))
    if "empty_media_present" in result.warnings:
        print(tr("Zero-byte media files are present."))
    if "manifest_missing" in result.warnings:
        print(tr("Quick mode has no local manifest; run without --quick."))
    if "manifest_unreliable" in result.warnings:
        print(tr("Quick mode cannot trust the card manifest; run without --quick."))
    if "manifest_permissions_untrusted" in result.warnings:
        print(
            tr(
                "Quick mode refused to trust the card manifest because its "
                "permissions or ownership are insecure; run without --quick."
            )
        )
    if "ledger_cache_permissions_untrusted" in result.warnings:
        print(
            tr(
                "Quick mode refused to trust the local ledger cache because "
                "its permissions or ownership are insecure; run without --quick."
            )
        )
    if "remote_size_not_checked" in result.warnings:
        print(tr("The NAS-side file size was not checked."))
    if "remote_content_not_hashed" in result.warnings:
        print(
            tr(
                "NAS check confirms file presence and size only (remote size "
                "confirmation); remote file contents were not re-hashed "
                "(no content hash confirmation). A compromised NAS can forge "
                "both the ledger and its files."
            )
        )

    print(
        tr(
            "Verdict: %(verdict)s",
            verdict=_verdict_label(result.verdict),
        )
    )
    _print_verdict_detail(result)


def _print_verdict_detail(result: CardVerifyResult) -> None:
    """
    打印结论解释与下一步提示

    Args:
        result: 核验结果
    """
    if result.verdict == VerifyVerdict.SAFE:
        print(
            tr("All supported media files in the sync scope are backed up on the NAS.")
        )
        print(
            tr(
                "Scope: sidecar and unsupported files are not covered. "
                "This command never formats or ejects the card."
            )
        )
        return
    if result.verdict == VerifyVerdict.LIKELY_SAFE:
        print(
            tr(
                "This is a limited result. Run without --quick/--offline "
                "for final confirmation before formatting."
            )
        )
        return
    if result.verdict == VerifyVerdict.NOT_SAFE:
        print(
            tr(
                "Some supported media files are not safely backed up. "
                "Do not format this card yet."
            )
        )
        print(
            tr(
                "Next: run `nasphotosync sync` or `nasphotosync restore`, "
                "then verify again."
            )
        )
        return
    if result.verdict == VerifyVerdict.INCOMPLETE:
        print(
            tr(
                "Verification is incomplete; do not treat this card as safe. "
                "Check the NAS connection or file read errors and retry."
            )
        )
        return
    if result.detail:
        print(escape_control_characters(result.detail))
