#!/usr/bin/env python3
"""
Linux 功能冒烟测试兼容入口

实际流程由跨平台共享核心 ``devtools/smoke/`` 提供；本入口要求运行平台为
Linux，并保留原有命令形式 ``uv run python devtools/smoke/linux_smoke.py``。
Windows 请使用 ``devtools/smoke/windows/run-win-functional-smoke.ps1`` 或直接调用
``devtools/smoke/functional_smoke.py``。
"""

from __future__ import annotations

import sys
from pathlib import Path

_SMOKE_DIR = Path(__file__).resolve().parent
_DEVTOOLS_DIR = _SMOKE_DIR.parent
# 直接运行脚本时 sys.path[0] 是 devtools/smoke，会遮蔽标准库 platform；
# 先移除脚本目录，改为把 devtools/ 放到最前以导入 smoke 共享包。
if sys.path and Path(sys.path[0]).resolve() == _SMOKE_DIR:
    sys.path.pop(0)
if str(_DEVTOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_DEVTOOLS_DIR))

from smoke.cli import main  # noqa: E402
from smoke.platform import configure_stdio  # noqa: E402

if __name__ == "__main__":
    configure_stdio()
    raise SystemExit(main(expected_platform="linux"))
