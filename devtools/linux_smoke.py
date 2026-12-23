#!/usr/bin/env python3
"""
Linux 功能冒烟测试兼容入口

实际流程由跨平台共享核心 ``devtools/smoke/`` 提供；本入口要求运行平台为
Linux，并保留原有命令形式 ``uv run python devtools/linux_smoke.py``。
Windows 请使用 ``devtools/windows/run-win-functional-smoke.ps1`` 或直接调用
``devtools/functional_smoke.py``。
"""

from __future__ import annotations

import sys
from pathlib import Path

_DEVTOOLS_DIR = Path(__file__).resolve().parent
if str(_DEVTOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_DEVTOOLS_DIR))

from smoke.cli import main  # noqa: E402
from smoke.platform import configure_stdio  # noqa: E402

if __name__ == "__main__":
    configure_stdio()
    raise SystemExit(main(expected_platform="linux"))
