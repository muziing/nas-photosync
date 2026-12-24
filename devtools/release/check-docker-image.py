#!/usr/bin/env python3
"""
校验已构建 Docker 镜像的默认、WebDAV 与 Timezone 变体内容

用法::

    python devtools/release/check-docker-image.py --variant default nas-photosync:local
    python devtools/release/check-docker-image.py --variant webdav \\
        nas-photosync:local-webdav
    python devtools/release/check-docker-image.py --variant timezone \\
        nas-photosync:local-timezone

检查项：

- 通用：``nasphotosync --version`` 与 ``exiftool -ver`` 可正常执行；
- ``default``：镜像内不存在 ``httpx`` 与 ``timezonefinder``，保证默认镜像保持精简；
- ``webdav``：镜像内可以导入 ``httpx`` 且 ``httpx_available()`` 为真，
  不包含 ``timezonefinder``；
- ``timezone``：镜像内可以导入 ``timezonefinder`` 且
  ``timezonefinder_available()`` 为真，不包含 ``httpx``。

每次检查都在隔离容器中执行：禁用网络（``--network none``）、丢弃全部
capabilities（``--cap-drop ALL``）、根文件系统只读（``--read-only``）、
禁止提权（``--security-opt no-new-privileges:true``），仅提供可写的
``/tmp`` tmpfs 供临时文件使用。

脚本只依赖标准库，需要本机有可用的 Docker daemon。CI 的实际镜像构建
冒烟与本地手工验证共用此脚本。
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from collections.abc import Sequence


def _run_docker(args: list[str]) -> subprocess.CompletedProcess[str]:
    """
    执行一条 docker 命令并返回结果

    Args:
        args: 传给 ``docker`` 的参数列表（不含 ``docker`` 本身）

    Returns:
        包含返回码、标准输出和标准错误的 CompletedProcess
    """
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=120,
    )


def _check_command(
    image: str,
    description: str,
    entrypoint: str,
    command: Sequence[str],
) -> list[str]:
    """
    执行一条镜像内检查命令并收集错误

    Args:
        image: 待检查的本地镜像引用
        description: 失败时写入错误列表的说明
        entrypoint: 覆盖镜像入口的可执行文件
        command: 传给入口可执行文件的参数

    Returns:
        错误消息列表；空列表表示该检查通过
    """
    # 隔离参数保持最小权限：无网络、无 capability、只读根文件系统、禁止提权；
    # 仅挂载可写 /tmp tmpfs 以满足解释器/工具可能产生的临时文件需求。
    result = _run_docker(
        [
            "run",
            "--rm",
            "--network",
            "none",
            "--cap-drop",
            "ALL",
            "--read-only",
            "--security-opt",
            "no-new-privileges:true",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,noexec,size=64m,mode=1777",
            "--entrypoint",
            entrypoint,
            image,
            *command,
        ]
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        suffix = f": {detail}" if detail else ""
        return [f"{description}{suffix}"]
    return []


def _check_missing_dependency(image: str, variant: str, dependency: str) -> list[str]:
    """
    检查镜像中不存在指定的可选依赖

    Args:
        image: 待检查的本地镜像引用
        variant: 镜像变体名，用于失败说明
        dependency: 模块名

    Returns:
        错误消息列表；空列表表示依赖未安装
    """
    return _check_command(
        image,
        f"{variant} image must not contain {dependency}",
        "python",
        (
            "-c",
            "import importlib.util, sys; "
            f"sys.exit(0 if importlib.util.find_spec('{dependency}') "
            "is None else 1)",
        ),
    )


def check_image(image: str, variant: str) -> list[str]:
    """
    按变体执行镜像内容检查

    Args:
        image: 待检查的本地镜像引用
        variant: ``default``、``webdav`` 或 ``timezone``

    Returns:
        错误消息列表；空列表表示镜像通过全部检查

    Raises:
        ValueError: 当 ``variant`` 不是已知变体时
    """
    errors: list[str] = []
    errors.extend(
        _check_command(
            image,
            "nasphotosync --version failed",
            "nasphotosync",
            ("--version",),
        )
    )
    errors.extend(
        _check_command(
            image,
            "exiftool -ver failed",
            "exiftool",
            ("-ver",),
        )
    )
    if variant == "default":
        for dependency in ("httpx", "timezonefinder"):
            errors.extend(_check_missing_dependency(image, variant, dependency))
    elif variant == "webdav":
        errors.extend(
            _check_command(
                image,
                "webdav image must expose httpx and httpx_available()",
                "python",
                (
                    "-c",
                    "import httpx; "
                    "from nas_photosync.target.webdav import httpx_available; "
                    "raise SystemExit(0 if httpx_available() else 1)",
                ),
            )
        )
        errors.extend(_check_missing_dependency(image, variant, "timezonefinder"))
    elif variant == "timezone":
        errors.extend(
            _check_command(
                image,
                "timezone image must expose timezonefinder and "
                "timezonefinder_available()",
                "python",
                (
                    "-c",
                    "import timezonefinder; "
                    "from nas_photosync.media.timezone import "
                    "timezonefinder_available; "
                    "raise SystemExit(0 if timezonefinder_available() else 1)",
                ),
            )
        )
        errors.extend(_check_missing_dependency(image, variant, "httpx"))
    else:
        raise ValueError(f"unknown variant: {variant}")
    return errors


def _configure_stdio() -> None:
    """在非 UTF-8 控制台或管道下避免中文输出触发 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: Sequence[str] | None = None) -> int:
    """
    命令行入口

    Args:
        argv: 命令行参数列表；None 表示使用 ``sys.argv[1:]``

    Returns:
        进程退出码：0 通过，1 检查失败或环境缺失，2 参数错误
    """
    _configure_stdio()
    parser = argparse.ArgumentParser(
        description="校验 NAS PhotoSync Docker 镜像的默认/WebDAV/Timezone 变体"
    )
    parser.add_argument(
        "--variant",
        choices=("default", "webdav", "timezone"),
        required=True,
        help="镜像变体",
    )
    parser.add_argument("image", help="本地镜像引用，例如 nas-photosync:local")
    args = parser.parse_args(argv)

    if shutil.which("docker") is None:
        print("Error: docker command not found", file=sys.stderr)
        return 1

    errors = check_image(args.image, args.variant)
    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        return 1
    print(f"PASS: {args.variant} image {args.image} meets expectations")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
