#!/usr/bin/env python3
"""
文档增量翻译入口（百炼 Qwen-MT）

按行/块提取 Markdown 中的中文自然语言片段，结合术语表与基于标准 PO 的
翻译记忆，只把未缓存的片段发送给 Qwen-MT；支持干跑统计待翻译字符、以检查
模式验证英文镜像是否与翻译记忆渲染结果一致，以及字符上限保护。API Key
统一从环境变量 ``DASHSCOPE_API_KEY`` 读取，不写入配置文件或命令行参数。

用法示例::

    export DASHSCOPE_API_KEY="sk-xxxxxxxx"
    uv run python devtools/i18n/translate_docs.py --dry-run docs/dev/README.md
    uv run python devtools/i18n/translate_docs.py docs/dev/README.md
    uv run python devtools/i18n/translate_docs.py --check docs/dev/README.md
    uv run python devtools/i18n/translate_docs.py --check --all
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path

# 脚本位于 devtools/i18n/，直接运行时需要把同目录加入导入路径
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from glossary import Glossary, GlossaryError, load_glossary  # noqa: E402
from markdown_i18n import (  # noqa: E402
    MarkdownTemplate,
    extract_template,
    normalize_rendered_markdown,
    rewrite_relative_links,
)
from qwenmt_client import QwenMTClient, QwenMTError  # noqa: E402
from tokens import (  # noqa: E402
    PLACEHOLDER_RE,
    TokenRestoreError,
    build_tokenizer,
    normalize_english_punctuation,
    restore,
    tokenize,
)
from translation_memory import (  # noqa: E402
    TranslationMemory,
    TranslationMemoryError,
)

PROJECT_ROOT = SCRIPT_DIR.parents[1]
DEFAULT_GLOSSARY = Path("docs/i18n/glossary.zh-en.yaml")
DEFAULT_CACHE = Path("docs/i18n/tm/zh-en.po")
DEFAULT_MAX_CHARS = 50_000
DEFAULT_QWEN_MODEL = "qwen-mt-flash"
QWEN_API_KEY_ENV = "DASHSCOPE_API_KEY"
QWEN_API_URL_ENV = "DASHSCOPE_BASE_URL"
# Qwen-MT 领域提示只支持英文；描述项目语境与占位符保留要求
DEFAULT_DOMAIN_HINT = (
    "Technical documentation for NAS PhotoSync, a command-line tool that syncs "
    "photos from camera SD cards to a NAS. Use concise, formal technical English. "
    'Keep Markdown syntax, code spans, links and <x id="N"/> placeholders intact; '
    "each placeholder must appear exactly once in the translation."
)

# 命令行语言参数接受简短代码或英文全称，内部统一归一化为 zh/en
LANGUAGE_ALIASES: dict[str, str] = {
    "zh": "zh",
    "zh-cn": "zh",
    "zh-hans": "zh",
    "chinese": "zh",
    "en": "en",
    "en-us": "en",
    "en-gb": "en",
    "english": "en",
}
# Qwen-MT 协议要求的语言取值
QWEN_LANGUAGE_NAMES = {"zh": "Chinese", "en": "English"}


def _configure_stdio() -> None:
    """在非 UTF-8 控制台或管道下避免中文输出触发 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass


@dataclass(frozen=True)
class FileTask:
    """单个待处理文档及其模板与待翻译片段。

    Attributes:
        source_path: 中文源文档绝对路径。
        output_path: 英文镜像输出路径。
        template: 拆分后的 Markdown 模板。
        missing: 按出现顺序去重后的待翻译片段文本。
    """

    source_path: Path
    output_path: Path
    template: MarkdownTemplate
    missing: tuple[str, ...]


def _relative_display(path: Path, root: Path) -> str:
    """尽量显示相对仓库根的路径。

    Args:
        path: 目标路径。
        root: 仓库根目录。

    Returns:
        相对 POSIX 路径；不在仓库内时返回绝对路径字符串。
    """
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _resolve_input(raw: str, root: Path) -> Path:
    """解析并校验用户传入的源文档路径。

    Args:
        raw: 命令行传入的路径（相对仓库根或绝对路径）。
        root: 仓库根目录。

    Returns:
        规范化后的源文档绝对路径。

    Raises:
        ValueError: 路径不在仓库内、不存在或不是可翻译的中文 Markdown。
    """
    candidate = (root / raw).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError(f"路径必须位于仓库根目录内：{raw}")
    if not candidate.is_file():
        raise ValueError(f"源文件不存在：{raw}")
    if candidate.suffix != ".md":
        raise ValueError(f"只支持 .md 文档：{raw}")
    if candidate.name.endswith(".en.md"):
        raise ValueError(f"不能把英文镜像作为源文档：{raw}")
    return candidate


def _output_path(source: Path) -> Path:
    """计算中文源文档对应的英文镜像路径。

    Args:
        source: 中文源文档路径。

    Returns:
        同目录 ``<主体>.en.md`` 路径。
    """
    return source.with_name(f"{source.stem}.en.md")


def _prepare_tasks(
    paths: Sequence[str],
    root: Path,
    memory: TranslationMemory,
    *,
    refresh: bool,
) -> list[FileTask]:
    """读取源文档并计算每个文件的待翻译片段。

    Args:
        paths: 命令行源文档路径列表。
        root: 仓库根目录。
        memory: 已加载的翻译记忆缓存。
        refresh: 为 True 时忽略缓存命中结果。

    Returns:
        按输入顺序排列的任务列表。

    Raises:
        ValueError: 源文件不合法或模板处理失败。
    """
    tasks: list[FileTask] = []
    for raw in paths:
        source = _resolve_input(raw, root)
        text = source.read_text(encoding="utf-8")
        template = extract_template(text)
        missing: list[str] = []
        seen: set[str] = set()
        for segment in template.segments:
            if segment.text in seen:
                continue
            seen.add(segment.text)
            if memory.get(segment.text, refresh=refresh) is None:
                missing.append(segment.text)
        tasks.append(
            FileTask(
                source_path=source,
                output_path=_output_path(source),
                template=template,
                missing=tuple(missing),
            )
        )
    return tasks


def _print_stats(
    tasks: Sequence[FileTask],
    root: Path,
    *,
    prefix: str,
) -> int:
    """输出每个文件的片段统计与合计待翻译字符数。

    Args:
        tasks: 待处理任务列表。
        root: 仓库根目录。
        prefix: 输出行前缀（如 ``[dry-run]``）。

    Returns:
        去重后的待翻译源字符总数。
    """
    unique_missing: dict[str, None] = {}
    total_segments = 0
    total_cached = 0
    for task in tasks:
        total_segments += len(task.template.segments)
        cached = len(task.template.segments) - len(task.missing)
        total_cached += cached
        chars = sum(len(item) for item in task.missing)
        output = _relative_display(task.output_path, root)
        source = _relative_display(task.source_path, root)
        print(
            f"{prefix} {source}: 片段 {len(task.template.segments)}，"
            f"缓存命中 {cached}，待翻译 {len(task.missing)}（约 {chars} 字符）"
            f" -> {output}"
        )
        for item in task.missing:
            unique_missing[item] = None
    total_chars = sum(len(item) for item in unique_missing)
    print(
        f"{prefix} 合计：片段 {total_segments}，缓存命中 {total_cached}，"
        f"去重后待翻译 {len(unique_missing)}（约 {total_chars} 字符）"
    )
    return total_chars


def _normalize_language(raw: str) -> str:
    """把命令行语言参数归一化为内部语言代码。

    Args:
        raw: 语言代码或英文全称（例如 ``zh``、``en``、``EN-US``、``Chinese``）。

    Returns:
        归一化后的语言代码（``zh`` 或 ``en``）。

    Raises:
        ValueError: 语言参数不在支持列表内。
    """
    normalized = LANGUAGE_ALIASES.get(raw.strip().lower())
    if normalized is None:
        raise ValueError(f"不支持的语言：{raw}（当前支持 zh/en）")
    return normalized


def _collect_missing(tasks: Sequence[FileTask]) -> list[str]:
    """按出现顺序收集并去重所有任务中缺少译文的片段。

    Args:
        tasks: 任务列表。

    Returns:
        去重后的待翻译片段列表。
    """
    unique_missing: dict[str, None] = {}
    for task in tasks:
        for item in task.missing:
            unique_missing[item] = None
    return list(unique_missing)


def _normalize_translation(text: str, target_lang_code: str) -> str:
    """按目标语言规范机翻文本。

    英文目标会把中文标点转换为英文标点，并清理首尾空白；这一步在
    :func:`restore` 之前调用，确保受保护的行内代码、链接目标与字面示例
    不被改写。其他目标语言只清理首尾空白。

    Args:
        text: 机器翻译返回、仍含占位标签的单个片段。
        target_lang_code: 归一化目标语言代码（``zh`` 或 ``en``）。

    Returns:
        规范化后的译文片段。
    """
    if target_lang_code == "en":
        return normalize_english_punctuation(text)
    return text.strip(" \t")


def _split_tokenized_text(
    text: str,
    *,
    max_chars: int = 400,
    max_tokens: int = 3,
) -> list[str]:
    """把含占位标签的长文本拆成更小的独立片段。

    拆分只发生在占位标签之外的中文标点、空白或字符边界，确保每个
    ``<x id="N"/>`` 标签保持完整；用于单个超长片段丢失占位标签时的
    降级重译。结果去掉首尾空白并过滤空片段。

    Args:
        text: 已经过 :func:`tokenize` 替换的文本。
        max_chars: 单个片段的目标字符上限。
        max_tokens: 单个片段的目标占位标签数量上限。

    Returns:
        拆分后的片段列表；无法再拆分时只返回单个片段。
    """
    if (
        len(text) <= max_chars
        and sum(1 for _ in PLACEHOLDER_RE.finditer(text)) <= max_tokens
    ):
        return [text] if text else []
    chunks: list[str] = []
    start = 0
    index = 0
    tokens = 0
    last_break: int | None = None
    while index < len(text):
        match = PLACEHOLDER_RE.match(text, index)
        if match is not None:
            index = match.end()
            tokens += 1
            if tokens >= max_tokens and last_break is not None and last_break > start:
                chunks.append(text[start:last_break].strip())
                start = last_break
                index = start
                tokens = 0
                last_break = None
                continue
            if index - start >= max_chars:
                chunks.append(text[start:index].strip())
                start = index
                tokens = 0
                last_break = None
            continue
        char = text[index]
        index += 1
        if char in "。；！？，、;!?\n" or char.isspace():
            last_break = index
            if tokens >= max_tokens and last_break > start:
                chunks.append(text[start:last_break].strip())
                start = last_break
                index = start
                tokens = 0
                last_break = None
                continue
        if index - start >= max_chars:
            cut = last_break if last_break is not None and last_break > start else index
            chunks.append(text[start:cut].strip())
            start = cut
            index = cut
            tokens = 0
            last_break = None
    if start < len(text):
        chunks.append(text[start:].strip())
    return [chunk for chunk in chunks if chunk]


def _placeholder_ids(text: str) -> list[str]:
    """提取文本中占位标签的 id 列表，用于校验拆分重译结果。

    Args:
        text: 含或不含占位标签的文本。

    Returns:
        按出现顺序排列的占位标签 id 列表。
    """
    return [match.group("id") for match in PLACEHOLDER_RE.finditer(text)]


def _translate_fragment_fallback(
    client: QwenMTClient,
    fragment: str,
    target_lang_code: str,
    *,
    max_chars: int = 400,
    max_tokens: int = 3,
) -> tuple[str, int]:
    """占位标签多次丢失时，把片段拆小后逐块翻译并校验标签。

    Args:
        client: Qwen-MT 客户端。
        fragment: 已经过 tokenize 的待翻译片段。
        target_lang_code: 归一化目标语言代码。
        max_chars: 子片段字符上限。
        max_tokens: 子片段占位标签上限。

    Returns:
        ``(仍含占位标签的合并译文, 额外消耗 Token 数)``。

    Raises:
        TokenRestoreError: 片段无法继续拆分，或子片段仍丢失占位标签。
    """
    split_chars = max_chars
    split_tokens = max_tokens
    chunks = _split_tokenized_text(
        fragment, max_chars=split_chars, max_tokens=split_tokens
    )
    # 只有两个标签的短句默认仍会满足上限，需要继续降低阈值直到按标点拆开
    while len(chunks) <= 1 and (split_tokens > 1 or split_chars > 100):
        split_tokens = max(1, split_tokens // 2)
        split_chars = max(100, split_chars // 2)
        chunks = _split_tokenized_text(
            fragment, max_chars=split_chars, max_tokens=split_tokens
        )
    if len(chunks) <= 1:
        raise TokenRestoreError("占位标签不完整或重复，且无法继续拆分为更小片段")
    translated_parts: list[str] = []
    total_tokens = 0
    for chunk in chunks:
        result = client.translate([chunk])
        total_tokens += result.total_tokens
        normalized = _normalize_translation(result.texts[0], target_lang_code)
        expected = _placeholder_ids(chunk)
        if sorted(expected) != sorted(_placeholder_ids(normalized)):
            nested_text, nested_tokens = _translate_fragment_fallback(
                client,
                chunk,
                target_lang_code,
                max_chars=max(100, max_chars // 2),
                max_tokens=max(1, max_tokens // 2),
            )
            translated_parts.append(nested_text)
            total_tokens += nested_tokens
            continue
        translated_parts.append(normalized)
    combined = " ".join(part.strip() for part in translated_parts if part.strip())
    return combined, total_tokens


def _translate_missing_qwen(
    items: Sequence[str],
    memory: TranslationMemory,
    glossary: Glossary,
    *,
    api_key: str,
    endpoint_override: str | None,
    model: str,
    domain_hint: str,
    min_interval: float,
    source_lang: str,
    target_lang: str,
    target_lang_code: str,
) -> tuple[str, int, str]:
    """把待翻译片段发送给 Qwen-MT 并写入缓存。

    术语通过 ``translation_options.terms`` 原生干预，占位标签只保护
    Markdown 结构与模板占位符。

    Args:
        items: 去重后的待翻译片段列表。
        memory: 翻译记忆缓存。
        glossary: 术语表。
        api_key: 百炼 API Key。
        endpoint_override: 可选的兼容模式 API 基地址。
        model: Qwen-MT 模型 ID。
        domain_hint: 英文领域提示；为空字符串时不传。
        min_interval: 相邻请求的最小间隔秒数。
        source_lang: 源语言英文全称。
        target_lang: 目标语言英文全称。
        target_lang_code: 归一化目标语言代码（``zh`` 或 ``en``）。

    Returns:
        ``(provider 标识, 总 Token 数, 用量描述)``。

    Raises:
        QwenMTError: API 调用失败。
        TokenRestoreError: 返回译文占位标签不完整。
    """
    provider = f"qwen-mt:{model}"
    if not items:
        return provider, 0, "Token"

    client = QwenMTClient(
        api_key,
        endpoint=endpoint_override,
        model=model,
        source_lang=source_lang,
        target_lang=target_lang,
        domain_hint=domain_hint or None,
        terms=glossary.terms,
        min_interval=min_interval,
    )
    pattern = build_tokenizer()
    tokenized = [tokenize(item, pattern) for item in items]
    result = client.translate([item.text for item in tokenized])
    total_tokens = result.total_tokens
    for source_text, tokenized_text, translated in zip(
        items, tokenized, result.texts, strict=True
    ):
        preview = source_text.replace("\n", " ")[:60]
        try:
            normalized = _normalize_translation(translated, target_lang_code)
            restored = restore(normalized, tokenized_text, preview=preview)
        except TokenRestoreError:
            # 批量上下文偶发丢失占位标签时，对该条单独重译一次再校验
            retry = client.translate([tokenized_text.text])
            total_tokens += retry.total_tokens
            normalized = _normalize_translation(retry.texts[0], target_lang_code)
            try:
                restored = restore(normalized, tokenized_text, preview=preview)
            except TokenRestoreError as retry_error:
                # 超长片段在单条重译时仍可能丢标签，拆成安全小片段逐块翻译
                try:
                    fallback_text, fallback_tokens = _translate_fragment_fallback(
                        client,
                        tokenized_text.text,
                        target_lang_code,
                    )
                    total_tokens += fallback_tokens
                    restored = restore(fallback_text, tokenized_text, preview=preview)
                except TokenRestoreError:
                    raise retry_error from None
        memory.set(source_text, restored, provider=provider)
    return provider, total_tokens, "Token"


def _render_task(
    task: FileTask,
    memory: TranslationMemory,
    *,
    planned_mirrors: Collection[Path] = (),
) -> str:
    """用缓存译文渲染单个文档。

    Args:
        task: 文档任务。
        memory: 已包含所需译文的缓存。
        planned_mirrors: 本次批量翻译计划生成的英文镜像路径集合。

    Returns:
        渲染后的英文 Markdown；相对文档链接会按目标英文镜像是否存在
        或是否在本次计划输出中改写为 ``*.en.md``。
    """
    translations: list[str] = []
    for segment in task.template.segments:
        value = memory.get(segment.text)
        if value is None:
            raise ValueError("渲染时仍有片段缺少译文，请检查翻译缓存")
        translations.append(value)
    rendered = task.template.render(translations)
    rewritten = rewrite_relative_links(
        rendered, task.source_path, planned_mirrors=planned_mirrors
    )
    return normalize_rendered_markdown(
        rewritten, text_fence_blocks=task.template.text_fence_blocks
    )


def _check_tasks(
    tasks: Sequence[FileTask],
    memory: TranslationMemory,
    root: Path,
) -> int:
    """检查英文镜像是否与缓存渲染结果一致，不访问网络也不写文件。

    Args:
        tasks: 任务列表。
        memory: 翻译记忆缓存。
        root: 仓库根目录。

    Returns:
        全部通过返回 0，否则返回 1。
    """
    failures: list[str] = []
    planned_mirrors = {task.output_path for task in tasks}
    for task in tasks:
        source = _relative_display(task.source_path, root)
        output = _relative_display(task.output_path, root)
        if task.missing:
            failures.append(f"{source}: 有 {len(task.missing)} 个片段缺少缓存译文")
            continue
        expected = _render_task(task, memory, planned_mirrors=planned_mirrors)
        if not task.output_path.is_file():
            failures.append(f"{source}: 缺少英文镜像 {output}")
            continue
        actual = task.output_path.read_text(encoding="utf-8")
        if actual != expected:
            failures.append(f"{source}: 英文镜像 {output} 与缓存渲染结果不一致")
    if failures:
        for failure in failures:
            print(failure, file=sys.stderr)
        print(f"翻译检查失败：{len(failures)} 个问题", file=sys.stderr)
        return 1
    print(f"翻译检查通过（共 {len(tasks)} 个文件）")
    return 0


def _discover_dev_docs(root: Path) -> list[str]:
    """发现 ``docs/dev`` 下需要维护英文镜像的全部中文文档。

    排除 ``docs/dev/archive`` 与已有 ``.en.md`` 英文镜像，返回按路径排序的
    仓库相对 POSIX 路径，供 ``--all`` 与离线检查使用。

    Args:
        root: 仓库根目录。

    Returns:
        按路径排序的中文 Markdown 源文档相对路径列表。

    Raises:
        ValueError: ``docs/dev`` 目录不存在。
    """
    dev_root = root / "docs" / "dev"
    if not dev_root.is_dir():
        raise ValueError(f"开发文档目录不存在：{dev_root}")
    paths: list[str] = []
    for path in sorted(dev_root.rglob("*.md")):
        if path.name.endswith(".en.md"):
            continue
        relative = path.relative_to(root)
        if "archive" in relative.parts:
            continue
        paths.append(relative.as_posix())
    return paths


def build_parser() -> argparse.ArgumentParser:
    """构造命令行参数解析器。

    Returns:
        配置好的 ``ArgumentParser``。
    """
    parser = argparse.ArgumentParser(
        description="按段落缓存增量翻译 Markdown 文档（百炼 Qwen-MT）",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="待翻译的中文 Markdown 源文档路径；与 --all 二选一",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=PROJECT_ROOT,
        help="仓库根目录，默认为当前项目根目录",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="选择 docs/dev 下全部中文文档（排除 archive 与 .en.md 镜像）",
    )
    parser.add_argument(
        "--model",
        default=None,
        help=(
            f"Qwen-MT 模型 ID，默认 {DEFAULT_QWEN_MODEL}（"
            "可选 qwen-mt-plus/flash/lite）"
        ),
    )
    parser.add_argument(
        "--domain-hint",
        default=DEFAULT_DOMAIN_HINT,
        help="Qwen-MT 英文领域提示，默认内置项目语境提示；传空字符串表示不发送",
    )
    parser.add_argument(
        "--min-interval",
        type=float,
        default=1.0,
        help="Qwen-MT 相邻请求最小间隔秒数，默认 1.0（对应 RPM 60 限流）",
    )
    parser.add_argument(
        "--glossary",
        type=Path,
        default=None,
        help=f"术语表 YAML 路径，默认 <root>/{DEFAULT_GLOSSARY.as_posix()}",
    )
    parser.add_argument(
        "--cache",
        type=Path,
        default=None,
        help=f"翻译记忆 PO 路径，默认 <root>/{DEFAULT_CACHE.as_posix()}",
    )
    parser.add_argument(
        "--source-lang",
        default="zh",
        help="源语言代码（zh/en）或英文全称，默认 zh",
    )
    parser.add_argument(
        "--target-lang",
        default="en",
        help="目标语言代码（zh/en）或英文全称，默认 en",
    )
    parser.add_argument(
        "--endpoint",
        default=None,
        help=(f"覆盖翻译 API 基地址（也可用环境变量 {QWEN_API_URL_ENV}）"),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只统计片段与待翻译字符数，不访问网络也不写文件",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="不访问网络，检查英文镜像是否与缓存渲染结果一致",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="忽略机器译文缓存重新翻译；人工审核（reviewed）条目保持不变",
    )
    parser.add_argument(
        "--max-chars",
        type=int,
        default=DEFAULT_MAX_CHARS,
        help=(
            f"单次运行允许的新增待翻译字符上限，默认 {DEFAULT_MAX_CHARS}；"
            "设为 0 表示不限制"
        ),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """执行命令行入口。

    Args:
        argv: 命令行参数；为空时读取 ``sys.argv``。

    Returns:
        进程退出码：0 成功，1 检查失败，2 输入/配置/API 错误。
    """
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.dry_run and args.check:
        parser.error("--dry-run 与 --check 不能同时使用")
    if args.max_chars < 0:
        parser.error("--max-chars 不能为负数")
    if args.min_interval < 0:
        parser.error("--min-interval 不能为负数")
    if args.all and args.paths:
        parser.error("--all 不能与显式文档路径同时使用")
    if not args.all and not args.paths:
        parser.error("请指定待翻译的中文文档路径，或使用 --all 选择 docs/dev 全部文档")

    root = args.root.resolve()
    glossary_path = (
        args.glossary if args.glossary is not None else root / DEFAULT_GLOSSARY
    )
    cache_path = args.cache if args.cache is not None else root / DEFAULT_CACHE
    model = args.model or DEFAULT_QWEN_MODEL

    try:
        source_lang = _normalize_language(args.source_lang)
        target_lang = _normalize_language(args.target_lang)
        glossary = load_glossary(glossary_path)
        memory = TranslationMemory(
            cache_path,
            source_lang=source_lang,
            target_lang=target_lang,
            glossary=glossary,
        )
        paths = _discover_dev_docs(root) if args.all else list(args.paths)
        tasks = _prepare_tasks(
            paths,
            root,
            memory,
            refresh=args.refresh,
        )

        if args.check:
            return _check_tasks(tasks, memory, root)

        provider_desc = f"qwen-mt（模型 {model}）"
        if args.dry_run:
            print(f"[dry-run] provider={provider_desc}")
            _print_stats(tasks, root, prefix="[dry-run]")
            print("[dry-run] 未读取 API Key、未访问网络、未写入文件")
            return 0

        print(f"[plan] provider={provider_desc}")
        missing_chars = _print_stats(tasks, root, prefix="[plan]")
        items = _collect_missing(tasks)
        if args.max_chars > 0 and missing_chars > args.max_chars:
            print(
                f"错误：本次待翻译约 {missing_chars} 字符，超过 --max-chars "
                f"{args.max_chars}；确认后将 --max-chars 提高或设为 0",
                file=sys.stderr,
            )
            return 2

        api_key = os.environ.get(QWEN_API_KEY_ENV, "").strip()
        if items and not api_key:
            key_hint = (
                "请到 https://bailian.console.aliyun.com/ 获取百炼 API Key，"
                f"然后在当前终端执行 export {QWEN_API_KEY_ENV}='sk-...'"
                "（不要在仓库或命令行参数中保存 Key）。"
            )
            print(
                f"错误：存在待翻译片段，但环境变量 {QWEN_API_KEY_ENV} 未设置。\n"
                + key_hint,
                file=sys.stderr,
            )
            return 2

        endpoint_override = args.endpoint or os.environ.get(QWEN_API_URL_ENV) or None
        try:
            provider, usage_amount, usage_label = _translate_missing_qwen(
                items,
                memory,
                glossary,
                api_key=api_key,
                endpoint_override=endpoint_override,
                model=model,
                domain_hint=args.domain_hint,
                min_interval=args.min_interval,
                source_lang=QWEN_LANGUAGE_NAMES[source_lang],
                target_lang=QWEN_LANGUAGE_NAMES[target_lang],
                target_lang_code=target_lang,
            )
        finally:
            # 翻译中途失败时也把已成功写入内存的片段落盘，避免重复消耗
            if items and memory.has_pending_changes:
                memory.save()
        if items:
            usage_text = "未知" if usage_amount is None else str(usage_amount)
            print(
                f"翻译完成：{len(items)} 个片段，"
                f"{usage_label} {usage_text}，来源 {provider}"
            )

        planned_mirrors = {task.output_path for task in tasks}
        for task in tasks:
            output_text = _render_task(task, memory, planned_mirrors=planned_mirrors)
            source = _relative_display(task.source_path, root)
            output = _relative_display(task.output_path, root)
            if task.output_path.is_file() and (
                task.output_path.read_text(encoding="utf-8") == output_text
            ):
                print(f"未变化：{output}（源 {source}）")
                continue
            task.output_path.parent.mkdir(parents=True, exist_ok=True)
            task.output_path.write_text(output_text, encoding="utf-8", newline="\n")
            print(f"已写入：{output}（源 {source}）")
        return 0
    except (
        QwenMTError,
        GlossaryError,
        TranslationMemoryError,
        TokenRestoreError,
    ) as exc:
        detail = str(exc)
        trace_id = getattr(exc, "trace_id", None)
        if trace_id:
            detail += f"（请求追踪号: {trace_id}）"
        print(f"错误：{detail}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
