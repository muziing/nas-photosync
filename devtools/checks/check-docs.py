#!/usr/bin/env python3
"""
检查文档元数据与仓库路径引用

扫描 ``docs/`` 下的 Markdown 文档，确认每篇文档在标题下的元信息块包含
「文档类型 / 状态 / 最后更新」（英文镜像为 Document type / Status /
Last updated）且日期格式合法；同时检查根文档与 ``docs/`` 文档中行内代码
引用的仓库路径（``src/``、``tests/``、``devtools/`` 等）真实存在，避免
文档与代码结构漂移；并检查围栏代码块都带语言标记、用户文档与开发文档
中英文镜像的代码块语言序列一致，避免示例漏译或格式漂移。

用法::

    python devtools/checks/check-docs.py
    python devtools/checks/check-docs.py --root /path/to/repo
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 根文档与文档目录中需要检查路径引用的 Markdown 文件
ROOT_MARKDOWN_FILES = (
    "README.md",
    "README.en.md",
    "AGENTS.md",
    "CONTRIBUTING.md",
    "CONTRIBUTING.en.md",
    "SECURITY.md",
    "SECURITY.en.md",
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
# 围栏代码块起始行；允许列表中的缩进，语言标记可选但后续会被检查
FENCE_LINE_RE = re.compile(r"^[ \t]*```(?P<info>.*)$")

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


def _code_fence_problems(path: Path) -> list[str]:
    """
    检查单篇文档的围栏代码块语言标记

    Args:
        path: 待检查的 Markdown 文件

    Returns:
        问题描述列表；未写语言标记的代码块会逐行报告
    """
    problems: list[str] = []
    in_fence = False
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        match = FENCE_LINE_RE.match(line)
        if match is None:
            continue
        if in_fence:
            in_fence = False
            continue
        in_fence = True
        if not match.group("info").strip():
            problems.append(f"第 {line_number} 行的围栏代码块缺少语言标记")
    return problems


def _fence_languages(path: Path) -> list[str]:
    """
    提取文档中所有围栏代码块的语言标记

    Args:
        path: 待检查的 Markdown 文件

    Returns:
        按出现顺序排列的代码块语言列表；缺少语言时记为空字符串
    """
    languages: list[str] = []
    in_fence = False
    for line in path.read_text(encoding="utf-8").splitlines():
        match = FENCE_LINE_RE.match(line)
        if match is None:
            continue
        in_fence = not in_fence
        if in_fence:
            info = match.group("info").strip()
            languages.append(info.split()[0] if info else "")
    return languages


def _mirror_fence_problems(zh_path: Path, en_path: Path) -> list[str]:
    """
    检查中英文镜像的围栏代码块语言序列是否一致

    Args:
        zh_path: 中文文档路径
        en_path: 对应英文镜像路径

    Returns:
        问题描述列表；数量或任意位置的代码块语言不一致时报告
    """
    zh_blocks = _fence_languages(zh_path)
    en_blocks = _fence_languages(en_path)
    if zh_blocks == en_blocks:
        return []
    return [
        "中英文镜像的围栏代码块语言或数量不一致："
        f"中文 {len(zh_blocks)} 个 {zh_blocks}，英文 {len(en_blocks)} 个 {en_blocks}"
    ]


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
        for problem in _code_fence_problems(path):
            failures.append(f"{relative}: {problem}")
    user_docs_root = docs_root / "user"
    mirror_sources: list[Path] = [
        path
        for path in (
            root / "README.md",
            root / "CONTRIBUTING.md",
            root / "SECURITY.md",
        )
        if path.is_file()
    ]
    if user_docs_root.is_dir():
        mirror_sources.extend(
            path
            for path in sorted(user_docs_root.glob("*.md"))
            if not path.name.endswith(".en.md")
        )
    dev_docs_root = docs_root / "dev"
    if dev_docs_root.is_dir():
        mirror_sources.extend(
            path
            for path in sorted(dev_docs_root.rglob("*.md"))
            if not path.name.endswith(".en.md")
            and "archive" not in path.relative_to(dev_docs_root).parts
        )
    for zh_path in mirror_sources:
        relative_zh = _relative_posix(zh_path, root)
        en_path = zh_path.with_name(f"{zh_path.stem}.en.md")
        if not en_path.is_file():
            failures.append(f"{relative_zh}: 缺少对应的英文镜像 {en_path.name}")
            continue
        for problem in _mirror_fence_problems(zh_path, en_path):
            failures.append(f"{relative_zh}: {problem}")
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
