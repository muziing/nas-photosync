"""MkDocs 钩子：合并中文正文在源码中的折行

Markdown 会把段落内的单个换行渲染成空格，这对英文是正确行为，但在中文里会在
汉字之间插入多余空格。本模块在 Markdown 解析前处理正文：如果相邻两行在中文
断行处相接，就把它们合并为同一行，同时跳过代码块、标题、列表、表格等结构。

同时为英文站点页面补充英文 meta description，避免英文页面沿用中文站点描述。
"""

from __future__ import annotations

import re

# 中日韩文字、中文标点、全角字符与假名等，用于判断是否处于 CJK 上下文
CJK_RE = re.compile(
    r"[\u2e80-\u2eff\u3000-\u303f\u3040-\u30ff\u3100-\u312f"
    r"\u31a0-\u31bf\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    r"\uff00-\uffef]"
)
# 中文/全角标点与常见中文引号、破折号、省略号：相邻时可无空格拼接
CJK_PUNCT_RE = re.compile(r"[\u2014\u2018-\u201d\u2026\u3000-\u303f\uff00-\uffef]")

# 围栏代码块起始行（``` 或 ~~~，允许缩进）
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
# 引用块行，捕获前缀与正文
QUOTE_RE = re.compile(r"^( {0,3}> ?)(.*)$")
# 列表项行
LIST_RE = re.compile(r"^( {0,3}(?:[-*+]|\d+[.)]) +)(.*)$")
# 任意缩进的新列表项（要求标记后紧跟空白，避免把 **粗体** 误判为列表）
LIST_MARKER_RE = re.compile(r"^[ \t]*(?:[-*+]|\d+[.)])[ \t]+\S")
# 标题、水平线、表格、HTML 块等块级结构行
BLOCK_START_RE = re.compile(r"^ {0,3}(?:#{1,6}\s|>\s?|\||`{3,}|~{3,}|<|[-*_]{3,}\s*$)")


def _is_cjk(char: str) -> bool:
    """判断字符是否属于 CJK 字符或全角标点

    Args:
        char: 单个字符

    Returns:
        属于 CJK 字符集时为 True
    """
    return bool(char and CJK_RE.match(char))


def _is_cjk_punct(char: str) -> bool:
    """判断字符是否属于中文/全角标点

    Args:
        char: 单个字符

    Returns:
        属于中文标点集合时为 True
    """
    return bool(char and CJK_PUNCT_RE.match(char))


def _should_join(prev: str, nxt: str) -> bool:
    """判断两行正文是否应无空格拼接

    只有两侧都处于中文上下文，或断行处包含中文/全角标点时，才去掉换行直接
    拼接；中文与英文单词、行内代码、Markdown 链接之间保留原换行，由 Markdown
    渲染为空格，避免出现 ``Windows跳过``、``到`code` `` 之类的粘连。

    Args:
        prev: 上一行正文
        nxt: 下一行正文

    Returns:
        需要去掉换行直接拼接时返回 True
    """
    prev_text = prev.rstrip()
    nxt_text = nxt.lstrip()
    if not prev_text or not nxt_text:
        return False
    # 显式硬换行（行尾反斜杠或两个空格）必须保留
    if prev.endswith("\\") or prev.endswith("  "):
        return False
    # 行首/行尾的 Markdown 强调标记不可见，判断边界字符时先剥离
    left_core = prev_text.rstrip("*_") or prev_text
    right_core = nxt_text.lstrip("*_") or nxt_text
    last = left_core[-1]
    first = right_core[0]
    if _is_cjk(last) and _is_cjk(first):
        return True
    return _is_cjk_punct(last) or _is_cjk_punct(first)


def _merge_pair(
    prev_line: str,
    cur_line: str,
    cur_has_newline: bool,
    *,
    in_list: bool = False,
) -> str | None:
    """尝试合并相邻两行，返回合并后的行

    Args:
        prev_line: 上一行（不含换行符）
        cur_line: 当前行（不含换行符）
        cur_has_newline: 当前行原本是否带换行符
        in_list: 当前是否位于列表上下文中

    Returns:
        合并后的行；无法合并时返回 None
    """
    newline = "\n" if cur_has_newline else ""
    prev_quote = QUOTE_RE.match(prev_line)
    cur_quote = QUOTE_RE.match(cur_line)
    # 引用块内部折行：保留引用前缀，只拼接正文
    if prev_quote and cur_quote:
        prev_content = prev_quote.group(2)
        cur_content = cur_quote.group(2)
        if LIST_MARKER_RE.match(cur_content) or BLOCK_START_RE.match(cur_content):
            return None
        if _should_join(prev_content, cur_content):
            return (
                prev_quote.group(1)
                + prev_content.rstrip()
                + cur_content.lstrip()
                + newline
            )
        return None
    if bool(prev_quote) != bool(cur_quote):
        return None
    if BLOCK_START_RE.match(prev_line) or BLOCK_START_RE.match(cur_line):
        return None
    # 当前行是新的列表项时不能作为上一行的续行
    if LIST_MARKER_RE.match(cur_line):
        return None
    prev_list = LIST_RE.match(prev_line)
    cur_indent = len(cur_line) - len(cur_line.lstrip(" "))
    # 非列表上下文中的 4 空格续行视为缩进代码块，不合并
    if (
        cur_indent >= 4
        and not prev_line.startswith((" ", "\t"))
        and not (prev_list or in_list)
    ):
        return None
    prev_content = prev_list.group(2) if prev_list else prev_line
    if not _should_join(prev_content, cur_line):
        return None
    return prev_line.rstrip() + cur_line.lstrip() + newline


def merge_cjk_soft_linebreaks(text: str) -> str:
    """合并 Markdown 正文中因中文折行产生的软换行

    Args:
        text: Markdown 原文

    Returns:
        处理后的 Markdown 文本；代码块内容保持原样
    """
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    # 文档一级标题后紧跟的引用块是元信息（类型/状态/最后更新等），必须保留换行
    pending_metadata = False
    in_metadata = False
    in_list = False
    for raw in lines:
        line_without_nl = raw.rstrip("\r\n")
        has_newline = raw.endswith(("\n", "\r"))
        fence = FENCE_RE.match(line_without_nl)
        if fence:
            marker = fence.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            pending_metadata = False
            in_metadata = False
            in_list = False
            out.append(raw)
            continue
        if in_fence:
            out.append(raw)
            continue
        if not line_without_nl.strip():
            out.append(raw)
            # 空行结束元信息引用块，但保留标题后空行等待元信息块的标记
            in_metadata = False
            in_list = False
            continue
        if not out or not any(item.strip() for item in out):
            pending_metadata = bool(re.match(r"^# \S", line_without_nl))
            out.append(raw)
            continue
        if pending_metadata and QUOTE_RE.match(line_without_nl):
            in_metadata = True
            pending_metadata = False
            out.append(raw)
            continue
        if in_metadata:
            if QUOTE_RE.match(line_without_nl):
                out.append(raw)
                continue
            in_metadata = False
        pending_metadata = False
        if LIST_MARKER_RE.match(line_without_nl):
            in_list = True
        elif not line_without_nl.startswith((" ", "\t")) and not QUOTE_RE.match(
            line_without_nl
        ):
            in_list = False
        if out and out[-1].strip():
            prev_line = out[-1].rstrip("\r\n")
            merged = _merge_pair(
                prev_line,
                line_without_nl,
                has_newline,
                in_list=in_list,
            )
            if merged is not None:
                out[-1] = merged
                continue
        out.append(raw)
    return "".join(out)


def on_page_markdown(markdown: str, **kwargs: object) -> str:
    """MkDocs ``on_page_markdown`` 钩子入口

    Args:
        markdown: 页面 Markdown 原文
        **kwargs: MkDocs 传入的其他上下文参数

    Returns:
        合并中文折行后的 Markdown 文本
    """
    return merge_cjk_soft_linebreaks(markdown)


def on_page_context(
    context: dict[str, object],
    **kwargs: object,
) -> dict[str, object]:
    """MkDocs ``on_page_context`` 钩子入口：为英文页面补充英文站点描述

    Args:
        context: 页面模板上下文
        **kwargs: MkDocs 传入的 ``page``、``config``、``nav`` 等对象

    Returns:
        原页面模板上下文
    """
    page = kwargs.get("page")
    config = kwargs.get("config")
    page_file = getattr(page, "file", None)
    if getattr(page_file, "locale", None) != "en":
        return context
    meta = dict(getattr(page, "meta", None) or {})
    extra = getattr(config, "extra", None) or {}
    description = extra.get("site_description_en") if hasattr(extra, "get") else None
    if not meta.get("description") and description:
        meta["description"] = description
        page.meta = meta  # type: ignore[attr-defined]
    return context
