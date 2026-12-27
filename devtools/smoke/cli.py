"""功能冒烟测试入口：参数解析、平台检查、流程编排与清理。"""

from __future__ import annotations

import argparse
import os
import platform as py_platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .flows import (
    run_backend_flow,
    run_local_checks,
    run_real_card_checks,
)
from .isolation import prepare_backend_env, prepare_test_root
from .models import MARKER_NAME, CleanupAction, SmokeError
from .platform import (
    configure_stdio,
    is_linux,
    is_supported_platform,
    is_windows,
)
from .remotes import (
    DEFAULT_COMMAND_TIMEOUT,
    resolve_sftp_settings,
    resolve_webdav_settings,
    validate_remote_root,
)
from .runner import Runner
from .scenarios import (
    run_local_negative_checks,
    run_lock_busy_checks,
    run_media_checks,
    run_platform_checks,
)


def detect_cli_command() -> list[str]:
    """确定调用 nasphotosync 的命令前缀，优先使用当前解释器模块入口。"""
    repo_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    probe = subprocess.run(
        [sys.executable, "-c", "import nas_photosync"],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if probe.returncode == 0:
        return [sys.executable, "-m", "nas_photosync"]
    uv = shutil.which("uv")
    if uv is not None:
        return [uv, "run", "--locked", "nasphotosync"]
    raise SmokeError(
        "当前 Python 无法导入 nas_photosync，且未找到 uv；请使用 "
        "`uv run python devtools/smoke/functional_smoke.py` 运行"
    )


def _build_parser() -> argparse.ArgumentParser:
    """构造命令行解析器。"""
    parser = argparse.ArgumentParser(
        description=(
            "在隔离目录中运行 NAS PhotoSync 跨平台功能冒烟测试；"
            "默认只测试 local 后端且不访问真实 NAS/真实 SD 卡。"
        )
    )
    parser.add_argument(
        "--test-root",
        default=None,
        help="测试根目录（默认自动创建临时目录；已存在时必须为空）",
    )
    parser.add_argument(
        "--backends",
        default="local",
        help="逗号分隔的后端列表：local,sftp,webdav（默认 local）",
    )
    parser.add_argument(
        "--real-card",
        default=None,
        help="可选的真实 SD 卡挂载点/盘符，只执行 inspect/preview/dry-run 只读检查",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="结束后保留本地测试根目录与已创建的远程隔离根目录",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="输出每个子命令的完整 stdout/stderr",
    )
    parser.add_argument(
        "--command-timeout",
        type=float,
        default=DEFAULT_COMMAND_TIMEOUT,
        help=f"单条命令超时秒数（默认 {DEFAULT_COMMAND_TIMEOUT:g}）",
    )

    sftp = parser.add_argument_group("SFTP 后端")
    sftp.add_argument(
        "--sftp-config",
        default=None,
        help="只读读取 destination.sftp 的现有配置",
    )
    sftp.add_argument("--sftp-host", default=None)
    sftp.add_argument("--sftp-port", type=int, default=None)
    sftp.add_argument("--sftp-user", default=None)
    sftp.add_argument("--sftp-key", default=None)
    sftp.add_argument("--sftp-known-hosts", default=None)
    sftp.add_argument(
        "--sftp-remote-root",
        default=None,
        help="NAS 上的全新隔离根目录（必须包含 smoke，父目录需存在）",
    )

    webdav = parser.add_argument_group("WebDAV 后端")
    webdav.add_argument(
        "--webdav-config",
        default=None,
        help="只读读取 destination.webdav 的现有配置",
    )
    webdav.add_argument("--webdav-url", default=None)
    webdav.add_argument("--webdav-user", default=None)
    webdav.add_argument("--webdav-password-file", default=None)
    webdav.add_argument("--webdav-ca-file", default=None)
    webdav.add_argument("--webdav-server-name", default=None)
    webdav.add_argument(
        "--webdav-remote-root",
        default=None,
        help="WebDAV 逻辑根目录（必须包含 smoke，父目录需存在）",
    )
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析参数并校验后端列表、超时与真实卡目录。"""
    args = _build_parser().parse_args(argv)
    backends = [part.strip() for part in args.backends.split(",") if part.strip()]
    if not backends:
        raise SmokeError("--backends 不能为空")
    seen: list[str] = []
    for backend in backends:
        if backend not in {"local", "sftp", "webdav"}:
            raise SmokeError(f"不支持的后端: {backend}")
        if backend not in seen:
            seen.append(backend)
    args.backends = seen
    if args.command_timeout <= 0:
        raise SmokeError("--command-timeout 必须大于 0")
    if args.real_card is not None:
        real_card = Path(args.real_card).expanduser()
        if not real_card.is_dir():
            raise SmokeError(f"--real-card 目录不存在: {real_card}")
        args.real_card = real_card
    return args


def _check_platform(expected_platform: str | None) -> str | None:
    """检查当前平台与调用入口要求是否匹配，返回错误信息或 None。"""
    if not is_supported_platform():
        return f"当前平台不受支持: {sys.platform}（仅支持 Linux 与 Windows）"
    if expected_platform == "linux" and not is_linux():
        return "该入口仅适用于 Linux；Windows 请使用 run-win-functional-smoke.ps1"
    if expected_platform == "windows" and not is_windows():
        return "该入口仅适用于 Windows"
    return None


def main(
    argv: list[str] | None = None,
    *,
    expected_platform: str | None = None,
) -> int:
    """执行功能冒烟测试并返回退出码。"""
    configure_stdio()
    try:
        args = parse_args(argv)
    except SmokeError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    platform_error = _check_platform(expected_platform)
    if platform_error is not None:
        print(f"错误: {platform_error}", file=sys.stderr)
        return 2

    try:
        sftp_settings = resolve_sftp_settings(args)
        webdav_settings = resolve_webdav_settings(args)
        sftp_remote_root = (
            validate_remote_root(args.sftp_remote_root, "--sftp-remote-root")
            if sftp_settings is not None
            else None
        )
        webdav_remote_root = (
            validate_remote_root(args.webdav_remote_root, "--webdav-remote-root")
            if webdav_settings is not None
            else None
        )
        root = prepare_test_root(args.test_root)
    except (SmokeError, OSError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2

    cleanup_actions: list[CleanupAction] = []
    runner: Runner | None = None
    exit_code = 0
    started_at = time.monotonic()
    try:
        cli_command = detect_cli_command()
        runner = Runner(
            root=root,
            cli_command=cli_command,
            verbose=args.verbose,
            command_timeout=args.command_timeout,
        )
        runner.log("NAS PhotoSync 功能冒烟测试")
        runner.log(f"时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
        runner.log(
            f"环境: {py_platform.platform()}, Python {py_platform.python_version()}"
        )
        runner.log(f"项目目录: {Path(__file__).resolve().parents[2]}")
        runner.log(f"测试根目录: {root}")
        runner.log(f"后端: {', '.join(args.backends)}")

        aux = prepare_backend_env(
            name="aux local 中文 空格",
            root=root,
            host_id="smoke-aux-local",
            backend="local",
            sftp=None,
            sftp_remote_root=None,
            webdav=None,
            webdav_remote_root=None,
        )
        run_local_checks(runner, aux)
        run_lock_busy_checks(runner, aux)
        run_platform_checks(runner, aux)

        media_env = prepare_backend_env(
            name="media 媒体 空格",
            root=root,
            host_id="smoke-media-local",
            backend="local",
            sftp=None,
            sftp_remote_root=None,
            webdav=None,
            webdav_remote_root=None,
        )
        novideo_env = prepare_backend_env(
            name="media no-video 中文",
            root=root,
            host_id="smoke-media-novideo",
            backend="local",
            sftp=None,
            sftp_remote_root=None,
            webdav=None,
            webdav_remote_root=None,
            include_videos=False,
        )
        run_media_checks(runner, media_env, novideo_env)

        negative_env = prepare_backend_env(
            name="negative local 中文",
            root=root,
            host_id="smoke-negative-local",
            backend="local",
            sftp=None,
            sftp_remote_root=None,
            webdav=None,
            webdav_remote_root=None,
        )
        run_local_negative_checks(runner, negative_env)

        for backend in args.backends:
            env = prepare_backend_env(
                name=backend,
                root=root,
                host_id=f"smoke-{backend}",
                backend=backend,
                sftp=sftp_settings,
                sftp_remote_root=sftp_remote_root,
                webdav=webdav_settings,
                webdav_remote_root=webdav_remote_root,
            )
            run_backend_flow(
                runner,
                env,
                cleanup_actions,
                backend=backend,
                sftp=sftp_settings,
                sftp_remote_root=sftp_remote_root,
                webdav=webdav_settings,
                webdav_remote_root=webdav_remote_root,
            )

        if args.real_card is not None:
            run_real_card_checks(runner, aux, args.real_card)

        runner.log(
            f"\n全部步骤通过：{runner.passed} 项检查，耗时 "
            f"{time.monotonic() - started_at:.1f}s"
        )
    except SmokeError as exc:
        exit_code = 1
        if runner is not None:
            runner.log(f"\n冒烟失败：{exc}")
        else:
            print(f"冒烟失败：{exc}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 - 脚本边界统一报告
        exit_code = 1
        if runner is not None:
            runner.log(f"\n冒烟异常：{type(exc).__name__}: {exc}")
        else:
            print(f"冒烟异常：{type(exc).__name__}: {exc}", file=sys.stderr)
    finally:
        cleanup_failed = False
        if args.keep:
            if runner is not None:
                runner.log(f"按 --keep 保留测试根目录: {root}")
        else:
            for action in reversed(cleanup_actions):
                try:
                    ok = action.action()
                except Exception as exc:  # noqa: BLE001 - 清理失败不影响其他清理
                    print(f"清理失败：{action.name}: {exc}", file=sys.stderr)
                    ok = False
                if not ok:
                    cleanup_failed = True
            marker = root / MARKER_NAME
            if marker.is_file() and not cleanup_failed:
                shutil.rmtree(root, ignore_errors=True)
            elif not cleanup_failed:
                print(
                    f"清理失败：本地测试根目录标记缺失，拒绝删除 {root}",
                    file=sys.stderr,
                )
                cleanup_failed = True
        if cleanup_failed:
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
