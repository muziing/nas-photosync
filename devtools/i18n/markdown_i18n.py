"""
Markdown 增量分段与模板还原

POC 只把自然语言片段交给机器翻译，代码块、表格分隔行、列表标记、标题
前缀与引用前缀保持原样。每个可翻译片段以原始文本作为翻译记忆的查找键，
因此修改一个段落时只会重新翻译发生变化的片段。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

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
# 围栏代码块起止标记
FENCE_RE = re.compile(r"^\s*(?P<marker>`{3,}|~{3,})")
FENCE_END_RE = re.compile(r"^\s*(?P<marker>`{3,}|~{3,})\s*$")
# 行首尾空白拆分
AFFIX_RE = re.compile(r"^(?P<leading>\s*)(?P<content>.*?)(?P<trailing>\s*)$", re.S)
# 仅包含中文字符的行才需要翻译，避免把纯链接、日期或英文行送去计费
CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


@dataclass(frozen=True)
class Segment:
    """单个可翻译片段。

    Attributes:
        text: 待翻译的原始文本，同时用作缓存查找键。
        kind: 片段类型（heading/paragraph/list/table/blockquote），便于排查。
    """

    text: str
    kind: str


@dataclass(frozen=True)
class MarkdownTemplate:
    """保留 Markdown 结构的模板。

    Attributes:
        parts: 原文与片段下标的序列；``str`` 原样输出，``int`` 指向
            ``segments`` 中对应片段。
        segments: 去重后的可翻译片段列表。
    """

    parts: tuple[str | int, ...]
    segments: tuple[Segment, ...]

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


def extract_template(text: str) -> MarkdownTemplate:
    """把 Markdown 拆成可复用的原文模板与去重片段。

    Args:
        text: Markdown 原文。

    Returns:
        包含原文结构与可翻译片段的 ``MarkdownTemplate``。

    Notes:
        围栏代码块整体原样保留，并跟踪开闭标记（同种字符且长度不短于开始
        标记）直到结束；表格按单元格拆分，避免机器翻译改写竖线结构。
    """
    parts: list[str | int] = []
    segments: list[Segment] = []
    segment_index: dict[str, int] = {}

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

    fence_char = ""
    fence_length = 0
    for raw_line in text.splitlines(keepends=True):
        line = raw_line.rstrip("\r\n")
        ending = raw_line[len(line) :]

        if fence_length:
            add_raw(raw_line)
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
            add_affixed(list_item.group("content"), "list")
            add_raw(ending)
            continue

        add_affixed(line, "paragraph")
        add_raw(ending)
    return MarkdownTemplate(parts=tuple(parts), segments=tuple(segments))
