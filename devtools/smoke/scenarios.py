"""扩展场景：平台专项、锁冲突、混合媒体与本地负向账本检查。"""

from __future__ import annotations

import getpass
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from .flows import (
    assert_clean_audit,
    hook_records,
)
from .isolation import prepare_cards
from .models import LOCK_HELPER_NAME, BackendEnv, SmokeError
from .platform import is_linux, is_windows
from .runner import Runner


def _expect_lines(
    runner: Runner,
    output: str,
    lines: tuple[str, ...],
    label: str,
) -> None:
    """断言人类可读输出包含全部预期行。"""
    for line in lines:
        runner.expect(
            line in output,
            f"{label}: 输出缺少 {line!r}; 实际输出: {output!r}",
        )


def run_platform_checks(runner: Runner, aux: BackendEnv) -> None:
    """执行当前平台的专项可自动化检查（Linux 系统预览/信号或 Windows 路径/启动器）。"""
    if is_linux():
        runner.run_cli(
            "Linux system status",
            aux.config_path,
            "system",
            "status",
        )
        executable = str(Path(sys.executable).resolve())
        user = getpass.getuser()
        for label, extra in (
            ("Linux system install-udev --dry-run", ("install-udev", "--dry-run")),
            (
                "Linux system install-udev --automount --dry-run",
                ("install-udev", "--automount", "--dry-run"),
            ),
            ("Linux system install-timers --dry-run", ("install-timers", "--dry-run")),
            ("Linux system uninstall-udev --dry-run", ("uninstall-udev", "--dry-run")),
            (
                "Linux system uninstall-timers --dry-run",
                ("uninstall-timers", "--dry-run"),
            ),
        ):
            args: list[str] = ["system", *extra]
            if extra[0].startswith("install-"):
                args.extend(["--user", user, "--executable", executable])
            result = runner.run_cli(label, aux.config_path, *args)
            runner.expect(
                "Dry run: no changes were written." in result.stdout,
                f"{label}: 未报告 dry-run 零修改",
            )

        if os.name != "nt":
            usb = aux.cards_dir / "usb"
            runner.run_cli_with_signal(
                "watch --loop 收到 SIGTERM 返回 0",
                aux.config_path,
                "watch",
                "--loop",
                "--mount-point",
                str(usb),
                "--interval",
                "0.1",
                "--no-eject",
                sig=signal.SIGTERM,
                expect=(0,),
            )
            runner.run_cli_with_signal(
                "watch --loop 收到 SIGINT 返回 130",
                aux.config_path,
                "watch",
                "--loop",
                "--mount-point",
                str(usb),
                "--interval",
                "0.1",
                "--no-eject",
                sig=signal.SIGINT,
                expect=(130,),
            )
    elif is_windows():
        camera = aux.cards_dir / "camera"
        drive = Path(camera).drive
        runner.expect(
            len(drive) == 2 and drive.endswith(":"),
            f"Windows 合成卡路径不是盘符绝对路径: {camera}",
        )
        comspec = os.environ.get("COMSPEC", "cmd.exe")
        launcher = (
            Path(__file__).resolve().parents[2] / "scripts" / "nas-photosync-watch.cmd"
        )
        result = runner.run(
            "Windows .cmd 启动器 --help 透传",
            [comspec, "/d", "/c", str(launcher), "--help"],
        )
        runner.expect(
            "--timeout" in result.stdout,
            ".cmd 启动器未透传 watch --help 输出",
        )


def run_lock_busy_checks(runner: Runner, env: BackendEnv) -> None:
    """由独立子进程持有本地操作锁，验证手动与 udev 模式锁冲突行为。"""
    helper = runner.root / LOCK_HELPER_NAME
    lock_path = env.base_dir / "state" / "nas-photosync.lock"
    ready_path = env.base_dir / "lock-ready"
    stop_path = env.base_dir / "lock-stop"
    for path in (ready_path, stop_path):
        path.unlink(missing_ok=True)
    camera = env.cards_dir / "camera"
    hooks_before = hook_records(env.hook_log)
    repo_root = Path(__file__).resolve().parents[2]
    proc = subprocess.Popen(
        [
            sys.executable,
            "-X",
            "utf8",
            str(helper),
            str(lock_path),
            str(ready_path),
            str(stop_path),
        ],
        cwd=str(repo_root),
        env=runner.env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        deadline = time.monotonic() + 10.0
        while not ready_path.exists():
            if proc.poll() is not None:
                stdout, stderr = proc.communicate()
                raise SmokeError(
                    "锁辅助进程提前退出: "
                    f"rc={proc.returncode}, stdout={stdout!r}, stderr={stderr!r}"
                )
            if time.monotonic() > deadline:
                raise SmokeError("等待锁辅助进程就绪超时")
            time.sleep(0.05)

        manual = runner.run_cli(
            "锁冲突：手动 sync 返回 lock_busy 1",
            env.config_path,
            "sync",
            "--mount-point",
            str(camera),
            "--json",
            expect=(1,),
            parse_json=True,
        ).data
        runner.expect(
            manual["status"] == "lock_busy"
            and manual["exit_code"] == 1
            and manual["uploaded"] == 0
            and manual["failed"] == 0,
            f"手动模式锁冲突响应异常: {manual}",
        )
        udev = runner.run_cli(
            "锁冲突：udev sync 良性跳过返回 0",
            env.config_path,
            "sync",
            "--udev",
            "--json",
            expect=(0,),
            parse_json=True,
        ).data
        runner.expect(
            udev["status"] == "lock_busy"
            and udev["exit_code"] == 0
            and udev["uploaded"] == 0
            and udev["failed"] == 0,
            f"udev 模式锁冲突响应异常: {udev}",
        )
        runner.expect(
            hook_records(env.hook_log) == hooks_before,
            "锁冲突不应触发外部钩子",
        )
    finally:
        stop_path.write_text("stop\n", encoding="utf-8")
        try:
            proc.communicate(timeout=10.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
        if proc.returncode != 0:
            raise SmokeError(f"锁辅助进程退出码异常: {proc.returncode}")


def run_media_checks(
    runner: Runner,
    media_env: BackendEnv,
    novideo_env: BackendEnv,
) -> None:
    """验证 HEIF/视频/侧车媒体同步与 media.include_videos=false 行为。"""
    rich_card = media_env.cards_dir / "rich"
    sync_rich = runner.run_cli(
        "混合媒体：同步 JPG/HEIF/视频并忽略侧车",
        media_env.config_path,
        "sync",
        "--mount-point",
        str(rich_card),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        sync_rich["status"] == "success"
        and sync_rich["uploaded"] == 3
        and sync_rich["failed"] == 0
        and sync_rich["verified"] == 3,
        f"混合媒体同步结果异常: {sync_rich}",
    )
    verify_rich = runner.run_cli(
        "混合媒体：verify-card 完整核验",
        media_env.config_path,
        "verify-card",
        str(rich_card),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        verify_rich["status"] == "safe"
        and verify_rich["counts"]["backed_up"] == 3
        and verify_rich["media"]["heif"] == 1
        and verify_rich["media"]["video"] == 1
        and verify_rich["sidecars"]["total"] == 1,
        f"混合媒体核验结果异常: {verify_rich}",
    )
    status_rich = runner.run_cli(
        "混合媒体：status 统计",
        media_env.config_path,
        "status",
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        status_rich["counts"]["processed"] == 3
        and status_rich["counts"]["present"] == 3,
        f"混合媒体 status 异常: {status_rich}",
    )
    audit_rich = runner.run_cli(
        "混合媒体：audit --hash",
        media_env.config_path,
        "audit",
        "--hash",
    )
    assert_clean_audit(audit_rich.stdout, 3)

    sync_novideo = runner.run_cli(
        "关闭视频：只同步 JPG 与 HEIF",
        novideo_env.config_path,
        "sync",
        "--mount-point",
        str(rich_card),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        sync_novideo["status"] == "success"
        and sync_novideo["uploaded"] == 2
        and sync_novideo["failed"] == 0
        and sync_novideo["verified"] == 2,
        f"关闭视频后同步结果异常: {sync_novideo}",
    )
    verify_novideo = runner.run_cli(
        "关闭视频：verify-card 报告视频未备份",
        novideo_env.config_path,
        "verify-card",
        str(rich_card),
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    runner.expect(
        verify_novideo["status"] == "not_safe"
        and verify_novideo["exit_code"] == 1
        and verify_novideo["counts"]["backed_up"] == 2
        and verify_novideo["counts"]["not_uploaded"] == 1
        and verify_novideo["media"]["video"] == 1
        and "videos_disabled_by_config" in verify_novideo["warnings"],
        f"关闭视频后核验结果异常: {verify_novideo}",
    )


def run_local_negative_checks(runner: Runner, env: BackendEnv) -> None:
    """在本地后端验证审计缺失/变化/未登记与 reconcile 缺失检测和恢复。"""
    cards = prepare_cards(env.cards_dir)
    camera = cards["camera"]
    photos_dir = env.photos_dir
    runner.expect(photos_dir is not None, "本地负向检查缺少 photos_dir")
    assert photos_dir is not None

    baseline = runner.run_cli(
        "负向场景：基线同步 3 张照片",
        env.config_path,
        "sync",
        "--mount-point",
        str(camera),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        baseline["uploaded"] == 3 and baseline["failed"] == 0,
        f"负向场景基线同步异常: {baseline}",
    )

    uploaded = sorted(
        path
        for path in photos_dir.rglob("*")
        if path.is_file() and not path.is_symlink()
    )
    runner.expect(len(uploaded) == 3, f"负向场景初始 NAS 文件不是 3: {uploaded}")
    missing_target = uploaded[0]
    save_deleted = missing_target.read_bytes()
    missing_target.unlink()

    verify_missing = runner.run_cli(
        "负向场景：verify-card 检测 NAS 文件缺失",
        env.config_path,
        "verify-card",
        str(camera),
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    runner.expect(
        verify_missing["status"] == "not_safe"
        and verify_missing["counts"]["missing_on_nas"] == 1
        and verify_missing["counts"]["backed_up"] == 2,
        f"NAS 缺失核验异常: {verify_missing}",
    )
    audit_missing = runner.run_cli(
        "负向场景：audit --hash 检测缺失文件",
        env.config_path,
        "audit",
        "--hash",
    )
    _expect_lines(
        runner,
        audit_missing.stdout,
        (
            "NAS files: 2",
            "Ledger locations: 3",
            "Missing: 1",
            "Changed content: 0",
            "Unregistered: 0",
        ),
        "audit 缺失检测",
    )
    reconcile_missing = runner.run_cli(
        "负向场景：reconcile 报告缺失文件",
        env.config_path,
        "reconcile",
    )
    _expect_lines(
        runner,
        reconcile_missing.stdout,
        (
            "Reconcile complete: 2 files found",
            "present=2",
            "missing=1",
        ),
        "reconcile 缺失检测",
    )
    restore_missing = runner.run_cli(
        "负向场景：restore --missing --yes 标记重新上传",
        env.config_path,
        "restore",
        "--missing",
        "--yes",
    )
    _expect_lines(
        runner,
        restore_missing.stdout,
        ("Wrote 1 forgotten events",),
        "restore --missing",
    )
    repaired = runner.run_cli(
        "负向场景：同步重新上传缺失照片",
        env.config_path,
        "sync",
        "--mount-point",
        str(camera),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        repaired["status"] == "success"
        and repaired["uploaded"] == 1
        and repaired["failed"] == 0
        and repaired["verified"] == 1,
        f"缺失修复同步异常: {repaired}",
    )
    runner.expect(
        missing_target.is_file() and missing_target.read_bytes() == save_deleted,
        "缺失修复后远端文件未按原内容恢复",
    )
    verify_repaired = runner.run_cli(
        "负向场景：修复后 verify-card 恢复 safe",
        env.config_path,
        "verify-card",
        str(camera),
        "--json",
        parse_json=True,
    ).data
    runner.expect(
        verify_repaired["status"] == "safe"
        and verify_repaired["counts"]["backed_up"] == 3,
        f"缺失修复后核验异常: {verify_repaired}",
    )
    audit_repaired = runner.run_cli(
        "负向场景：修复后 audit --hash 干净",
        env.config_path,
        "audit",
        "--hash",
    )
    assert_clean_audit(audit_repaired.stdout, 3)

    changed_target = sorted(
        path
        for path in photos_dir.rglob("*")
        if path.is_file() and not path.is_symlink()
    )[1]
    original_bytes = changed_target.read_bytes()
    changed_target.write_bytes(original_bytes + b"smoke-tampered-content\n")
    verify_changed = runner.run_cli(
        "负向场景：verify-card 检测远端大小不一致",
        env.config_path,
        "verify-card",
        str(camera),
        "--json",
        expect=(1,),
        parse_json=True,
    ).data
    runner.expect(
        verify_changed["status"] == "not_safe"
        and verify_changed["counts"]["remote_size_mismatch"] == 1
        and verify_changed["counts"]["backed_up"] == 2,
        f"远端大小不一致核验异常: {verify_changed}",
    )
    audit_changed = runner.run_cli(
        "负向场景：audit --hash 检测内容变化",
        env.config_path,
        "audit",
        "--hash",
    )
    _expect_lines(
        runner,
        audit_changed.stdout,
        (
            "NAS files: 3",
            "Ledger locations: 3",
            "Missing: 0",
            "Changed content: 1",
            "Unregistered: 0",
        ),
        "audit 内容变化检测",
    )
    changed_target.write_bytes(original_bytes)
    audit_restored = runner.run_cli(
        "负向场景：内容恢复后 audit --hash 干净",
        env.config_path,
        "audit",
        "--hash",
    )
    assert_clean_audit(audit_restored.stdout, 3)

    unregistered = photos_dir / "2025-01" / "UNREGISTERED_0001.JPG"
    unregistered.parent.mkdir(parents=True, exist_ok=True)
    unregistered.write_bytes(b"\xff\xd8smoke-unregistered\xff\xd9")
    audit_unregistered = runner.run_cli(
        "负向场景：audit --hash 检测未登记文件",
        env.config_path,
        "audit",
        "--hash",
    )
    _expect_lines(
        runner,
        audit_unregistered.stdout,
        (
            "NAS files: 4",
            "Ledger locations: 3",
            "Missing: 0",
            "Changed content: 0",
            "Unregistered: 1",
        ),
        "audit 未登记检测",
    )
    unregistered.unlink()
    audit_clean = runner.run_cli(
        "负向场景：清理未登记文件后 audit --hash 干净",
        env.config_path,
        "audit",
        "--hash",
    )
    assert_clean_audit(audit_clean.stdout, 3)
