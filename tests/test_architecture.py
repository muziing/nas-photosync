"""
包依赖架构测试

用静态导入分析守住分层约束，防止后续重构重新引入包级循环依赖。
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "nas_photosync"


def _package_imports() -> dict[str, set[str]]:
    """
    统计每个顶层包对其他顶层包的导入

    Returns:
        包名到依赖包集合的映射；根包记为 ``<root>``
    """
    graph: dict[str, set[str]] = {}
    for path in sorted(SRC_ROOT.rglob("*.py")):
        relative = path.relative_to(SRC_ROOT)
        package = relative.parts[0] if len(relative.parts) > 1 else "<root>"
        dependencies = graph.setdefault(package, set())
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            elif isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            else:
                continue
            for module in modules:
                if not module.startswith("nas_photosync"):
                    continue
                target = "<root>" if module == "nas_photosync" else module.split(".")[1]
                if target != package:
                    dependencies.add(target)
    return graph


def test_no_upward_package_imports() -> None:
    """同步、源设备与媒体层不能反向依赖上层包"""
    graph = _package_imports()

    assert "app" not in graph["sync"]
    assert "app" not in graph["source"]
    assert "source" not in graph["media"]
    assert "media" not in graph["target"]
    assert "source" not in graph["target"]
    assert "target" not in graph["source"]
    assert "media" not in graph["ledger"]
    assert graph["cli"] <= {"app", "core"}


def test_package_dependencies_are_acyclic() -> None:
    """顶层包之间不应存在循环依赖"""
    graph = _package_imports()
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(package: str) -> bool:
        """深度优先探测环；发现环返回 ``True``"""
        if package in visiting:
            return True
        if package in visited:
            return False
        visiting.add(package)
        for dependency in graph.get(package, set()):
            if visit(dependency):
                return True
        visiting.remove(package)
        visited.add(package)
        return False

    cycles = [package for package in graph if visit(package)]
    assert cycles == []
