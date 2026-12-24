"""
术语表加载与指纹计算

术语表使用 YAML 描述中文到英文的固定术语。Qwen-MT 通过
``translation_options.terms`` 做原生术语干预。翻译记忆按每个片段实际命中
的术语集合计算签名，术语表变化时只让命中集合变化的片段失效。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import yaml


class GlossaryError(ValueError):
    """术语表文件格式或内容非法。"""


@dataclass(frozen=True)
class Glossary:
    """不可变的术语集合。

    Attributes:
        terms: ``(源术语, 目标术语)`` 元组，按源术语长度降序排列。
        fingerprint: 术语集合的 SHA-256 指纹，用于让缓存随术语变更失效。
    """

    terms: tuple[tuple[str, str], ...]
    fingerprint: str

    def mapping(self) -> dict[str, str]:
        """返回源术语到目标术语的映射。

        Returns:
            新的字典副本，避免调用方修改内部状态。
        """
        return dict(self.terms)

    def signature_for(self, text: str) -> str:
        """计算文本命中的术语集合签名。

        只把源文本中实际出现的术语对纳入签名；因此新增或修改其他术语不会
        让未命中该术语的翻译记忆条目失效。

        Args:
            text: 源文本片段。

        Returns:
            命中术语对的规范化 JSON 的 SHA-256 十六进制摘要。
        """
        matched = [[source, target] for source, target in self.terms if source in text]
        canonical = json.dumps(matched, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _fingerprint(pairs: list[tuple[str, str]]) -> str:
    """计算术语集合的稳定指纹。

    Args:
        pairs: 术语对列表。

    Returns:
        规范化 JSON 的 SHA-256 十六进制摘要。
    """
    canonical = json.dumps(
        sorted(pairs), ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def load_glossary(path: Path) -> Glossary:
    """读取并校验 YAML 术语表。

    Args:
        path: 术语表 YAML 文件路径。

    Returns:
        校验后的 ``Glossary``。

    Raises:
        GlossaryError: 文件无法读取、顶层格式错误、术语重复或字段非法。
    """
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise GlossaryError(f"无法读取术语表 {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise GlossaryError("术语表顶层必须是映射")
    version = raw.get("version")
    if version != 1:
        raise GlossaryError(f"不支持的术语表版本：{version!r}（期望 1）")
    items = raw.get("terms")
    if not isinstance(items, list):
        raise GlossaryError("术语表的 terms 字段必须是列表")

    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for position, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise GlossaryError(f"第 {position} 条术语必须是映射")
        source = item.get("source")
        target = item.get("target")
        if not isinstance(source, str) or not source.strip():
            raise GlossaryError(f"第 {position} 条术语缺少非空 source")
        if not isinstance(target, str) or not target.strip():
            raise GlossaryError(f"第 {position} 条术语缺少非空 target")
        if source in seen:
            raise GlossaryError(f"术语重复：{source}")
        seen.add(source)
        pairs.append((source, target))

    # 长术语优先，避免短术语抢先匹配长术语的一部分
    pairs.sort(key=lambda pair: (-len(pair[0]), pair[0]))
    return Glossary(terms=tuple(pairs), fingerprint=_fingerprint(pairs))
