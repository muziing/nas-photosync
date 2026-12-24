"""
翻译占位符保护与恢复

发送给机器翻译前，把 Markdown 结构、行内代码、链接、URL、模板占位符、
XML 敏感字符与术语表命中项替换成 ``<x id="N"/>`` 标签；DeepL 的 XML
标签处理与 Qwen-MT 都会保留这些标签。Qwen-MT 使用原生 ``terms`` 术语
干预时，可以只保护结构而不替换术语（``glossary=None``）。返回后统一校验
标签完整性，避免标签丢失导致生成的 Markdown 结构损坏。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from glossary import Glossary

# 按优先级从高到低排列的保护模式；均使用非捕获组，便于组合成 master regex
PROTECTED_PATTERNS: tuple[str, ...] = (
    r"!?\[[^\]\n]*\]\([^)\n]*\)",  # Markdown 行内链接/图片
    r"!?\[[^\]\n]*\]\[[^\]\n]*\]",  # Markdown 引用式链接/图片
    r"`+[^`\n]*`+",  # 行内代码
    r"<[^>\n]*>",  # HTML 标签、自动链接或尖括号内容
    r"https?://[^\s)\]>]+",  # 裸 URL
    r"%\([^)]+\)[sd]",  # printf 风格命名占位符
    r"\{\{[^{}\n]+\}\}",  # 双花括号占位符
    r"[<>&]",  # 其余 XML 敏感字符逐字符保护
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


def build_tokenizer(glossary: Glossary | None) -> re.Pattern[str]:
    """根据术语表构造匹配保护内容与术语的正则。

    Args:
        glossary: 已校验的术语表；为 None 时只保护结构，不匹配术语
            （适用于 Qwen-MT 这类支持原生术语干预的翻译引擎）。

    Returns:
        带 ``protect`` 与可选 ``term`` 命名分组的预编译正则；术语按长度
        降序排列在 ``term`` 分支中。
    """
    protected = "|".join(f"(?:{pattern})" for pattern in PROTECTED_PATTERNS)
    term_sources = [term for term, _ in glossary.terms] if glossary is not None else []
    if term_sources:
        terms = "|".join(
            re.escape(source)
            for source in sorted(term_sources, key=lambda item: (-len(item), item))
        )
        combined = f"(?P<protect>{protected})|(?P<term>{terms})"
    else:
        combined = f"(?P<protect>{protected})"
    return re.compile(combined)


def tokenize(
    text: str, glossary: Glossary | None, pattern: re.Pattern[str]
) -> TokenizedText:
    """把受保护结构与术语替换为占位标签。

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
    cursor = 0
    for match in pattern.finditer(text):
        if match.start() > cursor:
            chunks.append(text[cursor : match.start()])
        token_id = len(values)
        if match.lastgroup == "term":
            values.append(mapping[match.group("term")])
        else:
            values.append(match.group("protect"))
        chunks.append(f'<x id="{token_id}"/>')
        cursor = match.end()
    if cursor < len(text):
        chunks.append(text[cursor:])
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
