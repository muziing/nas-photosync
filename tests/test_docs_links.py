"""
文档相对链接检查

扫描根 README 与 docs 目录下的 Markdown 文件，确认所有相对链接都指向
存在的文件或目录。这样在拆分文档、移动目录后，能及时发现断链。

本测试只检查链接目标是否存在，不校验外部 URL，也不校验标题锚点。
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

REPO_ROOT = Path(__file__).resolve().parents[1]
MARKDOWN_ROOTS = (
    REPO_ROOT / "README.md",
    REPO_ROOT / "AGENTS.md",
    REPO_ROOT / "CONTRIBUTING.md",
    REPO_ROOT / "SECURITY.md",
    REPO_ROOT / "docs",
)

# Markdown 行内链接：[文字](目标 "可选标题")
LINK_RE = re.compile(r"\[[^\]]*\]\((?P<target>[^)\s]+)(?:\s+\"[^\"]*\")?\)")

# 围栏代码块；匹配后替换为空行，避免把代码示例里的链接当成真实链接
FENCE_RE = re.compile(r"(?ms)^```[^\n]*\n.*?^```[ \t]*$")


def _markdown_files() -> list[Path]:
    """
    收集需要检查的 Markdown 文件

    Returns:
        根 README 与 docs 下所有 ``.md`` 文件，按路径排序
    """
    files: list[Path] = []
    for root in MARKDOWN_ROOTS:
        if root.is_file():
            files.append(root)
        elif root.is_dir():
            files.extend(sorted(root.rglob("*.md")))
    return sorted(set(files))


def _blank_fenced_code(text: str) -> str:
    """
    把围栏代码块替换为等量空行

    Args:
        text: Markdown 原文

    Returns:
        代码块内容被清空、行数保持不变的文本
    """

    def replace(match: re.Match[str]) -> str:
        """保留行数，便于报告原始行号"""
        return "\n" * match.group(0).count("\n")

    return FENCE_RE.sub(replace, text)


def _iter_links(path: Path) -> list[tuple[int, str]]:
    """
    提取文件中的相对链接

    Args:
        path: Markdown 文件

    Returns:
        ``(行号, 原始目标)`` 列表；已排除 http、mailto、纯锚点等
    """
    text = _blank_fenced_code(path.read_text(encoding="utf-8"))
    links: list[tuple[int, str]] = []
    for match in LINK_RE.finditer(text):
        target = match.group("target").strip()
        if target.startswith(("http://", "https://", "mailto:", "#", "file:")):
            continue
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1]
        links.append((text.count("\n", 0, match.start()) + 1, target))
    return links


def test_markdown_relative_links_exist() -> None:
    """所有 Markdown 相对链接都必须指向存在的文件或目录"""
    failures: list[str] = []

    for path in _markdown_files():
        for line_number, target in _iter_links(path):
            path_part = unquote(target.split("#", 1)[0])
            if not path_part:
                continue
            resolved = (path.parent / path_part).resolve()
            if not resolved.exists():
                relative_path = path.relative_to(REPO_ROOT)
                failures.append(f"{relative_path}:{line_number}: {target}")

    assert not failures, "发现断链:\n" + "\n".join(failures)
