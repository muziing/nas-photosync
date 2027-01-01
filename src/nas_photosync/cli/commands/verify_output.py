"""
``verify-card`` 命令输出

负责把核验结果转换为稳定 JSON schema、本地化状态标签与人类可读报告；
稳定字段名、状态值与 JSON ``detail`` 不翻译。
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.i18n import tr
from nas_photosync.core.verify import (
    CardVerifyResult,
    FileState,
    FileVerdict,
    VerifyMode,
    VerifyVerdict,
)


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


def _verify_issue_payload(item: FileVerdict) -> dict[str, Any]:
    """
    把单个核验问题转换为 JSON 对象

    Args:
        item: 文件判定结果

    Returns:
        稳定的 JSON 字段集合
    """
    return {
        "path": item.relpath,
        "size": item.size,
        "kind": item.kind,
        "state": item.state.value,
        "hash": item.content_hash,
        "ledger_state": item.ledger_state,
        "ledger_event": item.ledger_event,
        "nas_names": list(item.nas_names),
        "detail": item.detail,
    }


def _verify_card_payload(result: CardVerifyResult) -> dict[str, Any]:
    """
    构造 ``verify-card --json`` 的固定 schema

    Args:
        result: 核验结果

    Returns:
        机器可读 JSON 对象
    """
    return {
        "schema_version": 1,
        "status": result.verdict.value,
        "exit_code": result.exit_code,
        "mode": result.mode.value,
        "mount_point": str(result.mount_point) if result.mount_point else None,
        "card_id": result.card_id,
        "identity_source": result.identity_source,
        "card_reliable": result.card_reliable,
        "remote_checked": result.remote_checked,
        "offline": result.offline,
        "strict_ignored": result.strict_ignored,
        "counts": asdict(result.counts),
        "media": asdict(result.media),
        "remote": asdict(result.remote),
        "manifest": asdict(result.manifest),
        "sidecars": {
            "total": result.sidecars.total,
            "extensions": dict(sorted(result.sidecars.extensions.items())),
        },
        "outbox_pending": result.outbox_pending,
        "warnings": list(result.warnings),
        "issues": [_verify_issue_payload(item) for item in result.issues],
        "detail": result.detail,
    }


def _verify_card_error_payload(
    *,
    exit_code: int,
    detail: str,
    mount_point: Path | None = None,
    mode: VerifyMode = VerifyMode.FULL,
    offline: bool = False,
    strict_ignored: bool = False,
) -> dict[str, Any]:
    """
    构造 ``verify-card --json`` 在无法开始核验时的输出

    Args:
        exit_code: 进程退出码
        detail: 英文错误说明
        mount_point: 已解析的挂载点；未知时为 ``None``
        mode: 请求的核验模式
        offline: 是否请求离线模式
        strict_ignored: 是否请求严格 ignored 模式

    Returns:
        与正常结果相同字段集合的 JSON 对象
    """
    result = CardVerifyResult(
        verdict=VerifyVerdict.ERROR,
        mode=mode,
        mount_point=mount_point,
        card_id=None,
        identity_source="unknown",
        card_reliable=False,
        remote_checked=False,
        offline=offline,
        strict_ignored=strict_ignored,
        detail=detail,
    )
    payload = _verify_card_payload(result)
    payload["exit_code"] = exit_code
    return payload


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
