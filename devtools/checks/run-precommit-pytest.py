#!/usr/bin/env python3
"""
pre-commit 使用的跨平台 pytest 入口

POSIX 平台按项目默认配置运行完整测试并收集行/分支覆盖率，随后由
``devtools/checks/check-coverage.py`` 执行门禁；Windows 平台与 CI 策略一致，
传入 ``--no-cov``（大量 POSIX 专属用例会跳过，覆盖率无法达到 99%）。
默认通过 ``pytest-xdist`` 以 ``-n auto --dist loadfile`` 多核并行运行并按
文件分组，减少模块级状态相互干扰。子进程统一设置 ``PYTHONUTF8=1``，
避免中文 Windows 控制台默认 GBK 导致子进程 UTF-8 输出断言失败。

退出码：pytest 的返回码。
"""

from __future__ import annotations

import os
import subprocess
import sys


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
    运行 pytest 测试套件

    Args:
        argv: 追加给 pytest 的参数，默认使用 ``sys.argv[1:]``

    Returns:
        pytest 的退出码
    """
    _configure_stdio()
    extra_args = list(sys.argv[1:] if argv is None else argv)
    command = [
        sys.executable,
        "-m",
        "pytest",
        "tests/",
        "-q",
        "--no-header",
        "-n",
        "auto",
        "--dist",
        "loadfile",
    ]
    if sys.platform == "win32":
        command.append("--no-cov")
    command.extend(extra_args)

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    result = subprocess.run(command, env=env, check=False)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
