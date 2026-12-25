"""平台无关的功能冒烟流程与断言。"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from .isolation import (
    add_card_photo,
    mutate_conflict_photo,
    prepare_cards,
    write_config_variant,
)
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
    snapshot_sftp_tree,
    snapshot_webdav_tree,
)
from .runner import Runner


def hook_records(path: Path) -> list[dict[str, Any]]:
    """读取钩子捕获文件中的完整 JSONL 载荷列表。"""
    if not path.exists():
        return []
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SmokeError(f"钩子输出不是合法 JSONL: {path}: {exc}") from exc
        if isinstance(payload, dict) and isinstance(payload.get("event"), str):
            records.append(payload)
    return records


def hook_events(path: Path) -> list[str]:
    """读取钩子捕获文件中的事件名列表。"""
    return [str(record["event"]) for record in hook_records(path)]


def _file_digest(path: Path) -> str:
    """计算小文件的 SHA-256 摘要，用于零写入快照比较。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sqlite_row_snapshot(path: Path) -> dict[str, str]:
    """以各表非零行数表示 SQLite 缓存的业务内容，忽略纯建表差异。"""
    result: dict[str, str] = {}
    if not path.is_file():
        return result
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return result
    try:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        ]
        for table in sorted(tables):
            try:
                count = connection.execute(
                    f'SELECT COUNT(*) FROM "{table.replace(chr(34), chr(34) * 2)}"'
                ).fetchone()[0]
            except sqlite3.Error:
                continue
            if isinstance(count, int) and count > 0:
                result[f"{path.name}:{table}"] = str(count)
    finally:
        connection.close()
    return result


def snapshot_local_state(env: BackendEnv) -> dict[str, str]:
    """
    收集单个后端本地隔离目录中的业务状态快照。

    覆盖本地目标照片/账本目录、状态/outbox/清单/缓存与钩子日志；忽略
    运行期必然创建或更新元数据的锁文件、日志文件与 SQLite 缓存表结构，
    但以表行数记录缓存中的业务数据，用于验证零写入行为。
    """
    snapshot: dict[str, str] = {}
    ignored_state_names = {"cache.db", "nas-photosync.lock"}
    for area in ("photos", "ledger", "state", "cache"):
        root = env.base_dir / area
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            relative = path.relative_to(env.base_dir).as_posix()
            if area == "state" and (
                path.name in ignored_state_names or path.name.startswith("cache.db-")
            ):
                continue
            snapshot[relative] = f"{path.stat().st_size}:{_file_digest(path)}"
    cache_db = env.base_dir / "state" / "cache.db"
    for key, value in _sqlite_row_snapshot(cache_db).items():
        snapshot[f"sqlite:{key}"] = value
    if env.hook_log.is_file():
        snapshot["hook-events.jsonl"] = (
            f"{env.hook_log.stat().st_size}:{_file_digest(env.hook_log)}"
        )
    return snapshot


def snapshot_backend_state(
    env: BackendEnv,
    *,
    backend: str,
    sftp: SftpSettings | None,
    sftp_remote_root: str | None,
    webdav: WebDavSettings | None,
    webdav_remote_root: str | None,
) -> dict[str, str]:
    """返回本地状态与远程隔离根目录合并后的完整业务快照。"""
    snapshot = snapshot_local_state(env)
    if backend == "sftp":
        assert sftp is not None and sftp_remote_root is not None
        for entry in snapshot_sftp_tree(sftp, sftp_remote_root):
            snapshot[f"remote:{entry}"] = ""
    elif backend == "webdav":
        assert webdav is not None and webdav_remote_root is not None
        for entry in snapshot_webdav_tree(webdav, webdav_remote_root):
            snapshot[f"remote:{entry}"] = ""
    return snapshot


def assert_snapshot_equal(
    before: dict[str, str],
    after: dict[str, str],
    label: str,
) -> None:
    """断言操作前后快照完全一致，失败时报告具体差异。"""
    if before == after:
        return
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(
        key for key in set(before) & set(after) if before[key] != after[key]
    )
    raise SmokeError(
        f"{label} 发生业务写入: added={added}, removed={removed}, changed={changed}"
    )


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


def _run_config_checks(runner: Runner, config: Path) -> None:
    """执行配置模板、覆盖保护、迁移、非 UTF-8 与参数错误检查。"""
    import yaml

    template_dir = runner.root / "template"
    template_config = template_dir / "config.yaml"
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

    original_template = template_config.read_bytes()
    refused = runner.run_cli(
        "config init 已有配置默认拒绝覆盖",
        template_config,
        "config",
        "init",
        "--profile",
        "client-local",
        expect=(2,),
    )
    runner.expect(
        "already exists" in refused.stdout,
        "config init 已有配置未报告拒绝原因",
    )
    runner.expect(
        template_config.read_bytes() == original_template,
        "config init 拒绝覆盖时仍改动了配置",
    )

    doctor_payload = runner.run_cli(
        "未配置模板 doctor --offline 返回错误",
        template_config,
        "doctor",
        "--offline",
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    runner.expect(
        doctor_payload["status"] == "error",
        "未配置模板 doctor status 不是 error",
    )
    required = [
        check
        for check in doctor_payload.get("checks", [])
        if check.get("name") == "required_fields"
    ]
    runner.expect(
        bool(required)
        and required[0].get("status") == "error"
        and "destination.local.photos_dir" in str(required[0].get("detail")),
        "doctor 未明确报告必填字段缺失",
    )

    profiles_dir = template_dir / "profiles"
    expected_backends = {
        "client-sftp": "sftp",
        "client-webdav": "webdav",
        "nas-docker": "local",
    }
    for profile, expected_backend in expected_backends.items():
        path = profiles_dir / f"{profile}.yaml"
        runner.run_cli(
            f"config init 生成 {profile} 模板",
            path,
            "config",
            "init",
            "--profile",
            profile,
        )
        runner.expect(path.is_file(), f"config init 未生成 {profile} 模板")
        runner.assert_private_mode(path, 0o600, f"{profile} 模板")
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        runner.expect(
            loaded.get("destination", {}).get("backend") == expected_backend,
            f"{profile} 模板后端不是 {expected_backend}",
        )
        if profile == "nas-docker":
            runner.expect(
                loaded["destination"]["local"]["photos_dir"] == "/photos"
                and loaded["destination"]["local"]["ledger_dir"] == "/ledger"
                and loaded["source"]["scan_roots"] == ["/cards"]
                and loaded["source"]["watch"]["loop"] is True
                and loaded["state"]["dir"] == "/state"
                and loaded["cache"]["dir"] == "/cache",
                "nas-docker 模板容器路径或循环配置异常",
            )

    force_config = profiles_dir / "force.yaml"
    runner.run_cli(
        "config init 准备 --force 目标",
        force_config,
        "config",
        "init",
        "--profile",
        "client-local",
    )
    force_data = yaml.safe_load(force_config.read_text(encoding="utf-8"))
    force_data["language"] = "zh-Hans"
    force_config.write_text(
        yaml.safe_dump(force_data, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    runner.run_cli(
        "config init --force 覆盖并保留其它字段",
        force_config,
        "config",
        "init",
        "--profile",
        "client-webdav",
        "--force",
    )
    forced = yaml.safe_load(force_config.read_text(encoding="utf-8"))
    runner.expect(
        forced.get("destination", {}).get("backend") == "webdav"
        and forced.get("language") == "zh-Hans",
        "config init --force 未按 profile 更新或丢失已有字段",
    )

    interactive_path = profiles_dir / "interactive.yaml"
    runner.run_cli(
        "config init --interactive 在非 TTY 返回 2",
        interactive_path,
        "config",
        "init",
        "--interactive",
        expect=(2,),
    )
    runner.expect(not interactive_path.exists(), "非 TTY 交互配置不应创建文件")

    legacy_config = profiles_dir / "legacy.yaml"
    legacy_text = (
        "nas:\n  host: legacy.host\nphotos:\n  root: /legacy/photos\n"
        "ledger:\n  remote_path: /legacy/ledger\n"
    )
    legacy_config.write_text(legacy_text, encoding="utf-8")
    dry_migrate = runner.run_cli(
        "config migrate --dry-run 只报告不写入",
        legacy_config,
        "config",
        "migrate",
        "--dry-run",
    )
    runner.expect(
        "Would migrate" in dry_migrate.stdout,
        "config migrate --dry-run 未报告待迁移",
    )
    runner.expect(
        legacy_config.read_text(encoding="utf-8") == legacy_text,
        "config migrate --dry-run 修改了原文件",
    )
    migrate = runner.run_cli(
        "config migrate 写回 v2 并保留备份",
        legacy_config,
        "config",
        "migrate",
    )
    runner.expect(
        "Migrated config" in migrate.stdout,
        "config migrate 未报告迁移完成",
    )
    backup = legacy_config.with_suffix(".yaml.bak")
    runner.expect(backup.is_file(), "config migrate 未生成备份文件")
    runner.assert_private_mode(backup, 0o600, "config migrate 备份文件")
    migrated = yaml.safe_load(legacy_config.read_text(encoding="utf-8"))
    runner.expect(
        migrated.get("config_version") == 2
        and migrated.get("destination", {}).get("sftp", {}).get("host") == "legacy.host"
        and migrated.get("destination", {}).get("photos_root") == "/legacy/photos"
        and migrated.get("destination", {}).get("ledger_root") == "/legacy/ledger",
        "config migrate 迁移结果字段异常",
    )
    already_v2 = runner.run_cli(
        "config migrate 已迁移配置保持幂等",
        legacy_config,
        "config",
        "migrate",
    )
    runner.expect(
        "already v2" in already_v2.stdout,
        "config migrate 对已是 v2 的配置未报告无需迁移",
    )

    invalid_config = profiles_dir / "invalid-utf16.yaml"
    invalid_bytes = "config_version: 2\n".encode("utf-16")
    invalid_config.write_bytes(invalid_bytes)
    invalid_result = runner.run_cli(
        "非法 UTF-16 配置返回 2 且不打印堆栈",
        invalid_config,
        "status",
        expect=(2,),
    )
    invalid_output = invalid_result.stdout + invalid_result.stderr
    runner.expect(
        "UTF-8" in invalid_output and "Traceback" not in invalid_output,
        "非法编码配置未给出 UTF-8 提示或泄漏堆栈",
    )
    runner.expect(
        invalid_config.read_bytes() == invalid_bytes,
        "非法编码配置在错误返回后被改写",
    )

    runner.run_cli(
        "非法 --verify-sample 参数返回 2",
        config,
        "sync",
        "--verify-sample",
        "-1",
        "--json",
        expect=(2,),
    )


def run_local_checks(runner: Runner, aux: BackendEnv) -> None:
    """执行全局命令、模板配置、反馈诊断与本地预览检查。"""
    cards = prepare_cards(aux.cards_dir)
    config = aux.config_path
    _run_config_checks(runner, config)

    # 所有全局检查都运行在含空格/非 ASCII 的 aux 目录中，覆盖跨平台路径处理。
    camera_path_text = str(cards["camera"]) + os.sep
    inspect_camera = runner.run_cli(
        "inspect 识别模拟相机卡",
        config,
        "inspect",
        camera_path_text,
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

    inspect_rich = runner.run_cli(
        "inspect 识别 JPG/HEIF/视频/侧车混合卡",
        config,
        "inspect",
        str(cards["rich"]),
        "--json",
        parse_json=True,
    ).data
    rich_vol = inspect_rich["volumes"][0]["balanced"]
    runner.expect(
        rich_vol["is_camera"] is True
        and rich_vol["media_total"] == 3
        and rich_vol["jpg_count"] == 1
        and rich_vol["heif_count"] == 1
        and rich_vol["video_count"] == 1
        and rich_vol["sidecar_count"] == 1
        and rich_vol["videos_enabled"] is True,
        f"混合媒体卡 inspect 统计异常: {rich_vol}",
    )

    no_video_config = runner.root / "template" / "no-video.yaml"
    write_config_variant(
        config,
        no_video_config,
        include_videos=False,
    )
    inspect_no_video = runner.run_cli(
        "inspect 混合卡遵循 media.include_videos=false",
        no_video_config,
        "inspect",
        str(cards["rich"]),
        "--json",
        parse_json=True,
    ).data
    no_video_vol = inspect_no_video["volumes"][0]["balanced"]
    runner.expect(
        no_video_vol["videos_enabled"] is False
        and no_video_vol["media_total"] == 2
        and no_video_vol["heif_count"] == 1
        and no_video_vol["video_count"] == 1,
        f"关闭视频后 inspect 统计异常: {no_video_vol}",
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

    preview_rich = runner.run_cli(
        "preview 离线预览混合媒体卡",
        config,
        "preview",
        "--mount-point",
        str(cards["rich"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        preview_rich["status"] == "success"
        and preview_rich["counts"]["total"] == 3
        and preview_rich["counts"]["candidate"] == 3,
        "混合媒体卡 preview 统计异常",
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

    verify_usb = runner.run_cli(
        "verify-card 拒绝普通 U 盘并输出 error",
        config,
        "verify-card",
        str(cards["usb"]),
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    runner.expect(
        verify_usb["status"] == "error"
        and verify_usb["exit_code"] == 1
        and "camera card" in verify_usb["detail"],
        f"verify-card 非相机卡错误结构异常: {verify_usb}",
    )
    verify_missing = runner.run_cli(
        "verify-card 缺失路径返回用法错误 2",
        config,
        "verify-card",
        str(runner.root / "missing-verify-path"),
        "--json",
        expect=(2,),
        parse_json=True,
    ).data
    runner.expect(
        verify_missing["status"] == "error"
        and verify_missing["exit_code"] == 2
        and "does not exist" in verify_missing["detail"],
        f"verify-card 缺失路径错误结构异常: {verify_missing}",
    )
    verify_incomplete = runner.run_cli(
        "verify-card --quick 在未初始化清单时返回 incomplete",
        config,
        "verify-card",
        str(cards["camera"]),
        "--quick",
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    runner.expect(
        verify_incomplete["status"] == "incomplete"
        and verify_incomplete["exit_code"] == 1
        and verify_incomplete["manifest"]["used"] is False
        and verify_incomplete["counts"]["unverified"] == 3,
        f"verify-card --quick 未初始化清单结论异常: {verify_incomplete}",
    )
    verify_outside = runner.run_cli(
        "verify-card 报告 DCIM 外媒体 out_of_scope",
        config,
        "verify-card",
        str(cards["outside"]),
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    runner.expect(
        verify_outside["status"] == "not_safe"
        and verify_outside["exit_code"] == 1
        and verify_outside["counts"]["out_of_scope"] == 1,
        f"verify-card 未拒绝 DCIM 外媒体: {verify_outside}",
    )

    snapshot_before = snapshot_local_state(aux)
    hooks_before = hook_records(aux.hook_log)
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
    runner.expect(
        hook_records(aux.hook_log) == hooks_before,
        "watch 无卡超时不应触发外部钩子",
    )
    assert_snapshot_equal(
        snapshot_before,
        snapshot_local_state(aux),
        "watch 无卡超时",
    )
    runner.run_cli(
        "watch --loop 无相机卡超时返回 3 且零写入",
        config,
        "watch",
        "--mount-point",
        str(cards["usb"]),
        "--loop",
        "--timeout",
        "1",
        "--interval",
        "0.1",
        "--no-eject",
        expect=(3,),
    )
    runner.expect(
        hook_records(aux.hook_log) == hooks_before,
        "watch --loop 无卡超时不应触发外部钩子",
    )
    assert_snapshot_equal(
        snapshot_before,
        snapshot_local_state(aux),
        "watch --loop 无卡超时",
    )

    mount_missing = runner.run_cli(
        "sync 未知设备返回 mount_not_found",
        config,
        "sync",
        "nosuch-smoke-device",
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    runner.expect(
        mount_missing["status"] == "mount_not_found"
        and mount_missing["exit_code"] == 1
        and mount_missing["uploaded"] == 0
        and mount_missing["failed"] == 0,
        f"未知设备状态异常: {mount_missing}",
    )

    blocked_target = runner.root / "target-unwritable-file"
    blocked_target.write_text("not a directory\n", encoding="utf-8")
    os.chmod(blocked_target, 0o444)
    try:
        unwritable_config = runner.root / "template" / "target-unwritable.yaml"
        write_config_variant(
            config,
            unwritable_config,
            photos_dir=str(blocked_target),
        )
        hooks_before = hook_records(aux.hook_log)
        unwritable = runner.run_cli(
            "sync 目标照片目录不可写返回 target_unwritable",
            unwritable_config,
            "sync",
            "--mount-point",
            str(cards["camera"]),
            "--json",
            expect=(1,),
            parse_json=True,
        ).data
        runner.expect(
            unwritable["status"] == "target_unwritable"
            and unwritable["exit_code"] == 1
            and unwritable["uploaded"] == 0
            and unwritable["failed"] == 0,
            f"目标不可写状态异常: {unwritable}",
        )
        unwritable_records = hook_records(aux.hook_log)[len(hooks_before) :]
        runner.expect(
            not any(
                item.get("event") in {"success", "no_photos"}
                for item in unwritable_records
            )
            and all(item.get("uploaded") == 0 for item in unwritable_records),
            f"目标不可写不应触发成功/无照片钩子: {unwritable_records}",
        )
    finally:
        os.chmod(blocked_target, 0o600)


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

    snapshot_before = snapshot_backend_state(
        env,
        backend=backend,
        sftp=sftp,
        sftp_remote_root=sftp_remote_root,
        webdav=webdav,
        webdav_remote_root=webdav_remote_root,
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
    assert_snapshot_equal(
        snapshot_before,
        snapshot_backend_state(
            env,
            backend=backend,
            sftp=sftp,
            sftp_remote_root=sftp_remote_root,
            webdav=webdav,
            webdav_remote_root=webdav_remote_root,
        ),
        f"{backend}: sync --dry-run 零写入",
    )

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

    records = hook_records(env.hook_log)
    runner.expect(
        any(item.get("event") == "started" for item in records)
        and any(
            item.get("event") == "success" and item.get("uploaded") == 3
            for item in records
        ),
        f"{backend}: 外部钩子缺少 started/uploaded=3 success 事件: {records}",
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
        expect=(1,),
        parse_json=True,
    ).data
    # 合成卡没有块设备 UUID，清单不可靠时 --quick 必须安全降级为
    # incomplete 而不是给出虚假的 safe 结论；quick 模式永远不得返回 safe。
    runner.expect(
        verify_quick["status"] in {"likely_safe", "incomplete"}
        and verify_quick["exit_code"] == 1,
        f"{backend}: verify-card --quick 结论异常: {verify_quick}",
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
        expect=(1,),
        parse_json=True,
    ).data
    runner.expect(
        verify_offline["status"] == "likely_safe" and verify_offline["exit_code"] == 1,
        f"{backend}: verify-card --offline 结论异常: {verify_offline}",
    )
    runner.expect(
        verify_offline["remote_checked"] is False and verify_offline["offline"] is True,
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

    pull_force = runner.run_cli(
        f"{backend}: ledger pull --force 重新拉取修复镜像",
        config,
        "ledger",
        "pull",
        "--force",
    )
    runner.expect(
        "remote pull:" in pull_force.stdout,
        f"{backend}: ledger pull --force 输出异常",
    )
    export_path = env.base_dir / "ledger-export.jsonl"
    export_result = runner.run_cli(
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
    exported_events: list[str] = []
    for line in export_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SmokeError(f"{backend}: ledger export 包含非法 JSONL: {exc}") from exc
        runner.expect(
            isinstance(payload, dict) and isinstance(payload.get("event"), str),
            f"{backend}: ledger export 行缺少 event 字段",
        )
        exported_events.append(str(payload["event"]))
    runner.expect(
        exported_events.count("uploaded") >= 3,
        f"{backend}: ledger export 缺少 3 条 uploaded 事件: {export_result.stdout}",
    )

    cache_db = env.base_dir / "state" / "cache.db"
    if cache_db.exists():
        cache_db.unlink()
    runner.expect(
        not cache_db.exists(),
        f"{backend}: 重建前无法删除本地缓存数据库",
    )
    rebuild = runner.run_cli(
        f"{backend}: rebuild 从本地镜像重建缓存",
        config,
        "rebuild",
        expect=(0,),
    )
    runner.expect(
        "Local replay:" in rebuild.stdout,
        f"{backend}: rebuild 未报告本地镜像回放",
    )
    status_rebuilt = runner.run_cli(
        f"{backend}: rebuild 后 status 检查",
        config,
        "status",
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        status_rebuilt["counts"]["processed"] == 3
        and status_rebuilt["counts"]["present"] == 3,
        f"{backend}: rebuild 后 processed/present 不是 3",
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
        sync_second["status"] == "success"
        and sync_second["uploaded"] == 0
        and sync_second["failed"] == 0,
        f"{backend}: 二次同步不应上传或失败",
    )

    watch_before = len(hook_records(env.hook_log))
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
    watch_records = hook_records(env.hook_log)[watch_before:]
    runner.expect(
        any(item.get("event") == "started" for item in watch_records)
        and any(item.get("event") == "no_photos" for item in watch_records)
        and all(item.get("uploaded") == 0 for item in watch_records)
        and not any(item.get("event") == "success" for item in watch_records),
        f"{backend}: watch 已有卡片产生了新上传或钩子异常: {watch_records}",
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
        sync_full_hash["status"] == "success"
        and sync_full_hash["uploaded"] == 0
        and sync_full_hash["failed"] == 0,
        f"{backend}: --full-hash 不应重新上传或失败",
    )

    empty_before = len(hook_records(env.hook_log))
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
        sync_empty["status"] == "no_photos"
        and sync_empty["uploaded"] == 0
        and sync_empty["failed"] == 0,
        f"{backend}: 空卡状态或计数异常: {sync_empty}",
    )
    empty_records = hook_records(env.hook_log)[empty_before:]
    runner.expect(
        any(item.get("event") == "no_photos" for item in empty_records)
        and any(item.get("event") == "started" for item in empty_records)
        and not any(item.get("event") == "success" for item in empty_records),
        f"{backend}: 空卡钩子缺少 started/no_photos: {empty_records}",
    )

    usb_events_before = len(hook_records(env.hook_log))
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
        len(hook_records(env.hook_log)) == usb_events_before,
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
        sync_duplicate["status"] == "success"
        and sync_duplicate["uploaded"] == 0
        and sync_duplicate["failed"] == 0,
        f"{backend}: 重复内容不应上传或失败: {sync_duplicate}",
    )

    mutate_conflict_photo(cards["camera"])
    conflict_before = len(hook_records(env.hook_log))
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
        sync_conflict["status"] == "success"
        and sync_conflict["uploaded"] == 1
        and sync_conflict["failed"] == 0
        and sync_conflict["verified"] == 1,
        f"{backend}: 冲突同步应只上传 1 张且不失败: {sync_conflict}",
    )
    conflict_records = hook_records(env.hook_log)[conflict_before:]
    runner.expect(
        any(
            item.get("event") == "success" and item.get("uploaded") == 1
            for item in conflict_records
        ),
        f"{backend}: 冲突上传钩子缺少 uploaded=1 success: {conflict_records}",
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
        verify_conflict["status"] == "safe"
        and verify_conflict["counts"]["backed_up"] == 3,
        f"{backend}: 冲突后 verify-card 结论异常",
    )

    added_photo = add_card_photo(cards["camera"])
    added_hash = hashlib.sha256(added_photo.read_bytes()).hexdigest()
    verify_not_safe = runner.run_cli(
        f"{backend}: verify-card 未上传新照片返回 not_safe",
        config,
        "verify-card",
        str(cards["camera"]),
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    runner.expect(
        verify_not_safe["status"] == "not_safe"
        and verify_not_safe["exit_code"] == 1
        and verify_not_safe["counts"]["not_uploaded"] == 1
        and verify_not_safe["counts"]["backed_up"] == 3
        and any(
            issue.get("state") == "not_uploaded"
            # Windows 下账本/核验相对路径统一小写，这里大小写不敏感比较
            and "dsc_0004.jpg" in str(issue.get("path", "")).lower()
            for issue in verify_not_safe.get("issues", [])
        ),
        f"{backend}: 未上传新照片核验异常: {verify_not_safe}",
    )

    ignore_result = runner.run_cli(
        f"{backend}: ignore --path 忽略未上传照片",
        config,
        "ignore",
        "--path",
        str(added_photo),
    )
    runner.expect(
        added_hash in ignore_result.stdout,
        f"{backend}: ignore 输出未包含内容哈希",
    )
    verify_ignored = runner.run_cli(
        f"{backend}: verify-card 默认放行 ignored 文件",
        config,
        "verify-card",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        verify_ignored["status"] == "safe"
        and verify_ignored["exit_code"] == 0
        and verify_ignored["counts"]["ignored"] == 1
        and verify_ignored["counts"]["backed_up"] == 3,
        f"{backend}: ignored 文件默认放行异常: {verify_ignored}",
    )
    verify_strict = runner.run_cli(
        f"{backend}: verify-card --strict-ignored 拒绝 ignored 文件",
        config,
        "verify-card",
        str(cards["camera"]),
        "--strict-ignored",
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    runner.expect(
        verify_strict["status"] == "not_safe"
        and verify_strict["strict_ignored"] is True
        and verify_strict["counts"]["ignored"] == 1,
        f"{backend}: --strict-ignored 结论异常: {verify_strict}",
    )
    sync_ignored = runner.run_cli(
        f"{backend}: ignored 文件同步不上传",
        config,
        "sync",
        "--mount-point",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        sync_ignored["status"] == "success"
        and sync_ignored["uploaded"] == 0
        and sync_ignored["failed"] == 0,
        f"{backend}: ignored 文件不应被上传: {sync_ignored}",
    )

    restore_result = runner.run_cli(
        f"{backend}: restore 哈希允许重新上传",
        config,
        "restore",
        added_hash,
    )
    runner.expect(
        "Wrote 1 forgotten events" in restore_result.stdout,
        f"{backend}: restore 未写入 forgotten 事件",
    )
    verify_forgotten = runner.run_cli(
        f"{backend}: restore 后 verify-card 返回 not_safe",
        config,
        "verify-card",
        str(cards["camera"]),
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    runner.expect(
        verify_forgotten["status"] == "not_safe"
        and verify_forgotten["counts"]["forgotten"] == 1,
        f"{backend}: restore 后核验未报告 forgotten: {verify_forgotten}",
    )
    sync_restored = runner.run_cli(
        f"{backend}: restore 后同步重新上传照片",
        config,
        "sync",
        "--mount-point",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        sync_restored["status"] == "success"
        and sync_restored["uploaded"] == 1
        and sync_restored["failed"] == 0
        and sync_restored["verified"] == 1,
        f"{backend}: restore 后应重新上传 1 张: {sync_restored}",
    )
    verify_restored = runner.run_cli(
        f"{backend}: restore 上传后 verify-card 恢复 safe",
        config,
        "verify-card",
        str(cards["camera"]),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        verify_restored["status"] == "safe"
        and verify_restored["counts"]["backed_up"] == 4,
        f"{backend}: restore 上传后核验异常: {verify_restored}",
    )
    audit_restored = runner.run_cli(
        f"{backend}: restore 上传后 audit --hash",
        config,
        "audit",
        "--hash",
    )
    assert_clean_audit(audit_restored.stdout, 5)
    status_restored = runner.run_cli(
        f"{backend}: restore 上传后 status 统计",
        config,
        "status",
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        status_restored["counts"]["processed"] == 5
        and status_restored["counts"]["present"] == 5,
        f"{backend}: restore 上传后 processed/present 不是 5",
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
