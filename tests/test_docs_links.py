"""
文档相对链接检查与中英文档配对检查

扫描根 README 与 docs 目录下的 Markdown 文件，确认所有相对链接都指向
存在的文件或目录。这样在拆分文档、移动目录后，能及时发现断链。

同时检查用户文档与开发文档的中英文配对：中文是唯一事实来源，英文是它的
镜像翻译，每个中文文档都必须在对应位置存在英文版本。

本测试只检查链接目标是否存在，不校验外部 URL，也不校验标题锚点。英文文档按最终
状态互相链接，尚未翻译的目标只要对应中文文档仍在待翻译清单中，就允许暂时缺失。
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

REPO_ROOT = Path(__file__).resolve().parents[1]
MARKDOWN_ROOTS = (
    REPO_ROOT / "README.md",
    REPO_ROOT / "README.en.md",
    REPO_ROOT / "AGENTS.md",
    REPO_ROOT / "CONTRIBUTING.md",
    REPO_ROOT / "CONTRIBUTING.en.md",
    REPO_ROOT / "SECURITY.md",
    REPO_ROOT / "SECURITY.en.md",
    REPO_ROOT / "docs",
)

# 用户文档与开发文档中文源目录；英文镜像与中文同目录，采用
# ``文件名.en.md`` 后缀形式，文件名主体与中文一一对应
USER_DOCS_DIR = REPO_ROOT / "docs" / "user"
DEV_DOCS_DIR = REPO_ROOT / "docs" / "dev"
EN_DOCS_SUFFIX = ".en.md"
LEGACY_EN_DOCS_DIR = USER_DOCS_DIR / "en"

# 尚未完成英文翻译的中文文档（仓库根目录相对路径）。
# 每完成一篇翻译就从这里删除对应条目，全部完成时该集合应为空；
# 若因改名而出现失效条目，检查会失败并提示清理。
PENDING_EN_TRANSLATIONS: frozenset[str] = frozenset()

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


def _chinese_translated_docs() -> list[Path]:
    """
    收集需要有英文镜像的中文用户文档与开发文档

    Returns:
        根 ``README.md``、``docs/user/`` 顶层与 ``docs/dev/`` 递归下的中文
        Markdown 文件；排除 ``dev/archive`` 与以 ``.en.md`` 结尾的英文镜像
    """
    user_docs = [
        path
        for path in sorted(USER_DOCS_DIR.glob("*.md"))
        if not path.name.endswith(EN_DOCS_SUFFIX)
    ]
    dev_docs = [
        path
        for path in sorted(DEV_DOCS_DIR.rglob("*.md"))
        if not path.name.endswith(EN_DOCS_SUFFIX)
        and "archive" not in path.relative_to(DEV_DOCS_DIR).parts
    ]
    return [
        REPO_ROOT / "README.md",
        REPO_ROOT / "CONTRIBUTING.md",
        REPO_ROOT / "SECURITY.md",
        *user_docs,
        *dev_docs,
    ]


def _english_counterpart(path: Path) -> Path:
    """
    推算中文文档对应的英文路径

    Args:
        path: 中文文档路径

    Returns:
        与中文同目录、文件名主体相同且以 ``.en.md`` 结尾的英文镜像；
        根 ``README.md`` 对应 ``README.en.md``
    """
    if path == REPO_ROOT / "README.md":
        return REPO_ROOT / "README.en.md"
    return path.with_name(f"{path.stem}{EN_DOCS_SUFFIX}")


def _chinese_source_for_english(path: Path) -> Path:
    """根据英文镜像路径反推对应的中文源路径。

    Args:
        path: 以 ``.en.md`` 结尾的英文镜像路径。

    Returns:
        同目录下扩展名改回 ``.md`` 的中文源路径。
    """
    return path.with_name(path.name.removesuffix(EN_DOCS_SUFFIX) + ".md")


def _bullets(items: list[str]) -> str:
    """
    把条目渲染为缩进的项目符号列表

    Args:
        items: 待渲染的条目

    Returns:
        每个条目独占一行、带两空格缩进的文本
    """
    return "\n".join(f"  - {item}" for item in items)


def _is_pending_english_target(target: Path) -> bool:
    """
    判断一个缺失的英文路径是否只是尚未翻译

    英文文档之间按最终状态互相链接，被链接的英文版可能还没翻译出来。
    只要它对应的中文源仍在 ``PENDING_EN_TRANSLATIONS`` 中，就允许该链接暂时
    指向不存在的文件；待翻译清单清空后，这条规则自动失效，所有英文链接都必须
    真实存在。

    Args:
        target: 链接解析后的绝对路径

    Returns:
        缺失但属于待翻译英文镜像时为 True
    """
    if target.parent != USER_DOCS_DIR or not target.name.endswith(EN_DOCS_SUFFIX):
        return False
    source_name = target.name.removesuffix(EN_DOCS_SUFFIX) + ".md"
    return f"docs/user/{source_name}" in PENDING_EN_TRANSLATIONS


def test_english_docs_mirror_chinese_sources() -> None:
    """已翻译的中文文档必须有英文镜像，英文镜像不得脱离中文源存在"""
    chinese = {
        path.relative_to(REPO_ROOT).as_posix(): path
        for path in _chinese_translated_docs()
    }

    missing = [
        relative
        for relative, path in sorted(chinese.items())
        if relative not in PENDING_EN_TRANSLATIONS
        and not _english_counterpart(path).is_file()
    ]
    stale = sorted(PENDING_EN_TRANSLATIONS - chinese.keys())

    english_files = [
        *(
            path
            for path in (
                REPO_ROOT / "README.en.md",
                REPO_ROOT / "CONTRIBUTING.en.md",
                REPO_ROOT / "SECURITY.en.md",
            )
            if path.is_file()
        ),
        *sorted(USER_DOCS_DIR.glob(f"*{EN_DOCS_SUFFIX}")),
        *(
            path
            for path in sorted(DEV_DOCS_DIR.rglob(f"*{EN_DOCS_SUFFIX}"))
            if "archive" not in path.relative_to(DEV_DOCS_DIR).parts
        ),
    ]
    expected_english = {
        relative: path
        for relative, path in chinese.items()
        if relative not in PENDING_EN_TRANSLATIONS
    }
    chinese_paths = {path.resolve() for path in expected_english.values()}
    orphan = sorted(
        path.relative_to(REPO_ROOT).as_posix()
        for path in english_files
        if _chinese_source_for_english(path) not in chinese_paths
    )

    problems: list[str] = []
    if missing:
        problems.append("以下文档已完成翻译但缺少英文版:\n" + _bullets(missing))
    if stale:
        problems.append(
            "PENDING_EN_TRANSLATIONS 中存在已不存在的文档（改名或删除后需清理）:\n"
            + _bullets(stale)
        )
    if orphan:
        problems.append("以下英文文档没有对应的中文源文件:\n" + _bullets(orphan))

    assert not problems, "\n\n".join(problems)


def test_legacy_english_docs_directory_is_removed() -> None:
    """英文镜像统一使用 .en.md 后缀，不再保留 docs/user/en/ 目录"""
    assert not LEGACY_EN_DOCS_DIR.exists()


def test_english_user_docs_link_english_mirrors() -> None:
    """英文用户与开发文档指向双语目录的相对链接必须使用 .en.md 镜像"""
    failures: list[str] = []
    english_docs = [
        *sorted(USER_DOCS_DIR.glob(f"*{EN_DOCS_SUFFIX}")),
        *(
            path
            for path in sorted(DEV_DOCS_DIR.rglob(f"*{EN_DOCS_SUFFIX}"))
            if "archive" not in path.relative_to(DEV_DOCS_DIR).parts
        ),
    ]
    index_en = REPO_ROOT / "docs" / "index.en.md"
    if index_en.is_file():
        english_docs.append(index_en)

    for path in english_docs:
        for line_number, target in _iter_links(path):
            path_part = unquote(target.split("#", 1)[0])
            if not path_part.endswith(".md"):
                continue
            resolved = (path.parent / path_part).resolve()
            in_user_docs = resolved.parent == USER_DOCS_DIR
            in_dev_docs = resolved.is_relative_to(DEV_DOCS_DIR) and (
                "archive" not in resolved.relative_to(DEV_DOCS_DIR).parts
            )
            if not (in_user_docs or in_dev_docs):
                continue
            if resolved.name.endswith(EN_DOCS_SUFFIX):
                continue
            relative_path = path.relative_to(REPO_ROOT)
            failures.append(f"{relative_path}:{line_number}: {target}")

    assert not failures, "英文文档引用了中文镜像而非英文镜像:\n" + "\n".join(failures)


def test_configuration_doc_default_block_matches_code() -> None:
    """配置参考的完整默认配置块必须与代码默认值保持一致"""
    import yaml

    from nas_photosync.app.config_defaults import default_config

    doc = (REPO_ROOT / "docs" / "user" / "configuration.md").read_text(encoding="utf-8")
    section = doc.split("## 10. 完整默认配置", 1)[1]
    block = re.search(r"```yaml\n(.*?)\n```", section, re.S)
    assert block is not None, "docs/user/configuration.md 缺少默认配置 YAML 块"
    documented = yaml.safe_load(block.group(1))
    assert documented == default_config()


def test_markdown_relative_links_exist() -> None:
    """所有 Markdown 相对链接都必须指向存在的文件或目录"""
    failures: list[str] = []

    for path in _markdown_files():
        for line_number, target in _iter_links(path):
            path_part = unquote(target.split("#", 1)[0])
            if not path_part:
                continue
            resolved = (path.parent / path_part).resolve()
            if not resolved.exists() and not _is_pending_english_target(resolved):
                relative_path = path.relative_to(REPO_ROOT)
                failures.append(f"{relative_path}:{line_number}: {target}")

    assert not failures, "发现断链:\n" + "\n".join(failures)
