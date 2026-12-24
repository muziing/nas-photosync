#!/usr/bin/env python3
"""
覆盖率门禁检查

读取 pytest-cov 生成的 ``.coverage``，分别检查行覆盖率与分支覆盖率。
pre-commit 在 pytest 之后执行本脚本，任一指标低于阈值即失败。
Windows 平台按 CI 策略跳过覆盖率门禁（POSIX 专属用例会跳过，覆盖率不具可比性）。
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from coverage import Coverage

# 当前基线约为行 99.98%、分支 99.45%，留出少量波动空间
MIN_LINE_COVERAGE = 99.0
MIN_BRANCH_COVERAGE = 99.0


def _configure_stdio() -> None:
    """在非 UTF-8 控制台或管道下避免中文输出触发 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass


def main() -> int:
    """
    执行行/分支覆盖率检查

    Returns:
        0 表示通过或平台跳过；1 表示低于阈值；2 表示缺少覆盖率数据
    """
    _configure_stdio()
    if sys.platform == "win32":
        print("跳过: Windows 平台不执行覆盖率门禁（pytest 使用 --no-cov）")
        return 0

    data_file = Path(".coverage")
    if not data_file.exists():
        print("错误: 未找到 .coverage，请先运行 pytest")
        return 2

    coverage = Coverage(data_file=str(data_file))
    coverage.load()
    with tempfile.TemporaryDirectory() as directory:
        report_path = Path(directory) / "coverage.json"
        coverage.json_report(outfile=str(report_path))
        totals = json.loads(report_path.read_text(encoding="utf-8"))["totals"]

    statements = int(totals.get("num_statements", 0))
    covered_lines = int(totals.get("covered_lines", 0))
    if statements == 0:
        print("错误: 覆盖率数据为空")
        return 2

    if "num_branches" not in totals:
        print("错误: .coverage 未包含分支数据，请使用 --cov-branch")
        return 2

    branches = int(totals["num_branches"])
    covered_branches = int(totals.get("covered_branches", 0))
    line_pct = covered_lines / statements * 100
    branch_pct = covered_branches / branches * 100 if branches else 100.0

    print(f"行覆盖率: {line_pct:.2f}%（要求 >= {MIN_LINE_COVERAGE:.1f}%）")
    print(f"分支覆盖率: {branch_pct:.2f}%（要求 >= {MIN_BRANCH_COVERAGE:.1f}%）")

    if line_pct < MIN_LINE_COVERAGE:
        print("失败: 行覆盖率低于门禁")
        return 1
    if branch_pct < MIN_BRANCH_COVERAGE:
        print("失败: 分支覆盖率低于门禁")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
