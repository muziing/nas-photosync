"""
基于标准 PO 文件的翻译记忆

翻译记忆使用 gettext PO 格式保存，便于人工审校、版本控制以及被 Poedit、
Weblate 等标准本地化工具读取。每个条目以源文本作为 ``msgid``、最终译文
作为 ``msgstr``，并在注释中记录 provider 与命中的术语集合签名；修改术语表
时只让实际命中变化术语的条目失效，避免整份术语表变化导致全量重译。

人工审校条目可在 PO 中保留 ``#, reviewed`` 标记：这类条目优先于机器翻译，
不会被普通重译覆盖，也不会因 ``--refresh`` 被重新发送给翻译引擎。标记
``#, fuzzy`` 的条目视为待审校草稿，读取时按未命中处理。
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path

from babel.messages.catalog import Catalog, Message
from babel.messages.pofile import PoFileError, read_po, write_po
from glossary import Glossary

PROVIDER_PREFIX = "provider:"
GLOSSARY_PREFIX = "glossary-sig:"
DEFAULT_PROVIDER = "qwen-mt:qwen-mt-flash"
HEADER_COMMENT = (
    "# NAS PhotoSync documentation translation memory.\n"
    "# Machine-generated entries can be retranslated; human-reviewed entries\n"
    '# keep the "reviewed" flag and are preserved by --refresh.\n'
)
SOURCE_LANGUAGE_PREFIX = "# Source-Language:"


class TranslationMemoryError(ValueError):
    """翻译记忆文件损坏、格式不合法或语言对不匹配。"""


@dataclass(frozen=True)
class _MemoryEntry:
    """单条翻译记忆。

    Attributes:
        source: 中文源文本，对应 PO 条目的 ``msgid``。
        translation: 最终译文，对应 PO 条目的 ``msgstr``。
        provider: 译文来源标识，例如 ``qwen-mt:qwen-mt-flash``。
        glossary_signature: 当前条目命中术语集合的签名。
        reviewed: 是否已经人工审核；为 True 时不参与自动重译。
        fuzzy: 是否带有 PO ``fuzzy`` 标记；为 True 时读取视为未命中。
        auto_comments: 保留的非元数据提取注释。
        user_comments: 保留的译者注释。
    """

    source: str
    translation: str
    provider: str
    glossary_signature: str
    reviewed: bool = False
    fuzzy: bool = False
    auto_comments: tuple[str, ...] = ()
    user_comments: tuple[str, ...] = ()


def _canonical_language(raw: str) -> str:
    """把语言参数归一化为内部使用的 ``zh`` / ``en``。

    Args:
        raw: 语言代码或英文全称。

    Returns:
        归一化后的语言代码。

    Raises:
        TranslationMemoryError: 语言不在支持范围内。
    """
    value = raw.strip().lower().replace("_", "-")
    if value.startswith("zh"):
        return "zh"
    if value.startswith("en"):
        return "en"
    raise TranslationMemoryError(f"不支持的翻译记忆语言：{raw}")


def _split_metadata(message: Message) -> tuple[str, str, tuple[str, ...]]:
    """从 PO 提取注释中分离 provider、术语签名与普通注释。

    Args:
        message: Babel 解析出的单条 PO 消息。

    Returns:
        ``(provider, glossary_signature, extra_comments)``。
    """
    provider = ""
    signature = ""
    extra: list[str] = []
    for comment in message.auto_comments:
        if comment.startswith(PROVIDER_PREFIX):
            provider = comment[len(PROVIDER_PREFIX) :].strip()
        elif comment.startswith(GLOSSARY_PREFIX):
            signature = comment[len(GLOSSARY_PREFIX) :].strip()
        else:
            extra.append(comment)
    return provider or DEFAULT_PROVIDER, signature, tuple(extra)


class TranslationMemory:
    """基于标准 PO 文件的增量翻译记忆。"""

    def __init__(
        self,
        path: Path,
        *,
        source_lang: str,
        target_lang: str,
        glossary: Glossary,
    ) -> None:
        """加载或初始化 PO 翻译记忆。

        Args:
            path: PO 文件路径；不存在时初始化为空记忆。
            source_lang: 源语言代码或英文全称。
            target_lang: 目标语言代码或英文全称。
            glossary: 当前术语表，用于按条目计算命中术语签名。

        Raises:
            TranslationMemoryError: 现有文件无法解析、格式不合法或语言不匹配。
        """
        self.path = path
        self.source_lang = _canonical_language(source_lang)
        self.target_lang = _canonical_language(target_lang)
        self.glossary = glossary
        self._entries: dict[str, _MemoryEntry] = {}
        self._dirty = False
        self._headers: dict[str, str] = {}
        if path.is_file():
            self._load()

    @property
    def has_pending_changes(self) -> bool:
        """返回内存中是否有尚未落盘的译文变更。

        Returns:
            自上次加载或保存后写入或更新过条目时为 True。
        """
        return self._dirty

    def _load(self) -> None:
        """从磁盘读取并校验 PO 翻译记忆。

        Raises:
            TranslationMemoryError: 文件损坏、语言不匹配或条目格式非法。
        """
        try:
            with self.path.open("rb") as handle:
                catalog = read_po(handle, abort_invalid=True)
        except (OSError, UnicodeError, PoFileError, ValueError) as exc:
            raise TranslationMemoryError(
                f"翻译记忆文件无法读取或解析 {self.path}: {exc}"
            ) from exc

        headers = {key: value.strip() for key, value in catalog.mime_headers}
        target_header = headers.get("Language", "")
        source_header = ""
        for line in catalog.header_comment.splitlines():
            if line.strip().startswith(SOURCE_LANGUAGE_PREFIX):
                source_header = line.split(":", 1)[1].strip()
        if _canonical_language(target_header or "") != self.target_lang:
            raise TranslationMemoryError(
                "翻译记忆的目标语言与当前参数不一致："
                f"{target_header!r}，当前 {self.target_lang}"
            )
        if _canonical_language(source_header or "") != self.source_lang:
            raise TranslationMemoryError(
                "翻译记忆的源语言与当前参数不一致："
                f"{source_header!r}，当前 {self.source_lang}"
            )
        self._headers = headers
        entries: dict[str, _MemoryEntry] = {}
        for message in catalog:
            if message.id == "":
                continue
            if not isinstance(message.id, str) or message.context is not None:
                raise TranslationMemoryError("翻译记忆不支持复数或带 msgctxt 的条目")
            if not isinstance(message.string, str):
                raise TranslationMemoryError("翻译记忆条目缺少字符串译文")
            provider, signature, extra = _split_metadata(message)
            if signature == self.glossary.signature_for(""):
                signature = ""
            flags = set(message.flags)
            entries[message.id] = _MemoryEntry(
                source=message.id,
                translation=message.string,
                provider=provider,
                glossary_signature=signature,
                reviewed="reviewed" in flags,
                fuzzy="fuzzy" in flags or message.fuzzy,
                auto_comments=extra,
                user_comments=tuple(message.user_comments),
            )
        if not self.path.exists() or self.path.stat().st_size == 0:
            self._dirty = True
        self._entries = entries

    def _key(self, text: str) -> str:
        """返回片段在内存字典中的键。

        Args:
            text: 原始源文本。

        Returns:
            源文本本身；PO 的 ``msgid`` 天然提供唯一键。
        """
        return text

    def get(self, text: str, *, refresh: bool = False) -> str | None:
        """读取片段译文。

        人工审核条目优先返回且不受 ``refresh`` 影响；带 ``fuzzy`` 标记的
        条目视为未命中；机器译文仅在命中术语集合签名未变化时返回。

        Args:
            text: 原始片段文本。
            refresh: 为 True 时忽略普通机器译文命中结果。

        Returns:
            命中的译文；未命中、待审校或术语命中集合已变化时返回 None。
        """
        entry = self._entries.get(self._key(text))
        if entry is None or entry.fuzzy or not entry.translation:
            return None
        if entry.reviewed:
            return entry.translation
        expected_signature = self.glossary.signature_for(text)
        recorded_signature = entry.glossary_signature or self.glossary.signature_for("")
        if recorded_signature != expected_signature:
            return None
        if refresh:
            return None
        return entry.translation

    def set(
        self,
        text: str,
        translation: str,
        *,
        provider: str,
        reviewed: bool = False,
    ) -> None:
        """写入或更新一条翻译记忆。

        已标记 ``reviewed`` 的条目只能通过显式 ``reviewed=True`` 更新，
        避免机器翻译在刷新时覆盖人工定稿。

        Args:
            text: 原始片段文本。
            translation: 恢复占位符后的最终译文。
            provider: 译文来源标识（例如 ``qwen-mt:qwen-mt-flash``）。
            reviewed: 是否把该条目标记为已人工审校。
        """
        existing = self._entries.get(self._key(text))
        if existing is not None and existing.reviewed and not reviewed:
            return
        entry = _MemoryEntry(
            source=text,
            translation=translation,
            provider=provider.strip() or "unknown",
            glossary_signature=self.glossary.signature_for(text),
            reviewed=reviewed or (existing.reviewed if existing else False),
            fuzzy=False,
            auto_comments=existing.auto_comments if existing else (),
            user_comments=existing.user_comments if existing else (),
        )
        if existing == entry:
            return
        self._entries[self._key(text)] = entry
        self._dirty = True

    def _build_catalog(self) -> Catalog:
        """根据当前条目构造 Babel 的 PO Catalog。

        Returns:
            可直接写出标准 PO 文本的目录对象。
        """
        now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M%z")
        catalog = Catalog(
            locale=self.target_lang,
            charset="utf-8",
            fuzzy=False,
            header_comment=(
                HEADER_COMMENT + f"{SOURCE_LANGUAGE_PREFIX} {self.source_lang}\n"
            ),
        )
        headers = self._headers
        catalog.mime_headers = [
            (
                "Project-Id-Version",
                headers.get("Project-Id-Version", "NAS PhotoSync documentation 1"),
            ),
            (
                "Report-Msgid-Bugs-To",
                headers.get(
                    "Report-Msgid-Bugs-To",
                    "https://github.com/muziing/nas-photosync/issues",
                ),
            ),
            ("POT-Creation-Date", headers.get("POT-Creation-Date", now)),
            ("PO-Revision-Date", headers.get("PO-Revision-Date", now)),
            (
                "Last-Translator",
                headers.get("Last-Translator", "NAS PhotoSync maintainers"),
            ),
            ("Language", self.target_lang),
            ("Language-Team", headers.get("Language-Team", "English")),
            ("Plural-Forms", "nplurals=2; plural=(n != 1);"),
            ("MIME-Version", "1.0"),
            ("Content-Type", "text/plain; charset=UTF-8"),
            ("Content-Transfer-Encoding", "8bit"),
        ]
        for source in sorted(self._entries):
            entry = self._entries[source]
            message = catalog.add(entry.source, entry.translation)
            auto_comments: list[str] = []
            if entry.provider != DEFAULT_PROVIDER:
                auto_comments.append(f"{PROVIDER_PREFIX} {entry.provider}")
            if entry.glossary_signature:
                auto_comments.append(f"{GLOSSARY_PREFIX} {entry.glossary_signature}")
            auto_comments.extend(entry.auto_comments)
            message.auto_comments = auto_comments
            if entry.user_comments:
                message.user_comments = list(entry.user_comments)
            if entry.reviewed:
                message.flags.add("reviewed")
            if entry.fuzzy:
                message.flags.add("fuzzy")
        return catalog

    def save(self) -> None:
        """原子写入标准 PO 文件。

        Raises:
            OSError: 目录创建或文件写入失败。
        """
        catalog = self._build_catalog()
        buffer = BytesIO()
        write_po(
            buffer,
            catalog,
            width=1000,
            no_location=True,
            omit_header=False,
            sort_output=True,
            include_lineno=False,
        )
        # Babel 会在文件末尾多写空行，统一收敛为单个换行，避免 EOF 检查报错
        data = buffer.getvalue().rstrip(b"\n") + b"\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(
            mode="wb",
            delete=False,
            dir=str(self.path.parent),
            prefix=self.path.name + ".",
            suffix=".tmp",
        )
        temp_path = Path(handle.name)
        try:
            with handle:
                handle.write(data)
            os.replace(temp_path, self.path)
            self._headers = dict(catalog.mime_headers)
            self._dirty = False
        except OSError:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
