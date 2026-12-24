#!/usr/bin/env python3
"""
docstring 覆盖率检查

递归扫描 Python 文件，要求每个模块、类和函数（含方法、dunder 与嵌套函数）
都有 docstring。用于 pre-commit 和本地检查，确保项目维持 100% 覆盖。
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

# 仓库根目录：脚本位于 devtools/ 下，默认检查 src/nas_photosync，
# 避免依赖调用者的当前目录
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _iter_missing(path: Path) -> list[tuple[int, str]]:
    """
    收集单个文件中缺失 docstring 的节点

    Args:
        path: 待检查的 Python 文件

    Returns:
        ``(行号, 节点名)`` 列表；模块记为 ``<module>``
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    missing: list[tuple[int, str]] = []

    module_doc = ast.get_docstring(tree)
    if not module_doc or not module_doc.strip():
        missing.append((1, "<module>"))

    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            docstring = ast.get_docstring(node)
            if not docstring or not docstring.strip():
                missing.append((node.lineno, node.name))

    return missing


def main(argv: list[str] | None = None) -> int:
    """
    检查目标路径下所有 Python 文件的 docstring 覆盖

    Args:
        argv: 命令行参数；为空时使用 ``src/nas_photosync``

    Returns:
        ``0`` 表示全部覆盖；``1`` 表示存在缺失
    """
    # Windows 旧版控制台可能使用 cp1252；中文结果输出不应因此抛异常。
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass

    args = list(sys.argv[1:] if argv is None else argv)
    targets = (
        [Path(item) for item in args]
        if args
        else [PROJECT_ROOT / "src" / "nas_photosync"]
    )

    failures: list[str] = []
    checked = 0
    for target in targets:
        paths = [target] if target.is_file() else sorted(target.rglob("*.py"))
        for path in paths:
            checked += 1
            for line, name in _iter_missing(path):
                failures.append(f"{path}:{line}: {name}")

    if failures:
        print("发现缺少 docstring 的节点：")
        for item in failures:
            print(f"  {item}")
        print(f"共检查 {checked} 个文件，{len(failures)} 处缺失")
        return 1

    print(f"docstring 检查通过：{checked} 个文件")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
