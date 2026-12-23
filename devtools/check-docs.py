#!/usr/bin/env python3
"""
检查文档元数据与仓库路径引用

扫描 ``docs/`` 下的 Markdown 文档，确认每篇文档在标题下的元信息块包含
「文档类型 / 状态 / 最后更新」（英文镜像为 Document type / Status /
Last updated）且日期格式合法；同时检查根文档与 ``docs/`` 文档中行内代码
引用的仓库路径（``src/``、``tests/``、``devtools/`` 等）真实存在，避免
文档与代码结构漂移。

用法::

    python devtools/check-docs.py
    python devtools/check-docs.py --root /path/to/repo
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# 根文档与文档目录中需要检查路径引用的 Markdown 文件
ROOT_MARKDOWN_FILES = (
    "README.md",
    "README.en.md",
    "AGENTS.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
)

# 这些路径属于本地生成物、过程文档或外部路径，不要求仓库中存在
IGNORED_PATH_PREFIXES = (
    ".venv/",
    "dist/",
    "site/",
    "docs/dev/archive/",
    "docs/dev/progress.md",
)

# 只检查以仓库目录开头、带常见文件后缀或目录斜杠的行内代码引用
REPO_PATH_PREFIXES = (
    "src/",
    "tests/",
    "devtools/",
    "scripts/",
    "docs/",
    "docker/",
    "hooks/",
    "overrides/",
)
REPO_PATH_SUFFIXES = (
    ".py",
    ".md",
    ".yml",
    ".yaml",
    ".sh",
    ".ps1",
    ".cmd",
    ".json",
    ".toml",
    ".conf",
    ".service",
    ".timer",
    ".rules",
    ".css",
)

# 行内代码：[`target`]，以及围栏代码块（路径示例不参与存在性检查）
INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
FENCE_RE = re.compile(r"(?ms)^```[^\n]*\n.*?^```[ \t]*$")

# 元信息字段：中文文档使用中文冒号，英文镜像使用英文冒号
TYPE_RE = re.compile(r"(?:文档类型|Document type)\s*[：:]")
STATUS_RE = re.compile(r"(?:状态|Status)\s*[：:]")
DATE_RE = re.compile(r"(?:最后更新|Last updated)\s*[：:]\s*(?P<date>\d{4}-\d{2}-\d{2})")

# 行内代码中包含这些字符时通常是示例、占位符或命令，不按仓库路径校验
PATH_UNSAFE_CHARS = set(" \t*<>|{}[]()$?…")
METADATA_SCAN_LINES = 20


def _configure_stdio() -> None:
    """在非 UTF-8 控制台或管道下避免中文输出触发 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass


def _relative_posix(path: Path, root: Path) -> str:
    """
    返回相对仓库根的 POSIX 风格路径

    Args:
        path: 待表示的路径
        root: 仓库根目录

    Returns:
        相对路径字符串；失败时回退绝对路径字符串
    """
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _docs_markdown_files(root: Path) -> list[Path]:
    """
    收集需要检查元数据与路径引用的文档

    Args:
        root: 仓库根目录

    Returns:
        排序后的 Markdown 文件列表，排除本地归档目录
    """
    files: list[Path] = []
    for name in ROOT_MARKDOWN_FILES:
        candidate = root / name
        if candidate.is_file():
            files.append(candidate)
    docs_root = root / "docs"
    if docs_root.is_dir():
        for path in sorted(docs_root.rglob("*.md")):
            relative = _relative_posix(path, root)
            if relative.startswith("docs/dev/archive/"):
                continue
            files.append(path)
    return files


def _strip_fenced_code(text: str) -> str:
    """
    移除围栏代码块，避免把示例命令里的路径当成真实引用

    Args:
        text: Markdown 原文

    Returns:
        围栏代码块被替换为空行的文本，行数保持不变
    """

    def replace(match: re.Match[str]) -> str:
        """保留换行数量以维持报告行号"""
        return "\n" * match.group(0).count("\n")

    return FENCE_RE.sub(replace, text)


def _metadata_problems(path: Path) -> list[str]:
    """
    检查文档头部的元信息块

    Args:
        path: 需检查的 ``docs/`` 下 Markdown 文件

    Returns:
        问题描述列表；为空表示通过
    """
    lines = path.read_text(encoding="utf-8").splitlines()[:METADATA_SCAN_LINES]
    head = "\n".join(lines)
    problems: list[str] = []
    if not TYPE_RE.search(head):
        problems.append("缺少「文档类型 / Document type」元数据")
    if not STATUS_RE.search(head):
        problems.append("缺少「状态 / Status」元数据")
    match = DATE_RE.search(head)
    if match is None:
        problems.append("缺少「最后更新 / Last updated」日期")
    else:
        value = match.group("date")
        try:
            dt.date.fromisoformat(value)
        except ValueError:
            problems.append(f"「最后更新」日期不是合法日期：{value}")
    return problems


def _path_problems(path: Path, root: Path) -> list[str]:
    """
    检查文档行内代码引用的仓库路径是否存在

    Args:
        path: Markdown 文件
        root: 仓库根目录

    Returns:
        问题描述列表；为空表示通过
    """
    text = _strip_fenced_code(path.read_text(encoding="utf-8"))
    problems: list[str] = []
    for match in INLINE_CODE_RE.finditer(text):
        raw = match.group(1).strip()
        if not raw or any(char in PATH_UNSAFE_CHARS for char in raw):
            continue
        if "..." in raw:
            continue
        # 允许 ``foo/bar.py::symbol`` 形式，只校验路径部分
        target = raw.split("::", 1)[0].rstrip(".,;:")
        if not target.startswith(REPO_PATH_PREFIXES):
            continue
        if target.startswith(IGNORED_PATH_PREFIXES):
            continue
        is_directory = target.endswith("/")
        if not is_directory and not target.endswith(REPO_PATH_SUFFIXES):
            continue
        candidate = root / target.rstrip("/")
        if not candidate.exists():
            line_number = text.count("\n", 0, match.start()) + 1
            problems.append(f"第 {line_number} 行引用的仓库路径不存在：{target}")
    return problems


def _check_root(root: Path) -> tuple[int, list[str]]:
    """
    检查指定仓库根目录下的所有文档

    Args:
        root: 仓库根目录

    Returns:
        ``(检查文件数, 问题列表)``
    """
    files = _docs_markdown_files(root)
    failures: list[str] = []
    docs_root = root / "docs"
    for path in files:
        relative = _relative_posix(path, root)
        # 根文档没有强制元信息块，但同样检查行内代码的仓库路径
        if path.is_relative_to(docs_root):
            for problem in _metadata_problems(path):
                failures.append(f"{relative}: {problem}")
        for problem in _path_problems(path, root):
            failures.append(f"{relative}: {problem}")
    return len(files), failures


def main(argv: list[str] | None = None) -> int:
    """
    执行文档元数据与路径引用检查

    Args:
        argv: 命令行参数；为空时读取 ``sys.argv``

    Returns:
        ``0`` 表示全部通过；``1`` 表示发现问题
    """
    _configure_stdio()
    parser = argparse.ArgumentParser(
        description="检查文档元数据与仓库路径引用",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=PROJECT_ROOT,
        help="仓库根目录，默认为脚本所在仓库",
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()
    checked, failures = _check_root(root)
    if failures:
        for failure in failures:
            print(failure)
        print(f"文档检查失败：{len(failures)} 个问题（共检查 {checked} 个文件）")
        return 1
    print(f"文档元数据与路径引用检查通过（共检查 {checked} 个文件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
