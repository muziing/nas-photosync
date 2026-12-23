"""平台无关的功能冒烟流程与断言。"""

from __future__ import annotations

import json
from pathlib import Path

from .isolation import mutate_conflict_photo, prepare_cards
from .models import (
    BackendEnv,
    CleanupAction,
    SftpSettings,
    SmokeError,
    WebDavSettings,
)
from .remotes import (
    cleanup_sftp_root,
    cleanup_webdav_root,
    setup_sftp_root,
    setup_webdav_root,
)
from .runner import Runner


def hook_events(path: Path) -> list[str]:
    """读取钩子捕获文件中的事件名列表。"""
    if not path.exists():
        return []
    events: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SmokeError(f"钩子输出不是合法 JSONL: {path}: {exc}") from exc
        if isinstance(payload, dict) and isinstance(payload.get("event"), str):
            events.append(payload["event"])
    return events


def assert_clean_audit(output: str, expected_files: int) -> None:
    """检查 audit --hash 人类输出中的关键统计。"""
    expected_lines = (
        f"NAS files: {expected_files}",
        f"Ledger locations: {expected_files}",
        "Missing: 0",
        "Changed content: 0",
        "Unregistered: 0",
    )
    for line in expected_lines:
        if line not in output:
            raise SmokeError(
                f"audit --hash 输出缺少预期行: {line!r}; 实际输出: {output!r}"
            )


def run_local_checks(runner: Runner, aux: BackendEnv) -> None:
    """执行全局命令、模板配置、反馈诊断与本地预览检查。"""
    cards = prepare_cards(aux.cards_dir)
    config = aux.config_path

    template_config = runner.root / "template" / "config.yaml"
    runner.run_cli(
        "config init 模板生成",
        template_config,
        "config",
        "init",
        "--profile",
        "client-local",
    )
    runner.expect(template_config.is_file(), "config init 未生成配置文件")
    runner.assert_private_mode(template_config, 0o600, "config init 配置文件")
    runner.run_cli(
        "未配置模板 doctor --offline 返回错误",
        template_config,
        "doctor",
        "--offline",
        "--json",
        expect=(1,),
        parse_json=True,
    )

    inspect_camera = runner.run_cli(
        "inspect 识别模拟相机卡",
        config,
        "inspect",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    camera_vol = inspect_camera["volumes"][0]
    runner.expect(
        camera_vol["balanced"]["is_camera"] is True,
        "模拟相机卡 balanced 识别失败",
    )
    runner.expect(
        camera_vol["manual"]["is_camera"] is True,
        "模拟相机卡 manual 识别失败",
    )
    runner.expect(
        camera_vol["balanced"]["media_total"] == 3,
        "模拟相机卡媒体数量不是 3",
    )

    inspect_empty = runner.run_cli(
        "inspect 识别空 DCF 卡",
        config,
        "inspect",
        str(cards["empty"]),
        "--json",
        parse_json=True,
    ).data
    empty_vol = inspect_empty["volumes"][0]
    runner.expect(
        empty_vol["manual"]["is_camera"] is True,
        "空 DCF 卡 manual 识别失败",
    )
    runner.expect(
        empty_vol["balanced"]["reason"] == "empty_dcf_card",
        "空 DCF 卡 balanced 原因不是 empty_dcf_card",
    )

    inspect_usb = runner.run_cli(
        "inspect 忽略普通 U 盘",
        config,
        "inspect",
        str(cards["usb"]),
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    usb_vol = inspect_usb["volumes"][0]
    runner.expect(
        usb_vol["balanced"]["is_camera"] is False,
        "普通 U 盘不应被识别为相机卡",
    )
    runner.expect(
        usb_vol["balanced"]["reason"] == "no_dcim",
        "普通 U 盘拒绝原因不是 no_dcim",
    )

    preview = runner.run_cli(
        "preview 离线预览模拟相机卡",
        config,
        "preview",
        "--mount-point",
        str(cards["camera"]),
        "--json",
        "--limit",
        "0",
        parse_json=True,
    ).data
    runner.expect(preview["status"] == "success", "preview 状态不是 success")
    runner.expect(preview["counts"]["total"] == 3, "preview 总数不是 3")
    runner.expect(preview["counts"]["candidate"] == 3, "preview 候选数不是 3")
    runner.expect(
        not (aux.base_dir / "state" / "cache.db").exists(),
        "preview 不应创建 SQLite 缓存数据库",
    )

    feedback = runner.run_cli(
        "feedback-test --check-only 诊断",
        config,
        "feedback-test",
        "--check-only",
        "--json",
        parse_json=True,
    ).data
    runner.expect(feedback["schema_version"] == 1, "feedback-test schema 版本异常")
    runner.expect(feedback["check_only"] is True, "feedback-test 未标记 check_only")
    runner.expect(feedback["exit_code"] == 0, "feedback-test JSON exit_code 非 0")

    runner.run_cli(
        "watch 无相机卡超时返回 3",
        config,
        "watch",
        "--mount-point",
        str(cards["usb"]),
        "--timeout",
        "1",
        "--interval",
        "0.1",
        "--no-eject",
        expect=(3,),
    )


def _prepare_remote_root(
    runner: Runner,
    cleanup_actions: list[CleanupAction],
    *,
    backend: str,
    sftp: SftpSettings | None,
    sftp_remote_root: str | None,
    webdav: WebDavSettings | None,
    webdav_remote_root: str | None,
) -> None:
    """准备远程后端的隔离根，并登记对应的清理动作。"""
    if backend == "sftp":
        assert sftp is not None and sftp_remote_root is not None
        cleanup_actions.append(
            CleanupAction(
                name=f"sftp:{sftp_remote_root}",
                action=lambda: cleanup_sftp_root(runner, sftp, sftp_remote_root),
            )
        )
        setup_sftp_root(runner, sftp, sftp_remote_root)
    elif backend == "webdav":
        assert webdav is not None and webdav_remote_root is not None
        cleanup_actions.append(
            CleanupAction(
                name=f"webdav:{webdav_remote_root}",
                action=lambda: cleanup_webdav_root(webdav, webdav_remote_root),
            )
        )
        setup_webdav_root(runner, webdav, webdav_remote_root)


def run_backend_flow(
    runner: Runner,
    env: BackendEnv,
    cleanup_actions: list[CleanupAction],
    *,
    backend: str,
    sftp: SftpSettings | None,
    sftp_remote_root: str | None,
    webdav: WebDavSettings | None,
    webdav_remote_root: str | None,
) -> None:
    """执行单个后端的完整用户行为冒烟流程。"""
    cards = prepare_cards(env.cards_dir)
    config = env.config_path
    runner.log(f"\n=== 后端 {backend} ===")
    _prepare_remote_root(
        runner,
        cleanup_actions,
        backend=backend,
        sftp=sftp,
        sftp_remote_root=sftp_remote_root,
        webdav=webdav,
        webdav_remote_root=webdav_remote_root,
    )

    doctor = runner.run_cli(
        f"{backend}: doctor 在线预检",
        config,
        "doctor",
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        doctor["status"] == "ok",
        f"{backend}: doctor 状态不是 ok: {doctor.get('status')}",
    )
    runner.expect(
        doctor["backend"] == backend,
        f"{backend}: doctor 报告后端不一致",
    )

    dry_run = runner.run_cli(
        f"{backend}: sync --dry-run 零写入预演",
        config,
        "sync",
        "--mount-point",
        str(cards["camera"]),
        "--dry-run",
        "--json",
        parse_json=True,
    ).data
    runner.expect(dry_run["exit_code"] == 0, f"{backend}: dry-run 退出码异常")
    runner.expect(dry_run["uploaded"] == 0, f"{backend}: dry-run 不应上传")
    runner.expect(dry_run["failed"] == 0, f"{backend}: dry-run 不应失败")

    sync_first = runner.run_cli(
        f"{backend}: 首次同步 3 张照片",
        config,
        "sync",
        "--mount-point",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(sync_first["status"] == "success", f"{backend}: 首次同步状态异常")
    runner.expect(sync_first["uploaded"] == 3, f"{backend}: 首次同步上传数不是 3")
    runner.expect(sync_first["failed"] == 0, f"{backend}: 首次同步存在失败")
    runner.expect(sync_first["verified"] == 3, f"{backend}: 首次同步哈希核验数不是 3")

    events = hook_events(env.hook_log)
    runner.expect(
        "started" in events and "success" in events,
        f"{backend}: 外部钩子缺少 started/success 事件: {events}",
    )

    status = runner.run_cli(
        f"{backend}: status 统计",
        config,
        "status",
        "--json",
        parse_json=True,
    ).data
    runner.expect(status["status"] == "ok", f"{backend}: status 状态异常")
    runner.expect(
        status["counts"]["processed"] == 3,
        f"{backend}: status processed 不是 3",
    )
    runner.expect(
        status["counts"]["present"] == 3,
        f"{backend}: status present 不是 3",
    )

    verify_full = runner.run_cli(
        f"{backend}: verify-card 完整核验",
        config,
        "verify-card",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        verify_full["status"] == "safe",
        f"{backend}: verify-card 结论不是 safe: {verify_full.get('status')}",
    )
    runner.expect(
        verify_full["counts"]["backed_up"] == 3,
        f"{backend}: verify-card backed_up 不是 3",
    )

    verify_quick = runner.run_cli(
        f"{backend}: verify-card --quick 快速核验",
        config,
        "verify-card",
        str(cards["camera"]),
        "--quick",
        "--json",
        expect=(0, 1),
        parse_json=True,
    ).data
    # 合成卡没有块设备 UUID，清单不可靠时 --quick 必须安全降级为
    # incomplete 而不是给出虚假的 safe 结论。
    runner.expect(
        verify_quick["status"] in {"likely_safe", "safe", "incomplete"},
        f"{backend}: verify-card --quick 结论异常",
    )
    runner.expect(
        verify_quick["manifest"]["used"] is True,
        f"{backend}: verify-card --quick 未使用卡片清单",
    )

    verify_offline = runner.run_cli(
        f"{backend}: verify-card --offline 离线核验",
        config,
        "verify-card",
        str(cards["camera"]),
        "--offline",
        "--json",
        expect=(0, 1),
        parse_json=True,
    ).data
    runner.expect(
        verify_offline["status"] in {"likely_safe", "safe", "incomplete"},
        f"{backend}: verify-card --offline 结论异常",
    )
    runner.expect(
        verify_offline["remote_checked"] is False,
        f"{backend}: verify-card --offline 不应检查远端",
    )

    audit = runner.run_cli(
        f"{backend}: audit --hash 全量审计",
        config,
        "audit",
        "--hash",
    )
    assert_clean_audit(audit.stdout, 3)

    reconcile = runner.run_cli(
        f"{backend}: reconcile 对账",
        config,
        "reconcile",
    )
    runner.expect(
        "Reconcile complete: 3 files found" in reconcile.stdout
        and "present=3" in reconcile.stdout
        and "missing=0" in reconcile.stdout,
        f"{backend}: reconcile 输出异常",
    )

    runner.run_cli(
        f"{backend}: ledger pull 拉取账本",
        config,
        "ledger",
        "pull",
    )
    export_path = env.base_dir / "ledger-export.jsonl"
    runner.run_cli(
        f"{backend}: ledger export 导出本地账本",
        config,
        "ledger",
        "export",
        "--out",
        str(export_path),
    )
    runner.expect(export_path.is_file(), f"{backend}: ledger export 未生成文件")
    runner.expect(export_path.stat().st_size > 0, f"{backend}: ledger export 为空")
    runner.assert_private_mode(export_path, 0o600, "ledger export 输出文件")

    runner.run_cli(
        f"{backend}: rebuild 从本地镜像重建缓存",
        config,
        "rebuild",
        expect=(0,),
    )
    status_rebuilt = runner.run_cli(
        f"{backend}: rebuild 后 status 检查",
        config,
        "status",
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        status_rebuilt["counts"]["processed"] == 3,
        f"{backend}: rebuild 后 processed 不是 3",
    )

    sync_second = runner.run_cli(
        f"{backend}: 二次同步快速跳过",
        config,
        "sync",
        "--mount-point",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        sync_second["uploaded"] == 0 and sync_second["failed"] == 0,
        f"{backend}: 二次同步不应上传或失败",
    )

    runner.run_cli(
        f"{backend}: watch 已有卡片单次同步",
        config,
        "watch",
        "--mount-point",
        str(cards["camera"]),
        "--no-eject",
        "--timeout",
        "5",
    )

    sync_full_hash = runner.run_cli(
        f"{backend}: sync --full-hash 全量哈希检查",
        config,
        "sync",
        "--mount-point",
        str(cards["camera"]),
        "--full-hash",
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        sync_full_hash["uploaded"] == 0 and sync_full_hash["failed"] == 0,
        f"{backend}: --full-hash 不应重新上传或失败",
    )

    sync_empty = runner.run_cli(
        f"{backend}: 空 DCF 卡同步无照片",
        config,
        "sync",
        "--mount-point",
        str(cards["empty"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        sync_empty["uploaded"] == 0 and sync_empty["failed"] == 0,
        f"{backend}: 空卡不应上传或失败",
    )

    usb_events_before = len(hook_events(env.hook_log))
    sync_usb = runner.run_cli(
        f"{backend}: 普通 U 盘良性跳过",
        config,
        "sync",
        "--mount-point",
        str(cards["usb"]),
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    runner.expect(
        sync_usb["status"] == "not_camera_card"
        and sync_usb["uploaded"] == 0
        and sync_usb["failed"] == 0
        and sync_usb["exit_code"] == 1,
        f"{backend}: 普通 U 盘未按非相机卡处理: {sync_usb}",
    )
    runner.expect(
        len(hook_events(env.hook_log)) == usb_events_before,
        f"{backend}: 普通 U 盘不应触发外部钩子",
    )

    sync_duplicate = runner.run_cli(
        f"{backend}: 重复内容去重",
        config,
        "sync",
        "--mount-point",
        str(cards["duplicate"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        sync_duplicate["uploaded"] == 0 and sync_duplicate["failed"] == 0,
        f"{backend}: 重复内容不应上传或失败",
    )

    mutate_conflict_photo(cards["camera"])
    sync_conflict = runner.run_cli(
        f"{backend}: 同名不同内容冲突不覆盖",
        config,
        "sync",
        "--mount-point",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        sync_conflict["uploaded"] == 1 and sync_conflict["failed"] == 0,
        f"{backend}: 冲突同步应只上传 1 张且不失败",
    )

    audit_conflict = runner.run_cli(
        f"{backend}: 冲突后 audit --hash",
        config,
        "audit",
        "--hash",
    )
    assert_clean_audit(audit_conflict.stdout, 4)

    status_conflict = runner.run_cli(
        f"{backend}: 冲突后 status 统计",
        config,
        "status",
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        status_conflict["counts"]["processed"] == 4
        and status_conflict["counts"]["present"] == 4,
        f"{backend}: 冲突后 processed/present 不是 4",
    )

    verify_conflict = runner.run_cli(
        f"{backend}: 冲突后 verify-card",
        config,
        "verify-card",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        verify_conflict["status"] == "safe",
        f"{backend}: 冲突后 verify-card 结论不是 safe",
    )


def run_real_card_checks(
    runner: Runner,
    aux: BackendEnv,
    real_card: Path,
) -> None:
    """对真实 SD 卡执行只读识别、预览与在线 dry-run。"""
    config = aux.config_path
    inspect_real = runner.run_cli(
        "真实卡 inspect 识别",
        config,
        "inspect",
        str(real_card),
        "--json",
        parse_json=True,
    ).data
    volume = inspect_real["volumes"][0]
    runner.expect(
        volume["balanced"]["is_camera"] is True,
        "真实卡 balanced 识别失败",
    )
    runner.expect(
        volume["balanced"]["media_total"] > 0,
        "真实卡未发现媒体文件",
    )
    preview_real = runner.run_cli(
        "真实卡 preview 离线预览",
        config,
        "preview",
        "--mount-point",
        str(real_card),
        "--json",
        "--limit",
        "0",
        parse_json=True,
    ).data
    runner.expect(
        preview_real["status"] == "success",
        "真实卡 preview 状态不是 success",
    )
    runner.expect(
        preview_real["counts"]["total"] > 0,
        "真实卡 preview 总数为 0",
    )
    dry_real = runner.run_cli(
        "真实卡 sync --dry-run 只读预演",
        config,
        "sync",
        "--mount-point",
        str(real_card),
        "--dry-run",
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        dry_real["status"] == "success"
        and dry_real["uploaded"] == 0
        and dry_real["failed"] == 0,
        "真实卡 dry-run 结果异常",
    )
