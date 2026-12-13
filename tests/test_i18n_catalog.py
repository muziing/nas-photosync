"""
语言目录完整性检查

用静态分析提取代码中的 ``tr()`` / ``trn()`` msgid，与 ``locales/*.json``
比对，确保没有失效键、译文占位符与原文一致。部分翻译是允许的：缺失的键会
自动回落到英文，因此只检查“目录里有的键必须合法”。
"""

from __future__ import annotations

import ast
import json
import re
from importlib import resources
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "nas_photosync"
LOCALES_DIR = SRC_ROOT / "locales"

# 命名占位符：%(name)s / %(name)d
NAMED_PLACEHOLDER_RE = re.compile(r"%\((?P<name>[^)]+)\)[sd]")

# 位置占位符：%s / %d / %%
POSITIONAL_PLACEHOLDER_RE = re.compile(r"%(?P<conv>[sd%])")


def _placeholder_signature(template: str) -> tuple[list[str], int]:
    """
    提取模板中的占位符签名

    Args:
        template: 消息模板

    Returns:
        ``(命名占位符列表, 位置占位符数量)``；``%%`` 不计入数量
    """
    named = sorted(NAMED_PLACEHOLDER_RE.findall(template))
    positional = sum(
        1
        for match in POSITIONAL_PLACEHOLDER_RE.finditer(template)
        if match.group("conv") != "%"
    )
    return named, positional


def _msgids_from_source() -> set[str]:
    """
    提取源码中所有 tr/trn 的 msgid

    Returns:
        msgid 集合
    """
    msgids: set[str] = set()
    for path in sorted(SRC_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            if name == "tr" and node.args:
                candidate = node.args[0]
                if isinstance(candidate, ast.Constant) and isinstance(
                    candidate.value, str
                ):
                    msgids.add(candidate.value)
            elif name == "trn" and len(node.args) >= 2:
                for candidate in node.args[:2]:
                    if isinstance(candidate, ast.Constant) and isinstance(
                        candidate.value, str
                    ):
                        msgids.add(candidate.value)
    return msgids


def _catalogs() -> dict[str, dict[str, str]]:
    """
    读取所有语言目录

    Returns:
        文件名到目录内容的映射
    """
    result: dict[str, dict[str, str]] = {}
    for path in sorted(LOCALES_DIR.glob("*.json")):
        result[path.name] = json.loads(path.read_text(encoding="utf-8"))
    return result


def test_catalog_files_are_objects_of_strings() -> None:
    """目录必须是字符串到字符串的对象"""
    for name, catalog in _catalogs().items():
        assert isinstance(catalog, dict), name
        for key, value in catalog.items():
            assert isinstance(key, str) and key, name
            assert isinstance(value, str) and value, name


def test_catalog_keys_exist_in_source() -> None:
    """目录里不允许出现代码中不存在的键"""
    msgids = _msgids_from_source()
    dead: list[str] = []
    for name, catalog in _catalogs().items():
        dead.extend(f"{name}: {key}" for key in catalog if key not in msgids)
    assert not dead, "以下目录条目在代码中找不到 tr()/trn() 调用:\n" + "\n".join(dead)


def test_all_source_msgids_are_translated() -> None:
    """源码中的每个 tr/trn msgid 都必须有中文翻译"""
    msgids = _msgids_from_source()
    catalogs = _catalogs()
    missing: list[str] = []
    for name, catalog in catalogs.items():
        for msgid in sorted(msgids - catalog.keys()):
            missing.append(f"{name}: {msgid!r}")
    assert not missing, "以下 msgid 缺少译文:\n" + "\n".join(missing)


def test_translations_keep_placeholders() -> None:
    """译文与原文的占位符必须一致"""
    problems: list[str] = []
    for name, catalog in _catalogs().items():
        for msgid, text in catalog.items():
            if _placeholder_signature(msgid) != _placeholder_signature(text):
                problems.append(f"{name}: {msgid!r} -> {text!r}")
    assert not problems, "占位符不一致:\n" + "\n".join(problems)


def test_catalogs_are_packaged() -> None:
    """目录文件必须随包分发，可通过 importlib.resources 读取"""
    for path in sorted(LOCALES_DIR.glob("*.json")):
        packaged = resources.files("nas_photosync").joinpath("locales", path.name)
        assert packaged.is_file(), path.name
