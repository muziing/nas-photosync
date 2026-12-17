"""文档站点钩子测试

验证中文折行合并钩子的基本行为：只合并正文中文软换行，不破坏英文换行、
代码块、列表与文档头部元信息块。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_hook() -> ModuleType:
    """加载文档站点的中文折行钩子模块

    Returns:
        已导入的钩子模块
    """
    path = REPO_ROOT / "hooks" / "cjk_linebreak.py"
    spec = importlib.util.spec_from_file_location("cjk_linebreak", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_merges_chinese_soft_linebreaks() -> None:
    """中文段落中的单换行应被去掉，直接拼接"""
    hook = _load_hook()
    source = "这是第一行中文\n继续第二行中文。\n\n这是下一段。\n"
    assert hook.merge_cjk_soft_linebreaks(source) == (
        "这是第一行中文继续第二行中文。\n\n这是下一段。\n"
    )


def test_preserves_english_soft_linebreaks() -> None:
    """英文单词之间的换行应保留为空格，不能直接粘连"""
    hook = _load_hook()
    source = "English line one\ncontinues on line two.\n"
    assert hook.merge_cjk_soft_linebreaks(source) == source


def test_preserves_fenced_code_blocks() -> None:
    """围栏代码块内的中文换行必须保持原样"""
    hook = _load_hook()
    source = "```text\n第一行中文\n第二行中文\n```\n"
    assert hook.merge_cjk_soft_linebreaks(source) == source


def test_preserves_metadata_blockquote_lines() -> None:
    """一级标题后的元信息引用块每个字段独占一行"""
    hook = _load_hook()
    source = (
        "# 标题\n\n"
        "> 文档类型：使用指南\n"
        "> 状态：当前\n"
        "> 最后更新：2026-12-17\n\n"
        "正文第一行\n正文第二行\n"
    )
    result = hook.merge_cjk_soft_linebreaks(source)
    assert "> 文档类型：使用指南\n> 状态：当前\n> 最后更新：2026-12-17\n" in result
    assert "正文第一行正文第二行" in result


def test_merges_blockquote_and_list_continuations() -> None:
    """普通引用块与列表项的续行也应合并中文折行"""
    hook = _load_hook()
    source = "> 引用第一行中文\n> 引用第二行中文\n\n- 列表第一行中文\n  列表续行中文\n"
    result = hook.merge_cjk_soft_linebreaks(source)
    assert "> 引用第一行中文引用第二行中文" in result
    assert "- 列表第一行中文列表续行中文" in result
