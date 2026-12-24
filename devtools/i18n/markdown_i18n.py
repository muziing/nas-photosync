"""
Markdown 增量分段、模板还原与英文镜像链接重写

把 Markdown 拆成可翻译的中文自然语言片段与原样结构，保留标题、列表、
引用、表格、代码块与换行；同时提取代码块中的中文注释、``text`` 示意图
以及代码占位符中的中文短语。每个可翻译片段以原始文本作为翻译记忆的
查找键，因此修改一个段落时只会重新翻译发生变化的片段。渲染英文镜像后，
可按目标英文镜像是否存在，把相对 Markdown 链接改写为 ``*.en.md``。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path

from tokens import (
    CJK_CHAR_RE,
    CJK_PUNCTUATION_RE,
    CODE_CJK_PHRASE_RE,
    code_text_needs_translation,
    normalize_english_punctuation,
)

# 标题：前缀保留 # 和空格，正文翻译，保留行尾空白
HEADING_RE = re.compile(
    r"^(?P<prefix>\s{0,3}#{1,6}[ \t]+)(?P<content>.+?)(?P<suffix>[ \t]*)$"
)
# 列表项：保留缩进、列表符号和任务列表复选框
LIST_ITEM_RE = re.compile(
    r"^(?P<prefix>\s*(?:[-*+]|\d+[.)])[ \t]+(?:\[[ xX]\][ \t]+)?)(?P<content>.*)$"
)
# 引用块：保留一层或多层 > 前缀
BLOCKQUOTE_RE = re.compile(r"^(?P<prefix>\s*(?:>[ \t]?)+)(?P<content>.*)$")
# 表格分隔行，例如 | --- | :---: |
TABLE_SEPARATOR_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$")
# 水平分隔线
HORIZONTAL_RULE_RE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
# 围栏代码块起止标记；info 为可选语言标识
FENCE_RE = re.compile(r"^\s*(?P<marker>`{3,}|~{3,})(?P<info>.*)$")
FENCE_END_RE = re.compile(r"^\s*(?P<marker>`{3,}|~{3,})\s*$")
# 行首尾空白拆分
AFFIX_RE = re.compile(r"^(?P<leading>\s*)(?P<content>.*?)(?P<trailing>\s*)$", re.S)
# 支持 # 注释语法的常见代码围栏语言
HASH_COMMENT_LANGS = frozenset(
    {
        "bash",
        "sh",
        "shell",
        "zsh",
        "console",
        "yaml",
        "yml",
        "ini",
        "toml",
        "powershell",
        "ps1",
        "python",
        "py",
        "ruby",
        "rb",
        "perl",
        "pl",
        "dockerfile",
        "conf",
        "cfg",
        "fstab",
    }
)
# 行内代码范围与 Markdown 相对链接目标
INLINE_CODE_RE = re.compile(r"`+[^`\n]*`+")
LINK_DEST_RE = re.compile(
    r"(?P<prefix>\]\(\s*)(?P<dest><[^>\n]*>|[^\s)]+)"
    r"(?P<suffix>(?:\s+[\"'][^\"']*[\"'])?\s*\))"
)
REFERENCE_DEF_RE = re.compile(
    r"^(?P<prefix>\s*\[[^\]\n]+\]:\s*)(?P<dest><[^>\n]*>|\S+)(?P<suffix>\s*)$"
)
# text 围栏中分隔对齐列的连续空白；要求两侧都是非空白字符，避免拆开行首缩进
TEXT_FENCE_GAP_RE = re.compile(r"(?<=\S)(?P<gap>[ \t]{2,})(?=\S)")


@dataclass(frozen=True)
class Segment:
    """单个可翻译片段。

    Attributes:
        text: 待翻译的原始文本，同时用作缓存查找键。
        kind: 片段类型（heading/paragraph/list/table/blockquote/code-comment/
            code-placeholder/code-text），便于排查。
    """

    text: str
    kind: str


@dataclass(frozen=True)
class TextFenceRow:
    """``text`` 围栏中一行多列内容的源对齐信息。

    Attributes:
        column_count: 该行的列间隔数量（单元格数减一）。
        original_starts: 每个列间隔后下一列在源文中的显示列起点。
    """

    column_count: int
    original_starts: tuple[int, ...]


@dataclass(frozen=True)
class MarkdownTemplate:
    """保留 Markdown 结构的模板。

    Attributes:
        parts: 原文与片段下标的序列；``str`` 原样输出，``int`` 指向
            ``segments`` 中对应片段。
        segments: 去重后的可翻译片段列表。
        text_fence_blocks: 每个 ``text`` 围栏块逐行的源对齐信息；单列表行为
            None，供渲染后按原列起点重新对齐译文。
    """

    parts: tuple[str | int, ...]
    segments: tuple[Segment, ...]
    text_fence_blocks: tuple[tuple[TextFenceRow | None, ...], ...] = ()

    def render(self, translations: Sequence[str]) -> str:
        """按片段译文渲染完整 Markdown。

        Args:
            translations: 与 ``segments`` 等长、按顺序排列的译文。

        Returns:
            渲染后的 Markdown 文本。

        Raises:
            ValueError: 译文数量与片段数量不一致。
        """
        if len(translations) != len(self.segments):
            raise ValueError(
                f"译文数量 {len(translations)} 与片段数量 {len(self.segments)} 不一致"
            )
        chunks: list[str] = []
        for part in self.parts:
            if isinstance(part, int):
                chunks.append(translations[part])
            else:
                chunks.append(part)
        return "".join(chunks)


def _has_cjk(text: str) -> bool:
    """判断文本是否包含需要翻译的汉字。

    Args:
        text: 待判断文本。

    Returns:
        包含 CJK 统一表意文字时为 True。
    """
    return CJK_CHAR_RE.search(text) is not None


def _find_comment_marker(line: str, language: str) -> int | None:
    """在代码行中查找注释起始位置。

    只在已知支持 ``#`` 注释的语言中识别，并跳过单双引号字符串；``#``
    必须位于行首或空白字符之后，避免误把 URL 片段或颜色值当作注释。

    Args:
        line: 不含换行符的代码行。
        language: 围栏语言标识（小写）。

    Returns:
        ``#`` 在行中的下标；没有注释时返回 None。
    """
    if language not in HASH_COMMENT_LANGS:
        return None
    in_single = False
    in_double = False
    escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_single:
            if char == "'":
                in_single = False
            continue
        if in_double:
            if char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
            continue
        if char == "'":
            in_single = True
            continue
        if char == '"':
            in_double = True
            continue
        if char == "#" and (index == 0 or line[index - 1].isspace()):
            return index
    return None


def _split_code_comment(line: str, language: str) -> tuple[str, str, str, str] | None:
    """把代码行拆成代码、注释标记、注释正文与尾随空白。

    Args:
        line: 不含换行符的代码行。
        language: 围栏语言标识（小写）。

    Returns:
        没有注释时返回 None；否则返回 ``(代码部分, 标记与空白, 注释正文,
        尾随空白)``，四段按顺序拼接后与原始行完全一致。
    """
    marker_index = _find_comment_marker(line, language)
    if marker_index is None:
        return None
    code_part = line[:marker_index]
    marker = line[marker_index]
    after_marker = line[marker_index + 1 :]
    gap_match = re.match(r"[ \t]*", after_marker)
    gap = gap_match.group(0) if gap_match is not None else ""
    rest = after_marker[len(gap) :]
    content = rest.rstrip(" \t")
    trailing = rest[len(content) :]
    return code_part, marker + gap, content, trailing


def _split_aligned_cells(line: str) -> tuple[list[str], list[str]]:
    """按连续两个以上空白切分 ``text`` 围栏行，同时保留原始分隔空白。

    Args:
        line: 不含换行符的 ``text`` 围栏内容行。

    Returns:
        ``(cells, gaps)``：单元格列表与相邻单元格之间的原始空白列表；
        没有对齐分隔时返回单元素 ``cells`` 与空 ``gaps``。
    """
    cells: list[str] = []
    gaps: list[str] = []
    cursor = 0
    for match in TEXT_FENCE_GAP_RE.finditer(line):
        cells.append(line[cursor : match.start()])
        gaps.append(match.group("gap"))
        cursor = match.end()
    cells.append(line[cursor:])
    return cells, gaps


def _text_fence_row_hint(line: str) -> TextFenceRow | None:
    """计算 ``text`` 围栏行的源列对齐信息。

    Args:
        line: 不含换行符的 ``text`` 围栏内容行。

    Returns:
        含多列分隔时返回 ``TextFenceRow``，否则返回 None。
    """
    cells, gaps = _split_aligned_cells(line)
    if not gaps:
        return None
    original_starts: list[int] = []
    position = 0
    for column in range(len(gaps)):
        position += _display_width(cells[column])
        position += _display_width(gaps[column])
        original_starts.append(position)
    return TextFenceRow(
        column_count=len(gaps),
        original_starts=tuple(original_starts),
    )


def _split_table_row(line: str) -> list[str]:
    """按未转义且不在行内代码中的竖线切分表格行。

    Args:
        line: 单行 Markdown 表格行（不含换行符）。

    Returns:
        片段列表；每个片段的结尾保留分隔竖线，拼回后与原行完全一致。
    """
    pieces: list[str] = []
    start = 0
    in_code = False
    index = 0
    while index < len(line):
        char = line[index]
        if char == "\\" and index + 1 < len(line):
            index += 2
            continue
        if char == "`":
            run = 1
            while index + run < len(line) and line[index + run] == "`":
                run += 1
            in_code = not in_code
            index += run
            continue
        if char == "|" and not in_code:
            pieces.append(line[start : index + 1])
            start = index + 1
        index += 1
    pieces.append(line[start:])
    return pieces


def _is_continuation_line(line: str, *, allow_lazy: bool) -> bool:
    """判断一行能否作为段落或列表项的软换行续行。

    Args:
        line: 不含换行符的候选行。
        allow_lazy: 是否允许无缩进的延迟续行（普通段落使用）。

    Returns:
        非空且不是标题、列表项、引用、表格、围栏或分隔线的可合并行。
    """
    stripped = line.strip()
    if not stripped:
        return False
    if (
        FENCE_RE.match(line) is not None
        or HEADING_RE.match(line) is not None
        or BLOCKQUOTE_RE.match(line) is not None
        or LIST_ITEM_RE.match(line) is not None
        or TABLE_SEPARATOR_RE.match(line) is not None
        or HORIZONTAL_RULE_RE.match(line) is not None
        or stripped.startswith("|")
    ):
        return False
    return True if allow_lazy else line[:1].isspace()


def extract_template(text: str) -> MarkdownTemplate:
    """把 Markdown 拆成可复用的原文模板与去重片段。

    Args:
        text: Markdown 原文。

    Returns:
        包含原文结构与可翻译片段的 ``MarkdownTemplate``。

    Notes:
        围栏代码块跟踪同种字符且长度不短于开始标记的结束行；``text``
        围栏按自然语言行翻译，其他代码块只翻译中文注释与占位符中的中文
        短语，代码本体与缩进保持不变。表格按单元格拆分，避免机器翻译
        改写竖线结构。普通段落与列表项的软换行续行会先合并为一段再翻译，
        避免句子与行内代码被拆断导致上下文丢失或占位标签丢失。
    """
    parts: list[str | int] = []
    segments: list[Segment] = []
    segment_index: dict[str, int] = {}
    text_fence_blocks: list[tuple[TextFenceRow | None, ...]] = []
    current_text_hints: list[TextFenceRow | None] = []

    def add_raw(raw: str) -> None:
        """追加原样文本，并合并相邻的原样片段。

        Args:
            raw: 原样输出文本。
        """
        if not raw:
            return
        if parts and isinstance(parts[-1], str):
            parts[-1] = parts[-1] + raw
        else:
            parts.append(raw)

    def add_segment(content: str, kind: str) -> None:
        """追加可翻译片段或原样文本。

        Args:
            content: 片段正文。
            kind: 片段类型。
        """
        if not content or not _has_cjk(content):
            add_raw(content)
            return
        existing = segment_index.get(content)
        if existing is None:
            existing = len(segments)
            segment_index[content] = existing
            segments.append(Segment(text=content, kind=kind))
        parts.append(existing)

    def add_affixed(raw: str, kind: str) -> None:
        """拆分首尾空白后翻译中间正文。

        Args:
            raw: 含空白边界的原始文本。
            kind: 片段类型。
        """
        match = AFFIX_RE.match(raw)
        if match is None:
            add_raw(raw)
            return
        add_raw(match.group("leading"))
        add_segment(match.group("content"), kind)
        add_raw(match.group("trailing"))

    def add_code_chunks(raw: str) -> None:
        """提取代码行中占位符式中文短语，其余代码原样保留。

        Args:
            raw: 非注释的代码文本片段。
        """
        if not raw:
            return
        if not _has_cjk(raw) or not code_text_needs_translation(raw):
            add_raw(raw)
            return
        cursor = 0
        for match in CODE_CJK_PHRASE_RE.finditer(raw):
            start, end = match.span()
            phrase = match.group(0).rstrip(" \t")
            end = start + len(phrase)
            if start > cursor:
                add_raw(raw[cursor:start])
            add_segment(phrase, "code-placeholder")
            cursor = end
        if cursor < len(raw):
            add_raw(raw[cursor:])

    def add_fence_content(raw_line: str, line: str, ending: str, language: str) -> None:
        """处理围栏代码块内部的一行。

        Args:
            raw_line: 含换行符的原始行。
            line: 不含换行符的代码行。
            ending: 原始行尾换行符。
            language: 围栏语言标识（小写）。
        """
        if language == "text":
            # text 围栏中的列分隔空白作为原样结构保留，只翻译各单元格内容，
            # 防止机翻折叠空格破坏示意图对齐
            cells, gaps = _split_aligned_cells(line)
            for index, cell in enumerate(cells):
                add_affixed(cell, "code-text")
                if index < len(gaps):
                    add_raw(gaps[index])
            current_text_hints.append(_text_fence_row_hint(line))
            add_raw(ending)
            return
        split = _split_code_comment(line, language)
        if split is None:
            add_code_chunks(line)
            add_raw(ending)
            return
        code_part, marker, content, trailing = split
        add_code_chunks(code_part)
        add_raw(marker)
        add_segment(content, "code-comment")
        add_raw(trailing + ending)

    fence_char = ""
    fence_length = 0
    fence_language = ""
    raw_lines = text.splitlines(keepends=True)
    line_index = 0
    while line_index < len(raw_lines):
        raw_line = raw_lines[line_index]
        line_index += 1
        line = raw_line.rstrip("\r\n")
        ending = raw_line[len(line) :]

        if fence_length:
            end_match = FENCE_END_RE.match(line)
            if (
                end_match is not None
                and end_match.group("marker")[0] == fence_char
                and len(end_match.group("marker")) >= fence_length
            ):
                if fence_language == "text":
                    text_fence_blocks.append(tuple(current_text_hints))
                    current_text_hints.clear()
                add_raw(raw_line)
                fence_char = ""
                fence_length = 0
                fence_language = ""
                continue
            add_fence_content(raw_line, line, ending, fence_language)
            continue

        fence_match = FENCE_RE.match(line)
        if fence_match is not None:
            marker = fence_match.group("marker")
            fence_char = marker[0]
            fence_length = len(marker)
            info = fence_match.group("info").strip()
            fence_language = info.split()[0].lower() if info else ""
            current_text_hints.clear()
            add_raw(raw_line)
            continue

        stripped = line.strip()
        if not stripped or HORIZONTAL_RULE_RE.match(line):
            add_raw(raw_line)
            continue
        if TABLE_SEPARATOR_RE.match(line):
            add_raw(raw_line)
            continue

        heading = HEADING_RE.match(line)
        if heading is not None:
            add_raw(heading.group("prefix"))
            add_segment(heading.group("content"), "heading")
            add_raw(heading.group("suffix") + ending)
            continue

        if "|" in line and not line.lstrip().startswith(">"):
            cells = _split_table_row(line)
            if len(cells) > 1:
                for cell in cells[:-1]:
                    add_affixed(cell[:-1], "table")
                    add_raw("|")
                add_affixed(cells[-1], "table")
                add_raw(ending)
                continue

        quote = BLOCKQUOTE_RE.match(line)
        if quote is not None:
            add_raw(quote.group("prefix"))
            add_affixed(quote.group("content"), "blockquote")
            add_raw(ending)
            continue

        list_item = LIST_ITEM_RE.match(line)
        if list_item is not None:
            add_raw(list_item.group("prefix"))
            content_parts = [list_item.group("content")]
            last_ending = ending
            while line_index < len(raw_lines):
                candidate_raw = raw_lines[line_index]
                candidate = candidate_raw.rstrip("\r\n")
                candidate_ending = candidate_raw[len(candidate) :]
                if not _is_continuation_line(candidate, allow_lazy=False):
                    break
                content_parts.append(candidate.strip())
                last_ending = candidate_ending
                line_index += 1
            add_affixed(" ".join(content_parts), "list")
            add_raw(last_ending)
            continue

        paragraph_parts = [line]
        last_ending = ending
        while line_index < len(raw_lines):
            candidate_raw = raw_lines[line_index]
            candidate = candidate_raw.rstrip("\r\n")
            candidate_ending = candidate_raw[len(candidate) :]
            if not _is_continuation_line(candidate, allow_lazy=True):
                break
            paragraph_parts.append(candidate.strip())
            last_ending = candidate_ending
            line_index += 1
        if len(paragraph_parts) > 1:
            add_affixed(" ".join(paragraph_parts), "paragraph")
        else:
            add_affixed(line, "paragraph")
        add_raw(last_ending)
    if fence_length and fence_language == "text":
        text_fence_blocks.append(tuple(current_text_hints))
    return MarkdownTemplate(
        parts=tuple(parts),
        segments=tuple(segments),
        text_fence_blocks=tuple(text_fence_blocks),
    )


def _rewrite_link_target(
    raw_dest: str,
    source_path: Path,
    planned_mirrors: Collection[Path],
) -> str | None:
    """尝试把单个 Markdown 链接目标改写为英文镜像路径。

    Args:
        raw_dest: 原始目标文本，可能带尖括号包裹。
        source_path: 当前中文源文档路径。
        planned_mirrors: 本次批量翻译计划生成的英文镜像绝对路径集合，用于
            在同批英文镜像尚未写盘时仍能正确识别目标。

    Returns:
        改写后的目标文本；不是相对 ``.md``、目标不存在、已是英文镜像或
        对应英文镜像不存在时返回 None。
    """
    wrapped = raw_dest.startswith("<") and raw_dest.endswith(">")
    inner = raw_dest[1:-1] if wrapped else raw_dest
    if not inner or "://" in inner or inner.startswith(("#", "mailto:", "/")):
        return None
    path, hash_sep, anchor = inner.partition("#")
    if not path.endswith(".md") or path.endswith(".en.md"):
        return None
    target = (source_path.parent / path).resolve()
    if not target.is_file():
        return None
    english_mirror = target.with_name(f"{target.stem}.en.md")
    if not english_mirror.is_file() and english_mirror not in planned_mirrors:
        return None
    rewritten = f"{path[:-3]}.en.md{hash_sep}{anchor}"
    return f"<{rewritten}>" if wrapped else rewritten


def _rewrite_links_in_line(
    line: str,
    source_path: Path,
    planned_mirrors: Collection[Path],
) -> str:
    """重写单行 Markdown 中相对链接的目标路径。

    Args:
        line: 不含换行符的 Markdown 行。
        source_path: 当前中文源文档路径。
        planned_mirrors: 本次批量翻译计划生成的英文镜像绝对路径集合。

    Returns:
        行内相对文档链接改写为英文镜像后的文本；行内代码保持不变。
    """
    inline_code_ranges = [
        (match.start(), match.end()) for match in INLINE_CODE_RE.finditer(line)
    ]

    def inside_inline_code(position: int) -> bool:
        """判断位置是否落在行内代码范围内。

        Args:
            position: 行内字符下标。

        Returns:
            位于行内代码内时为 True。
        """
        return any(start <= position < end for start, end in inline_code_ranges)

    def replace_link(match: re.Match[str]) -> str:
        """替换单个 Markdown 链接目标。

        Args:
            match: ``LINK_DEST_RE`` 匹配对象。

        Returns:
            替换后的链接片段；无法改写时返回原文本。
        """
        if inside_inline_code(match.start()):
            return match.group(0)
        rewritten = _rewrite_link_target(
            match.group("dest"), source_path, planned_mirrors
        )
        if rewritten is None:
            return match.group(0)
        return match.group("prefix") + rewritten + match.group("suffix")

    rewritten_line = LINK_DEST_RE.sub(replace_link, line)
    reference = REFERENCE_DEF_RE.match(rewritten_line)
    if reference is not None:
        rewritten = _rewrite_link_target(
            reference.group("dest"), source_path, planned_mirrors
        )
        if rewritten is not None:
            rewritten_line = (
                reference.group("prefix") + rewritten + reference.group("suffix")
            )
    return rewritten_line


def rewrite_relative_links(
    text: str,
    source_path: Path,
    *,
    planned_mirrors: Collection[Path] = (),
) -> str:
    """把英文镜像中的相对 Markdown 链接改写为对应英文镜像。

    只改写同时满足以下条件的链接：目标是相对路径的 ``.md`` 文档、目标
    文件存在、且目标同目录存在 ``*.en.md`` 英文镜像（或该镜像位于本次
    批量翻译的计划输出中）；保留 ``#anchor``，跳过外部 URL、绝对路径、
    行内代码与围栏代码块。指向没有英文镜像的开发文档（如 ``docs/dev/``）
    的链接保持原样。

    Args:
        text: 渲染后的英文 Markdown 文本。
        source_path: 中文源文档路径，用于解析相对链接。
        planned_mirrors: 本次批量翻译计划生成的英文镜像绝对路径集合。

    Returns:
        重写链接后的 Markdown 文本。
    """
    resolved_planned = {path.resolve() for path in planned_mirrors}
    parts: list[str] = []
    fence_char = ""
    fence_length = 0
    for raw_line in text.splitlines(keepends=True):
        line = raw_line.rstrip("\r\n")
        ending = raw_line[len(line) :]
        if fence_length:
            parts.append(raw_line)
            end_match = FENCE_END_RE.match(line)
            if (
                end_match is not None
                and end_match.group("marker")[0] == fence_char
                and len(end_match.group("marker")) >= fence_length
            ):
                fence_char = ""
                fence_length = 0
            continue
        fence_match = FENCE_RE.match(line)
        if fence_match is not None:
            marker = fence_match.group("marker")
            fence_char = marker[0]
            fence_length = len(marker)
            parts.append(raw_line)
            continue
        parts.append(
            _rewrite_links_in_line(line, source_path, resolved_planned) + ending
        )
    return "".join(parts)


def _display_width(text: str) -> int:
    """计算文本在等宽终端中的显示宽度。

    Args:
        text: 待计算文本。

    Returns:
        东亚宽字符按 2 列、组合字符按 0 列、其余字符按 1 列累计的宽度。
    """
    width = 0
    for char in text:
        if unicodedata.combining(char):
            continue
        width += 2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1
    return width


def _align_text_fence_block(
    lines: Sequence[str],
    hint_rows: Sequence[TextFenceRow | None] | None = None,
) -> list[str]:
    """重排单个 ``text`` 围栏块的列对齐。

    仅当块内所有含多列的行具有相同单元格数量时才重排，避免改动
    多段箭头流程图。目标列起点优先沿用源文档列起点，放不下时扩展到
    最长译文单元格后再留两个空格；因此译文变长也不会互相挤压。

    Args:
        lines: 围栏块内不含换行符的内容行列表。
        hint_rows: 与 ``lines`` 对应的源列对齐信息；缺失时从当前渲染文本
            推算原始列起点。

    Returns:
        与输入等长的对齐后行列表。
    """
    parsed = [_split_aligned_cells(line) for line in lines]
    row_indexes = [index for index, (_, gaps) in enumerate(parsed) if gaps]
    if not row_indexes:
        return list(lines)
    if hint_rows is not None and len(hint_rows) == len(lines):
        row_hints = [hint_rows[index] for index in row_indexes]
        if any(hint is None for hint in row_hints):
            return list(lines)
        first_hint = row_hints[0]
        assert first_hint is not None
        column_count = first_hint.column_count
        if any(
            hint is None
            or hint.column_count != column_count
            or len(parsed[index][0]) != column_count + 1
            for hint, index in zip(row_hints, row_indexes, strict=True)
        ):
            return list(lines)
        original_starts = [
            max(hint.original_starts[column] for hint in row_hints if hint is not None)
            for column in range(column_count)
        ]
    else:
        cell_count = len(parsed[row_indexes[0]][0])
        if any(len(parsed[index][0]) != cell_count for index in row_indexes):
            return list(lines)
        column_count = cell_count - 1
        original_starts = [0] * column_count
        for index in row_indexes:
            cells, gaps = parsed[index]
            position = 0
            for column in range(column_count):
                position += _display_width(cells[column])
                position += _display_width(gaps[column])
                original_starts[column] = max(original_starts[column], position)

    target_starts: list[int] = []
    for column in range(column_count):
        if column == 0:
            max_end = max(_display_width(parsed[index][0][0]) for index in row_indexes)
        else:
            max_end = max(
                target_starts[column - 1] + _display_width(parsed[index][0][column])
                for index in row_indexes
            )
        target_starts.append(max(original_starts[column], max_end + 2))

    result = list(lines)
    for index in row_indexes:
        cells = parsed[index][0]
        chunks = [cells[0]]
        current_width = _display_width(cells[0])
        for column in range(column_count):
            padding = max(2, target_starts[column] - current_width)
            chunks.append(" " * padding)
            chunks.append(cells[column + 1])
            current_width += padding + _display_width(cells[column + 1])
        result[index] = "".join(chunks)
    return result


def _normalize_line_punctuation(line: str) -> str:
    """规范化一行渲染文本中行内代码之外的中文标点。

    Args:
        line: 不含换行符的 Markdown 行。

    Returns:
        行内代码保持原样、其余中文标点规范为英文后的行文本。
    """
    if CJK_PUNCTUATION_RE.search(line) is None:
        return line
    chunks: list[str] = []
    cursor = 0
    for match in INLINE_CODE_RE.finditer(line):
        chunks.append(
            normalize_english_punctuation(
                line[cursor : match.start()], strip_whitespace=False
            )
        )
        chunks.append(match.group(0))
        cursor = match.end()
    chunks.append(normalize_english_punctuation(line[cursor:], strip_whitespace=False))
    return "".join(chunks)


def normalize_rendered_markdown(
    text: str,
    *,
    text_fence_blocks: Sequence[Sequence[TextFenceRow | None]] = (),
) -> str:
    """规范化渲染后 Markdown 的 ``text`` 围栏对齐与行尾空白。

    Args:
        text: 已渲染并完成链接改写的英文镜像文本。
        text_fence_blocks: 与文本中 ``text`` 围栏块按顺序对应的源列对齐
            信息；缺省时退回按渲染文本自身推算列起点。

    Returns:
        重排同构多列 ``text`` 围栏并移除所有行尾空格/制表符后的文本。
    """
    output: list[str] = []
    fence_char = ""
    fence_length = 0
    fence_language = ""
    block_lines: list[str] = []
    block_endings: list[str] = []
    block_index = 0
    current_hints: Sequence[TextFenceRow | None] | None = None

    def flush_block() -> None:
        """把累计的 text 围栏内容按对齐结果写回输出。"""
        if not block_lines:
            return
        aligned = _align_text_fence_block(block_lines, current_hints)
        output.extend(
            line + ending for line, ending in zip(aligned, block_endings, strict=True)
        )
        block_lines.clear()
        block_endings.clear()

    for raw_line in text.splitlines(keepends=True):
        line = raw_line.rstrip("\r\n")
        ending = raw_line[len(line) :]
        if fence_length:
            end_match = FENCE_END_RE.match(line)
            if (
                end_match is not None
                and end_match.group("marker")[0] == fence_char
                and len(end_match.group("marker")) >= fence_length
            ):
                if fence_language == "text":
                    flush_block()
                    current_hints = None
                output.append(raw_line)
                fence_char = ""
                fence_length = 0
                fence_language = ""
                continue
            if fence_language == "text":
                block_lines.append(line)
                block_endings.append(ending)
            else:
                output.append(raw_line)
            continue
        fence_match = FENCE_RE.match(line)
        if fence_match is not None:
            marker = fence_match.group("marker")
            fence_char = marker[0]
            fence_length = len(marker)
            info = fence_match.group("info").strip()
            fence_language = info.split()[0].lower() if info else ""
            if fence_language == "text":
                if block_index < len(text_fence_blocks):
                    current_hints = text_fence_blocks[block_index]
                else:
                    current_hints = None
                block_index += 1
            output.append(raw_line)
            continue
        output.append(_normalize_line_punctuation(line) + ending)

    if fence_length and fence_language == "text":
        flush_block()

    normalized: list[str] = []
    for raw_line in output:
        line = raw_line.rstrip("\r\n")
        ending = raw_line[len(line) :]
        normalized.append(line.rstrip(" \t") + ending)
    return "".join(normalized)
