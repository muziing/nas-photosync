#!/usr/bin/env python3
"""
跨平台运行 shellcheck 的 pre-commit 包装脚本

Windows 上项目没有 shell 脚本运行环境，且 ``tests/integration/test_scripts.py``
中的 shell 语法与 shellcheck 测试同样在 Windows 跳过；POSIX 上未安装
shellcheck 时也按测试约定跳过并提示。找到 shellcheck 时对传入脚本（或
``scripts/`` 下全部 ``*.sh``）执行 ``-S warning`` 检查。

退出码：0 表示通过或跳过，非 0 表示 shellcheck 发现问题。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _target_scripts(arguments: list[str]) -> list[Path]:
    """
    计算要检查的 shell 脚本列表

    Args:
        arguments: 命令行传入的脚本路径；为空时检查 ``scripts/`` 下全部脚本

    Returns:
        待检查脚本路径列表
    """
    if arguments:
        return [Path(argument) for argument in arguments]
    return sorted(SCRIPTS_DIR.glob("*.sh")) + sorted(
        (SCRIPTS_DIR / "i18n").glob("*.sh")
    )


def _configure_stdio() -> None:
    """在非 UTF-8 控制台或管道下避免中文输出触发 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    """
    执行跨平台 shellcheck 检查

    Args:
        argv: 命令行参数（不含程序名），默认使用 ``sys.argv[1:]``

    Returns:
        0 表示通过或跳过，shellcheck 的返回码表示检查结果
    """
    _configure_stdio()
    arguments = list(sys.argv[1:] if argv is None else argv)
    if sys.platform == "win32":
        print("shellcheck: 跳过（Windows 不运行 shell 脚本检查）", file=sys.stderr)
        return 0

    shellcheck = shutil.which("shellcheck")
    if shellcheck is None:
        print("shellcheck: 跳过（未找到 shellcheck）", file=sys.stderr)
        return 0

    scripts = _target_scripts(arguments)
    if not scripts:
        return 0
    result = subprocess.run(
        [shellcheck, "-S", "warning", *(str(script) for script in scripts)],
        check=False,
    )
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
