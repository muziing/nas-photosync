"""
翻译记忆缓存

缓存按源语言、目标语言与源文本计算键，保存最终译文；条目同时记录术语表
指纹，术语表变化后旧译文自动失效并重新翻译。缓存文件采用先写临时文件再
原子替换的方式保存，避免中断留下半截 JSON。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

CACHE_VERSION = 1


class TranslationMemoryError(ValueError):
    """翻译记忆缓存文件损坏或格式不合法。"""


class TranslationMemory:
    """基于 JSON 文件的翻译记忆。"""

    def __init__(
        self,
        path: Path,
        *,
        source_lang: str,
        target_lang: str,
        glossary_fingerprint: str,
    ) -> None:
        """加载或初始化缓存。

        Args:
            path: 缓存 JSON 文件路径。
            source_lang: 源语言代码。
            target_lang: 目标语言代码。
            glossary_fingerprint: 当前术语表指纹。

        Raises:
            TranslationMemoryError: 现有文件无法解析或语言不匹配。
        """
        self.path = path
        self.source_lang = source_lang
        self.target_lang = target_lang
        self.glossary_fingerprint = glossary_fingerprint
        self._entries: dict[str, dict[str, Any]] = {}
        if path.is_file():
            self._load()

    def _load(self) -> None:
        """从磁盘读取缓存文件。

        Raises:
            TranslationMemoryError: 文件损坏或版本不支持。
        """
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise TranslationMemoryError(
                f"翻译缓存文件无法读取或解析 {self.path}: {exc}"
            ) from exc
        if not isinstance(raw, dict) or raw.get("version") != CACHE_VERSION:
            raise TranslationMemoryError(
                f"翻译缓存版本不合法（期望 {CACHE_VERSION}）：{self.path}"
            )
        if (
            raw.get("source_lang") != self.source_lang
            or raw.get("target_lang") != self.target_lang
        ):
            raise TranslationMemoryError(
                "翻译缓存的语言对与当前参数不一致："
                f"{raw.get('source_lang')}->{raw.get('target_lang')}，"
                f"当前 {self.source_lang}->{self.target_lang}"
            )
        entries = raw.get("entries")
        if not isinstance(entries, dict):
            raise TranslationMemoryError("翻译缓存的 entries 字段必须是对象")
        for key, entry in entries.items():
            if not isinstance(key, str) or not isinstance(entry, dict):
                raise TranslationMemoryError("翻译缓存条目格式不合法")
            if not isinstance(entry.get("translation"), str):
                raise TranslationMemoryError("翻译缓存条目缺少 translation")
        self._entries = dict(entries)

    def _key(self, text: str) -> str:
        """计算源文本的缓存键。

        Args:
            text: 原始片段文本。

        Returns:
            SHA-256 十六进制摘要。
        """
        material = f"{self.source_lang}\x00{self.target_lang}\x00{text}".encode()
        return hashlib.sha256(material).hexdigest()

    def get(self, text: str) -> str | None:
        """读取片段译文，术语表指纹不一致时视为未命中。

        Args:
            text: 原始片段文本。

        Returns:
            命中的译文；未命中或术语表已变化时返回 None。
        """
        entry = self._entries.get(self._key(text))
        if entry is None:
            return None
        if entry.get("glossary_fingerprint") != self.glossary_fingerprint:
            return None
        translation = entry.get("translation")
        return translation if isinstance(translation, str) else None

    def set(self, text: str, translation: str, *, provider: str) -> None:
        """写入或覆盖一条缓存。

        Args:
            text: 原始片段文本。
            translation: 恢复占位符后的最终译文。
            provider: 译文来源标识（例如 ``deepl:api-free.deepl.com``）。
        """
        self._entries[self._key(text)] = {
            "source": text,
            "translation": translation,
            "glossary_fingerprint": self.glossary_fingerprint,
            "provider": provider,
        }

    def save(self) -> None:
        """原子写入缓存文件。

        Raises:
            OSError: 目录创建或写入失败。
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": CACHE_VERSION,
            "source_lang": self.source_lang,
            "target_lang": self.target_lang,
            "glossary_fingerprint": self.glossary_fingerprint,
            "entries": dict(sorted(self._entries.items())),
        }
        text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
        handle = tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            delete=False,
            dir=str(self.path.parent),
            prefix=self.path.name + ".",
            suffix=".tmp",
        )
        temp_path = Path(handle.name)
        try:
            with handle:
                handle.write(text)
            os.replace(temp_path, self.path)
        except OSError:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
