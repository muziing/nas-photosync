"""
日志语言门禁

日志固定英文，便于跨语言排障与检索；用户可见文案才允许走 ``tr()``。
本测试静态扫描所有 ``logger.*()`` 的第一段消息、``_warn_once()`` 的消息
参数，以及 ``SyncResult`` 的 ``message`` 字段，禁止出现中文字符。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "nas_photosync"

CJK_RE = re.compile(r"[\u4e00-\u9fff]")

LOG_LEVELS = frozenset({"debug", "info", "warning", "error", "critical", "exception"})

# 间接调用 logger.warning 的辅助函数：函数名 -> 消息参数下标
LOG_HELPER_MESSAGE_ARGS = {"_warn_once": 1}


def _literal_text(node: ast.expr) -> str | None:
    """
    取出字符串常量或 f-string 中的字面量文本

    Args:
        node: 表达式节点

    Returns:
        字面量文本；不是字符串表达式时返回 ``None``
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            value.value
            for value in node.values
            if isinstance(value, ast.Constant) and isinstance(value.value, str)
        )
    return None


def _offending_lines() -> list[str]:
    """
    收集日志与结果消息中包含中文的位置

    Returns:
        ``文件:行号: 消息`` 列表
    """
    problems: list[str] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr in LOG_LEVELS
                and node.args
            ):
                text = _literal_text(node.args[0])
                if text is not None and CJK_RE.search(text):
                    problems.append(f"{path}:{node.lineno}: {text}")
            func_name = getattr(func, "id", None)
            if func_name in LOG_HELPER_MESSAGE_ARGS:
                index = LOG_HELPER_MESSAGE_ARGS[func_name]
                if len(node.args) > index:
                    text = _literal_text(node.args[index])
                    if text is not None and CJK_RE.search(text):
                        problems.append(f"{path}:{node.lineno}: {text}")
            if func_name == "SyncResult":
                for keyword in node.keywords:
                    if keyword.arg != "message":
                        continue
                    text = _literal_text(keyword.value)
                    if text is not None and CJK_RE.search(text):
                        problems.append(f"{path}:{node.lineno}: {text}")
    return problems


def test_logs_are_english() -> None:
    """日志与 SyncResult.message 不得包含中文"""
    problems = _offending_lines()
    assert not problems, "日志必须使用英文:\n" + "\n".join(problems)
