"""
翻译占位符保护与恢复

发送给机器翻译前，把 Markdown 结构、URL、模板占位符、XML 敏感字符与术语表
命中项替换成 ``<x id="N"/>`` 标签，返回后统一校验并恢复，避免标签丢失导致
生成的 Markdown 结构损坏。链接标签与占位符式行内代码中的中文仍会送翻译，
但链接目标、Markdown 标记、代码语法字符与字面输出示例保持原样。Qwen-MT
使用原生 ``terms`` 术语干预时只保护结构（``glossary=None``）；DeepL 路径则把
术语也替换为占位标签。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from glossary import Glossary

# CJK 统一表意文字范围；用于判断是否需要翻译及提取代码中的中文短语
_CJK_RANGES = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
CJK_CHAR_RE = re.compile(f"[{_CJK_RANGES}]")
# 代码占用符式文本中可翻译的中文短语：以一个汉字开头，允许继续包含汉字、
# 空格、数字、ASCII 字母与全角标点；下划线、尖括号、斜杠等代码符号作为边界
CODE_CJK_PHRASE_RE = re.compile(
    rf"[{_CJK_RANGES}](?:[{_CJK_RANGES}0-9A-Za-z \t\u3000-\u303f\uff00-\uffef])*"
)
# 行内代码只有带这些占位符/代码语法线索时才翻译，避免误译字面输出示例
CODE_PLACEHOLDER_HINT_RE = re.compile(r"""[<>=_'"\\/\[\]_~：]""")
# 支持按结构拆分的 Markdown 链接与行内代码模式
LINK_PATTERN = (
    r"(?P<link>(?P<link_start>!?\[)(?P<link_label>[^\]\n]*)"
    r"(?P<link_end>\]\([^)\n]*\)))"
)
REF_LINK_PATTERN = (
    r"(?P<reflink>(?P<ref_start>!?\[)(?P<ref_label>[^\]\n]*)"
    r"(?P<ref_end>\]\[[^\]\n]*\]))"
)
INLINE_CODE_PATTERN = (
    r"(?P<inline_code>(?P<code_marker>`+)(?P<code_content>[^`\n]*)"
    r"(?P=code_marker))"
)
# 其余整体保护的模式；按优先级排列，均使用非捕获组
OTHER_PROTECTED_PATTERNS: tuple[str, ...] = (
    r"<[^>\n]*>",  # HTML 标签、自动链接或尖括号内容
    r"https?://[^\s)\]>]+",  # 裸 URL
    r"%\([^)]+\)[sd]",  # printf 风格命名占位符
    r"\{\{[^{}\n]+\}\}",  # 双花括号占位符
    r"[<>&]",  # 其余 XML 敏感字符逐字符保护
)
# 历史导出的完整保护模式表，保持与文档/测试可见的契约一致
PROTECTED_PATTERNS: tuple[str, ...] = (
    r"!?\[[^\]\n]*\]\([^)\n]*\)",  # Markdown 行内链接/图片
    r"!?\[[^\]\n]*\]\[[^\]\n]*\]",  # Markdown 引用式链接/图片
    r"`+[^`\n]*`+",  # 行内代码
    *OTHER_PROTECTED_PATTERNS,
)
# DeepL 返回的占位标签；兼容自闭合与空成对形式，以及属性空格变化
PLACEHOLDER_RE = re.compile(r'<x\s+id=["\'](?P<id>\d+)["\']\s*(?:/>|>\s*</x>)')


class TokenRestoreError(ValueError):
    """机器翻译返回的占位标签缺失、重复或无法识别。"""


@dataclass(frozen=True)
class TokenizedText:
    """占位符替换后的文本。

    Attributes:
        text: 发送给机器翻译的文本，只含 ``<x id="N"/>`` 标签与普通文本。
        values: 标签编号对应的恢复内容列表。
    """

    text: str
    values: tuple[str, ...]


def code_text_needs_translation(text: str) -> bool:
    """判断代码文本中的中文是否属于应翻译的占位符或 UI 文本。

    仅包含中文和普通标点的字面输出示例（例如 ``上传超时（N 秒）``）不含
    占位符线索，返回 False 以保持原样。

    Args:
        text: 代码块代码行或行内代码内容。

    Returns:
        同时包含汉字与占位符线索时为 True。
    """
    return (
        CJK_CHAR_RE.search(text) is not None
        and CODE_PLACEHOLDER_HINT_RE.search(text) is not None
    )


def build_tokenizer(glossary: Glossary | None) -> re.Pattern[str]:
    """根据术语表构造匹配保护内容与术语的正则。

    链接标签、行内代码内容中的中文短语由 :func:`tokenize` 进一步拆分，
    因此正则分别提供链接与行内代码的命名分组。

    Args:
        glossary: 已校验的术语表；为 None 时只保护结构，不匹配术语
            （适用于 Qwen-MT 这类支持原生术语干预的翻译引擎）。

    Returns:
        带 ``link``、``reflink``、``inline_code``、``protect`` 与可选
        ``term`` 命名分组的预编译正则；术语按长度降序排列在 ``term`` 分支中。
    """
    protected = "|".join(f"(?:{pattern})" for pattern in OTHER_PROTECTED_PATTERNS)
    parts = [
        LINK_PATTERN,
        REF_LINK_PATTERN,
        INLINE_CODE_PATTERN,
        f"(?P<protect>{protected})",
    ]
    term_sources = [term for term, _ in glossary.terms] if glossary is not None else []
    if term_sources:
        terms = "|".join(
            re.escape(source)
            for source in sorted(term_sources, key=lambda item: (-len(item), item))
        )
        parts.append(f"(?P<term>{terms})")
    return re.compile("|".join(parts))


def tokenize(
    text: str, glossary: Glossary | None, pattern: re.Pattern[str]
) -> TokenizedText:
    """把受保护结构与术语替换为占位标签，并允许指定代码内容翻译。

    Args:
        text: 待发送的原始文本。
        glossary: 术语表，用于把命中的术语替换成目标术语；为 None 时只
            替换受保护结构。
        pattern: 由 :func:`build_tokenizer` 构造的正则。

    Returns:
        替换后的文本与标签恢复值列表。
    """
    mapping = glossary.mapping() if glossary is not None else {}
    values: list[str] = []
    chunks: list[str] = []
    term_enabled = "term" in pattern.groupindex

    def emit_token(value: str) -> None:
        """追加一个占位标签并记录恢复值。

        Args:
            value: 恢复时替换回标签位置的原始文本或目标术语。
        """
        token_id = len(values)
        values.append(value)
        chunks.append(f'<x id="{token_id}"/>')

    def scan(segment: str) -> None:
        """扫描文本并输出占位标签与可翻译普通文本。

        Args:
            segment: 待扫描文本（可能是递归拆出的链接标签或中文短语）。
        """
        cursor = 0
        for match in pattern.finditer(segment):
            if match.start() > cursor:
                chunks.append(segment[cursor : match.start()])
            handle_match(match)
            cursor = match.end()
        if cursor < len(segment):
            chunks.append(segment[cursor:])

    def handle_link(match: re.Match[str], start: str, label: str, end: str) -> None:
        """处理链接：仅保护标记与目标，中文标签继续送翻译。

        Args:
            match: 正则匹配对象。
            start: 起始分组名。
            label: 标签分组名。
            end: 结束分组名。
        """
        label_text = match.group(label)
        if CJK_CHAR_RE.search(label_text) is None:
            emit_token(match.group(0))
            return
        emit_token(match.group(start))
        scan(label_text)
        emit_token(match.group(end))

    def handle_inline_code(match: re.Match[str]) -> None:
        """处理行内代码：字面内容整体保护，占位符内容拆分翻译。

        Args:
            match: 行内代码匹配对象。
        """
        marker = match.group("code_marker")
        content = match.group("code_content")
        if not code_text_needs_translation(content):
            emit_token(match.group(0))
            return
        if "：" in content:
            left, right = content.split("：", 1)
            emit_token(marker)
            scan(left)
            chunks.append(": ")
            scan(right.lstrip())
            emit_token(marker)
            return
        full = marker + content + marker
        offset = len(marker)
        cursor = 0
        for phrase_match in CODE_CJK_PHRASE_RE.finditer(content):
            start, end = phrase_match.span()
            phrase = phrase_match.group(0).rstrip(" \t")
            end = start + len(phrase)
            if offset + start > cursor:
                emit_token(full[cursor : offset + start])
            scan(phrase)
            cursor = offset + end
        if cursor < len(full):
            emit_token(full[cursor:])

    def handle_match(match: re.Match[str]) -> None:
        """分派单个正则匹配到术语、链接、行内代码或整体保护。

        Args:
            match: 正则匹配对象。
        """
        if term_enabled:
            term = match.group("term")
            if term is not None:
                emit_token(mapping[term])
                return
        if match.group("link") is not None:
            handle_link(match, "link_start", "link_label", "link_end")
            return
        if match.group("reflink") is not None:
            handle_link(match, "ref_start", "ref_label", "ref_end")
            return
        if match.group("inline_code") is not None:
            handle_inline_code(match)
            return
        emit_token(match.group("protect") or match.group(0))

    scan(text)
    return TokenizedText(text="".join(chunks), values=tuple(values))


def restore(text: str, tokenized: TokenizedText, *, preview: str = "") -> str:
    """把机器翻译结果中的占位标签恢复为原内容。

    Args:
        text: 机器翻译返回的文本。
        tokenized: 发送前记录的占位信息。
        preview: 出错时用于定位的原文片段（截断显示）。

    Returns:
        恢复后的文本。

    Raises:
        TokenRestoreError: 标签数量、编号或格式不符合预期。
    """
    expected_total = len(tokenized.values)
    seen: list[int] = []
    restored_chunks: list[str] = []
    cursor = 0
    for match in PLACEHOLDER_RE.finditer(text):
        token_id = int(match.group("id"))
        if token_id >= expected_total:
            raise TokenRestoreError(
                f"译文出现未知占位标签 id={token_id}：{preview or tokenized.text}"
            )
        restored_chunks.append(text[cursor : match.start()])
        restored_chunks.append(tokenized.values[token_id])
        cursor = match.end()
        seen.append(token_id)
    restored_chunks.append(text[cursor:])
    restored = "".join(restored_chunks)

    if sorted(seen) != list(range(expected_total)):
        raise TokenRestoreError(
            f"占位标签不完整或重复（期望 {expected_total} 个，实际 {len(seen)} 个）："
            f"{preview or tokenized.text}"
        )
    if "<x " in restored or "</x>" in restored:
        raise TokenRestoreError(
            f"译文仍残留无法识别的占位标签：{preview or tokenized.text}"
        )
    return restored
