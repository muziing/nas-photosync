"""文档增量翻译测试

覆盖 Markdown 结构保留、占位符保护与恢复、术语表校验、标准 PO 翻译记忆
读写、Qwen-MT 客户端的请求/分批/重试/失败路径，以及命令行端到端的干跑、
缓存命中、增量更新、检查模式和字符上限。所有网络请求都发往测试内的本地
假翻译服务，不访问真实翻译 API。
"""

from __future__ import annotations

import json
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

I18N_DIR = Path(__file__).resolve().parents[2] / "devtools" / "i18n"
if str(I18N_DIR) not in sys.path:
    sys.path.insert(0, str(I18N_DIR))

import qwenmt_client  # noqa: E402
import translate_docs  # noqa: E402
from glossary import Glossary, GlossaryError, load_glossary  # noqa: E402
from markdown_i18n import (  # noqa: E402
    extract_template,
    normalize_rendered_markdown,
    rewrite_relative_links,
)
from qwenmt_client import QwenMTClient, QwenMTError  # noqa: E402
from tokens import (  # noqa: E402
    TokenRestoreError,
    build_tokenizer,
    normalize_english_punctuation,
    restore,
    tokenize,
)
from translation_memory import (  # noqa: E402
    TranslationMemory,
    TranslationMemoryError,
)


@pytest.fixture(autouse=True)
def _bypass_proxies(monkeypatch: pytest.MonkeyPatch) -> None:
    """本地假服务不经过系统代理，避免 CI 代理拦截 127.0.0.1。"""
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")


def _write_glossary(path: Path, terms: list[tuple[str, str]] | None = None) -> Path:
    """写入测试用 YAML 术语表。

    Args:
        path: 目标文件路径。
        terms: 术语对列表；为空时使用固定的 metadata 术语。

    Returns:
        写入的文件路径。
    """
    pairs = terms or [("文档类型", "Document type"), ("状态", "Status")]
    lines = ["version: 1", "terms:"]
    for source, target in pairs:
        lines.append(f"  - source: {source}")
        lines.append(f"    target: {target}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


Responder = Callable[
    [str, dict[str, str], dict[str, Any]],
    tuple[int, dict[str, str], dict[str, Any] | bytes],
]


def _default_qwen(
    path: str,
    headers: dict[str, str],
    payload: dict[str, Any],
) -> tuple[int, dict[str, str], dict[str, Any]]:
    """返回逐行应用术语表并加上 ``[EN]`` 前缀的假 Qwen-MT 响应。

    Args:
        path: 请求路径（未使用）。
        headers: 请求头（未使用）。
        payload: 解析后的 JSON 请求体。

    Returns:
        ``(状态码, 响应头, 响应体)``。
    """
    _ = (path, headers)
    options = payload["translation_options"]
    terms = {item["source"]: item["target"] for item in options.get("terms", [])}
    content = payload["messages"][0]["content"]
    translated: list[str] = []
    for line in content.split("\n"):
        for source, target in terms.items():
            line = line.replace(source, target)
        translated.append(f"[EN] {line}")
    joined = "\n".join(translated)
    return (
        200,
        {},
        {
            "id": "chatcmpl-test",
            "model": payload["model"],
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": joined},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": len(content),
                "completion_tokens": len(joined),
                "total_tokens": len(content) + len(joined),
            },
        },
    )


@contextmanager
def fake_http_server(
    responder: Responder,
) -> Iterator[tuple[str, Any]]:
    """启动本地假翻译 HTTP 服务。

    Args:
        responder: 根据路径、请求头和 JSON 请求体返回响应三元组的回调。

    Yields:
        ``(基地址, server)``，``server.requests`` 记录每次请求。
    """

    class Handler(BaseHTTPRequestHandler):
        """记录请求并按 responder 返回响应的测试处理器。"""

        def do_POST(self) -> None:  # noqa: N802 - 标准库回调命名
            """记录请求并按 responder 返回响应。"""
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            payload = json.loads(raw.decode("utf-8"))
            headers = {key.lower(): value for key, value in self.headers.items()}
            self.server.requests.append(
                {"path": self.path, "headers": headers, "payload": payload}
            )
            status, extra_headers, body = self.server.responder(
                self.path, headers, payload
            )
            if isinstance(body, bytes):
                encoded = body
            else:
                encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            for key, value in extra_headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            """关闭测试服务器访问日志。"""
            _ = (format, args)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.requests = []  # type: ignore[attr-defined]
    server.responder = responder  # type: ignore[attr-defined]
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@contextmanager
def fake_qwen_server(
    responder: Responder = _default_qwen,
) -> Iterator[tuple[str, Any]]:
    """启动本地假 Qwen-MT（OpenAI 兼容）HTTP 服务。

    Args:
        responder: 根据路径、请求头和 JSON 请求体返回响应三元组的回调。

    Yields:
        ``(基地址, server)``。
    """
    with fake_http_server(responder) as pair:
        yield pair


# ----------------------------------------------------------------------
# Markdown 分段
# ----------------------------------------------------------------------


def test_extract_template_preserves_structure_and_dedupes() -> None:
    """提取片段时保留代码块、前缀与表格结构，并对重复片段去重。"""
    source = (
        "# 标题\n"
        "\n"
        "> 文档类型：开发文档\n"
        "> 最后更新：2026-12-23\n"
        "\n"
        "段落里有 `代码` 和 [链接](../user/README.md) 与 **粗体**。\n"
        "\n"
        "- 列表项一\n"
        "- 列表项一\n"
        "\n"
        "| 列一 | 列二 |\n"
        "| --- | --- |\n"
        "| `值` | 中文 |\n"
        "\n"
        "```bash\n"
        "echo 中文不翻译\n"
        "```\n"
        "\n"
        "---\n"
        "plain English line\n"
    )
    template = extract_template(source)
    texts = [segment.text for segment in template.segments]
    assert texts.count("列表项一") == 1
    assert "echo 中文不翻译" not in texts
    assert "plain English line" not in texts
    assert "文档类型：开发文档" in texts
    assert template.render(texts) == source
    # 结构保持：标题、列表、表格与代码块前缀不进入翻译片段
    assert all(not text.startswith(("#", "-", "|", ">")) for text in texts)


def test_extract_template_keeps_table_pipe_inside_inline_code() -> None:
    """行内代码里的竖线不拆成表格单元格。"""
    source = "| 命令 | 说明 |\n| --- | --- |\n| 中文 `a | b` | 中文说明 |\n"
    template = extract_template(source)
    texts = [segment.text for segment in template.segments]
    assert "中文 `a | b`" in texts
    assert "中文说明" in texts
    assert template.render(texts) == source


def test_extract_template_quotes_lists_and_unclosed_fence() -> None:
    """嵌套引用、任务列表与未闭合 text 围栏都按预期提取或翻译。"""
    source = "> > 引用中文\n\n- [x] 已完成事项\n\n~~~text\n未闭合中文\n"
    template = extract_template(source)
    texts = [segment.text for segment in template.segments]
    assert texts == ["引用中文", "已完成事项", "未闭合中文"]
    assert template.render(texts) == source
    with pytest.raises(ValueError):
        template.render(["只给一个"])


def test_extract_template_translates_code_comments_and_placeholders() -> None:
    """代码块提取注释与占位符中文，保留代码本体、缩进和字面输出。"""
    source = (
        "```bash\n"
        "# 查看状态\n"
        "nasphotosync status  # 等价于只读检查\n"
        "nasphotosync sync [DEVICE] [选项]\n"
        "echo 中文不翻译\n"
        'echo "# not a comment"\n'
        "```\n"
        "\n"
        "```yaml\n"
        "key: value  # 设置值\n"
        'quoted: "# not a comment"\n'
        "```\n"
        "\n"
        "```text\n"
        "    插卡 → 挂载\n"
        "```\n"
    )
    template = extract_template(source)
    segments = {segment.text: segment.kind for segment in template.segments}
    assert segments == {
        "查看状态": "code-comment",
        "等价于只读检查": "code-comment",
        "选项": "code-placeholder",
        "设置值": "code-comment",
        "插卡 → 挂载": "code-text",
    }
    assert "中文不翻译" not in segments
    assert template.render([segment.text for segment in template.segments]) == source
    translated_map = {
        "查看状态": "Check status",
        "等价于只读检查": "same as read-only check",
        "选项": "options",
        "设置值": "set value",
        "插卡 → 挂载": "insert card → mount",
    }
    translated = template.render(
        [translated_map[segment.text] for segment in template.segments]
    )
    assert "# Check status\n" in translated
    assert "nasphotosync status  # same as read-only check\n" in translated
    assert "nasphotosync sync [DEVICE] [options]\n" in translated
    assert "echo 中文不翻译\n" in translated
    assert 'echo "# not a comment"\n' in translated
    assert "key: value  # set value\n" in translated
    assert 'quoted: "# not a comment"\n' in translated
    assert "    插卡 → 挂载\n" not in translated
    assert "    insert card → mount\n" in translated


def test_extract_template_merges_soft_wrapped_paragraphs_and_list_items() -> None:
    """段落与列表软换行合并为一个片段，避免句子和行内代码被拆断。"""
    source = (
        "第一行中文和\n"
        "继续第二行 `代码`。\n"
        "\n"
        "- 列表项开头\n"
        "  续行内容。\n"
        "\n"
        "```text\n"
        "  固定图示\n"
        "```\n"
    )
    template = extract_template(source)
    texts = [segment.text for segment in template.segments]
    assert texts == [
        "第一行中文和 继续第二行 `代码`。",
        "列表项开头 续行内容。",
        "固定图示",
    ]
    rendered = template.render(
        ["第一行和 continued `code`.", "List item continued.", "Fixed diagram"]
    )
    assert "第一行和 continued `code`." in rendered
    assert "- List item continued.\n" in rendered
    assert "```text\n  Fixed diagram\n```\n" in rendered


def test_text_fence_splits_columns_and_realigns_translated_output() -> None:
    """text 围栏按列拆片段并在译文宽度变化后重新对齐。"""
    source = (
        "```text\n"
        "项目根 README.md            知道工具做什么\n"
        "  → development.md          能跑起来\n"
        "```\n"
    )
    template = extract_template(source)
    texts = [segment.text for segment in template.segments]
    assert texts == ["项目根 README.md", "知道工具做什么", "能跑起来"]
    assert template.render(texts) == source
    translated = {
        "项目根 README.md": "Project root README.md",
        "知道工具做什么": "Understand what the tool does",
        "能跑起来": "Run it",
    }
    rendered = template.render([translated[text] for text in texts])
    normalized = normalize_rendered_markdown(
        rendered, text_fence_blocks=template.text_fence_blocks
    )
    lines = normalized.splitlines()
    assert lines[1] == "Project root README.md      Understand what the tool does"
    assert lines[2] == "  → development.md          Run it"

    # 当左列译文超过原列宽时，整块以最长左列宽度加两空格为新的列起点
    narrow_source = "```text\n短  说明\n更长  说明二\n```\n"
    narrow_template = extract_template(narrow_source)
    rendered_narrow = narrow_template.render(["Short", "Note", "Much longer", "Note 2"])
    normalized_narrow = normalize_rendered_markdown(
        rendered_narrow, text_fence_blocks=narrow_template.text_fence_blocks
    )
    assert normalized_narrow.splitlines()[1:3] == [
        "Short        Note",
        "Much longer  Note 2",
    ]


def test_text_fence_skips_alignment_for_mixed_diagram_columns() -> None:
    """同一围栏块内多列行单元格数不一致时不对齐，避免破坏示意图。"""
    source = "```text\n宿主机  容器\n├── a  ──►  b\n```\n"
    template = extract_template(source)
    texts = [segment.text for segment in template.segments]
    assert texts == ["宿主机", "容器"]
    rendered = template.render(["Host", "Container"])
    assert normalize_rendered_markdown(
        rendered, text_fence_blocks=template.text_fence_blocks
    ) == ("```text\nHost  Container\n├── a  ──►  b\n```\n")


def test_normalize_rendered_markdown_strips_trailing_whitespace() -> None:
    """渲染规范化移除各行尾随空格与制表符，并保留换行结构。"""
    text = "heading  \n\tbody\t \n```text\nx   y  \n```\n"
    assert normalize_rendered_markdown(text) == (
        "heading\n\tbody\n```text\nx   y\n```\n"
    )


def test_normalize_rendered_markdown_cleans_raw_punctuation_outside_code() -> None:
    """未送翻译的纯链接/路径单元格也会清理中文标点，行内代码保持原样。"""
    text = (
        "见 [`a.md`](a.md)、[`b.md`](b.md) §3～§6，`上传超时（N 秒）`。\n"
        "```text\n说明（保留）\n```\n"
    )
    assert normalize_rendered_markdown(text) == (
        "见 [`a.md`](a.md), [`b.md`](b.md) §3–§6, `上传超时（N 秒）`.\n"
        "```text\n说明（保留）\n```\n"
    )


# ----------------------------------------------------------------------
# 术语表与占位符
# ----------------------------------------------------------------------


def test_glossary_loads_sorts_and_validates(tmp_path: Path) -> None:
    """术语表按源术语长度降序排列，坏格式给出明确错误。"""
    path = _write_glossary(
        tmp_path / "glossary.yaml", [("缓存", "cache"), ("缓存清单", "manifest")]
    )
    glossary = load_glossary(path)
    assert [source for source, _ in glossary.terms] == ["缓存清单", "缓存"]
    assert glossary.mapping() == {"缓存": "cache", "缓存清单": "manifest"}

    bad_cases = [
        "[]\n",
        "version: 2\nterms: []\n",
        "version: 1\nterms: {}\n",
        "version: 1\nterms:\n  - source: 甲\n",
        "version: 1\nterms:\n  - source: 甲\n    target: A\n"
        "  - source: 甲\n    target: B\n",
        "version: 1\nterms:\n  - {}\n",
        "version: 1\nterms: [\n",
    ]
    for index, content in enumerate(bad_cases):
        bad = tmp_path / f"bad-{index}.yaml"
        bad.write_text(content, encoding="utf-8")
        with pytest.raises(GlossaryError):
            load_glossary(bad)
    with pytest.raises(GlossaryError):
        load_glossary(tmp_path / "missing.yaml")


def test_project_glossary_is_valid() -> None:
    """仓库内默认术语表可以正常加载。"""
    root = Path(__file__).resolve().parents[2]
    glossary = load_glossary(root / "docs" / "i18n" / "glossary.zh-en.yaml")
    assert dict(glossary.terms)["文档类型"] == "Document type"


def test_tokenize_and_restore_preserve_markup() -> None:
    """保护 Markdown 结构、模板占位符与 XML 敏感字符，并能校验后恢复。"""
    pattern = build_tokenizer()
    source = (
        "使用 `nasphotosync sync` 做快速跳过，见 [文档](https://example.com) "
        "与 <https://example.org>，占位 %(name)s 和 {{value}}，A & B > C。"
    )
    tokenized = tokenize(source, pattern)
    assert "快速跳过" in tokenized.text
    assert "`nasphotosync sync`" not in tokenized.text
    assert "https://example.com" not in tokenized.text
    assert "<x id=" in tokenized.text
    assert "&" not in tokenized.text
    assert "B > C" not in tokenized.text
    restored = restore(tokenized.text.replace('id="0"', "id='0' "), tokenized)
    assert restored == source


def test_tokenize_translates_chinese_inside_angle_placeholders() -> None:
    """尖括号占位符中的中文描述可翻译，英文尖括号标签仍整体保护。"""
    pattern = build_tokenizer()
    tokenized = tokenize("见 <挂载点>/DCIM 与 <CARD>。", pattern)
    assert "挂载点" in tokenized.text
    assert "<CARD>" not in tokenized.text
    translated = tokenized.text.replace("挂载点", "mount point")
    assert restore(translated, tokenized) == "见 <mount point>/DCIM 与 <CARD>。"


def test_restore_detects_missing_duplicate_and_unknown_tokens() -> None:
    """占位标签缺失、重复、未知或残留时拒绝写出损坏译文。"""
    pattern = build_tokenizer()
    tokenized = tokenize("中文 `代码`", pattern)
    with pytest.raises(TokenRestoreError, match="不完整"):
        restore("译文没有标签", tokenized)
    with pytest.raises(TokenRestoreError):
        restore('<x id="0"/> <x id="0"/>', tokenized)
    with pytest.raises(TokenRestoreError, match="未知"):
        restore('<x id="0"/> <x id="9"/>', tokenized)
    with pytest.raises(TokenRestoreError, match="残留"):
        restore('<x id="0"/> <x id="1">', tokenized)


def test_tokenize_translates_link_labels_and_code_placeholders() -> None:
    """链接标签与占位符式行内代码中文可翻译，字面输出示例整体保护。"""
    source = (
        "见 [用户文档入口](README.md) 与 `C:\\Users\\<用户名>\\.config`、"
        "`上传超时（N 秒）`、`NAS PhotoSync：开始同步`、"
        "`export NTFY_TOPIC='替换为随机长主题'` 和 "
        "`原名__<内容哈希前 8 位>.扩展名`。"
    )
    pattern = build_tokenizer()
    tokenized = tokenize(source, pattern)
    assert "用户文档入口" in tokenized.text
    assert "README.md" not in tokenized.text
    assert "用户名" in tokenized.text
    assert "上传超时（N 秒）" not in tokenized.text
    assert "开始同步" in tokenized.text
    assert "：" not in tokenized.text
    assert "替换为随机长主题" in tokenized.text
    translated = (
        tokenized.text.replace("用户文档入口", "User guide")
        .replace("用户名", "user")
        .replace("开始同步", "sync started")
        .replace("替换为随机长主题", "replace-with-a-long-random-topic")
        .replace("原名", "original-name")
        .replace("内容哈希前 8 位", "first 8 chars of content hash")
        .replace("扩展名", "ext")
    )
    restored = restore(translated, tokenized)
    expected = (
        "见 [User guide](README.md) 与 `C:\\Users\\<user>\\.config`、"
        "`上传超时（N 秒）`、`NAS PhotoSync: sync started`、"
        "`export NTFY_TOPIC='replace-with-a-long-random-topic'` 和 "
        "`original-name__<first 8 chars of content hash>.ext`。"
    )
    assert restored == expected


def test_normalize_english_punctuation_before_restore_keeps_code() -> None:
    """英文译文规范化中文标点，同时不改动占位保护的行内代码与字面示例。"""
    pattern = build_tokenizer()
    source = "状态 `上传超时（N 秒）`、见 [文档](README.md)；范围 A～B。"
    tokenized = tokenize(source, pattern)
    translated = (
        tokenized.text.replace("状态", "Status")
        .replace("见", "see")
        .replace("文档", "docs")
        .replace("范围", "range")
    )
    normalized = normalize_english_punctuation(translated)
    assert "、" not in normalized
    assert "；" not in normalized
    assert "～" not in normalized
    restored = restore(normalized, tokenized)
    assert restored == "Status `上传超时（N 秒）`, see [docs](README.md); range A–B."
    assert (
        normalize_english_punctuation("Use（note）and“quote”。")
        == 'Use (note) and "quote".'
    )
    assert normalize_english_punctuation("（note）“quote”") == '(note) "quote"'
    assert normalize_english_punctuation("text；\t") == "text;"
    assert (
        normalize_english_punctuation("（note）“quote”", strip_whitespace=False)
        == '(note) "quote" '
    )


def test_rewrite_relative_links_only_targets_existing_english_mirrors(
    tmp_path: Path,
) -> None:
    """只把存在英文镜像的相对 .md 链接改为 .en.md，并跳过代码与外部链接。"""
    docs = tmp_path / "docs"
    dev = docs / "dev"
    dev.mkdir(parents=True)
    source = docs / "index.md"
    source.write_text("# 标题\n", encoding="utf-8")
    (docs / "guide.md").write_text("指南\n", encoding="utf-8")
    (docs / "guide.en.md").write_text("Guide\n", encoding="utf-8")
    (docs / "README.md").write_text("入口\n", encoding="utf-8")
    (docs / "README.en.md").write_text("Entry\n", encoding="utf-8")
    (docs / "missing.md").write_text("无镜像\n", encoding="utf-8")
    (docs / "future.md").write_text("待生成镜像\n", encoding="utf-8")
    (dev / "README.md").write_text("开发\n", encoding="utf-8")
    text = (
        "# 标题\n"
        "\n"
        '见 [指南](guide.md#section) 和 [`README`](README.md "标题")、'
        "[开发](dev/README.md)、[缺失](missing.md)、[待生成](future.md)、"
        "[外部](https://example.com/guide.md)、[已英文](guide.en.md)、"
        "[锚点](#section)、[根](/docs/guide.md)、"
        "[尖括号](<guide.md#conf>) 与 `[代码](guide.md)`。\n"
        "\n"
        "[ref]: guide.md#conf\n"
        "\n"
        "```md\n"
        "[围栏](guide.md)\n"
        "```\n"
    )
    result = rewrite_relative_links(text, source)
    assert "[指南](guide.en.md#section)" in result
    assert '[`README`](README.en.md "标题")' in result
    assert "[开发](dev/README.md)" in result
    assert "[缺失](missing.md)" in result
    assert "[待生成](future.md)" in result
    assert "[外部](https://example.com/guide.md)" in result
    assert "[已英文](guide.en.md)" in result
    assert "[锚点](#section)" in result
    assert "[根](/docs/guide.md)" in result
    assert "[尖括号](<guide.en.md#conf>)" in result
    assert "`[代码](guide.md)`" in result
    assert "[ref]: guide.en.md#conf" in result
    assert "```md\n[围栏](guide.md)\n```" in result
    planned = rewrite_relative_links(
        text, source, planned_mirrors=[docs / "future.en.md"]
    )
    assert "[待生成](future.en.md)" in planned
    assert "[缺失](missing.md)" in planned


# ----------------------------------------------------------------------
# 翻译记忆
# ----------------------------------------------------------------------


def _memory_glossary(
    tmp_path: Path,
    terms: list[tuple[str, str]] | None = None,
) -> tuple[Path, Glossary]:
    """写入测试术语表并加载，返回路径与 Glossary 对象。"""
    path = tmp_path / "glossary.yaml"
    return path, load_glossary(_write_glossary(path, terms))


def test_translation_memory_po_roundtrip_and_selective_invalidation(
    tmp_path: Path,
) -> None:
    """PO 可原子保存读取；只让命中术语集合变化的条目失效，并保护审核条目。"""
    _, glossary = _memory_glossary(tmp_path, [("文档类型", "Document type")])
    path = tmp_path / "tm" / "zh-en.po"
    memory = TranslationMemory(
        path, source_lang="ZH", target_lang="EN-US", glossary=glossary
    )
    assert memory.get("普通段落") is None
    memory.set("普通段落", "Plain paragraph", provider="qwen-mt:qwen-mt-plus")
    memory.set(
        "文档类型说明", "Document type description", provider="qwen-mt:qwen-mt-flash"
    )
    memory.save()
    content = path.read_text(encoding="utf-8")
    assert content.startswith("# NAS PhotoSync documentation translation memory.")
    assert "# Source-Language: zh" in content
    assert '"Language: en\\n"' in content
    assert 'msgid "普通段落"' in content
    assert 'msgstr "Plain paragraph"' in content
    assert "#. provider: qwen-mt:qwen-mt-plus" in content

    reloaded = TranslationMemory(
        path, source_lang="ZH", target_lang="EN-US", glossary=glossary
    )
    assert reloaded.get("普通段落") == "Plain paragraph"
    assert reloaded.get("文档类型说明") == "Document type description"

    # 修改命中术语后，仅命中的条目失效；未命中该术语的条目仍复用
    changed_path, changed_glossary = _memory_glossary(
        tmp_path, [("文档类型", "Document type updated")]
    )
    assert changed_path.name == "glossary.yaml"
    changed = TranslationMemory(
        path, source_lang="ZH", target_lang="EN-US", glossary=changed_glossary
    )
    assert changed.get("普通段落") == "Plain paragraph"
    assert changed.get("文档类型说明") is None

    # 普通机器译文在 refresh 时重译；reviewed 条目保持人工定稿
    assert reloaded.get("普通段落", refresh=True) is None
    reloaded.set("普通段落", "Reviewed paragraph", provider="human", reviewed=True)
    assert reloaded.get("普通段落", refresh=True) == "Reviewed paragraph"
    reloaded.set("普通段落", "Overwrite attempt", provider="qwen-mt:qwen-mt-flash")
    assert reloaded.get("普通段落") == "Reviewed paragraph"
    reloaded.save()
    final_text = path.read_text(encoding="utf-8")
    assert "#, reviewed" in final_text
    final = TranslationMemory(
        path, source_lang="ZH", target_lang="EN-US", glossary=glossary
    )
    assert final.get("普通段落") == "Reviewed paragraph"

    # fuzzy 条目视为未命中，可被后续机器翻译覆盖
    fuzzy_path = tmp_path / "fuzzy.po"
    fuzzy_path.write_text(
        final_text.replace('msgid "文档类型说明"', '#, fuzzy\nmsgid "文档类型说明"'),
        encoding="utf-8",
    )
    fuzzy = TranslationMemory(
        fuzzy_path, source_lang="ZH", target_lang="EN-US", glossary=glossary
    )
    assert fuzzy.get("文档类型说明") is None
    fuzzy.set("文档类型说明", "Updated", provider="qwen-mt:qwen-mt-flash")
    assert fuzzy.get("文档类型说明") == "Updated"


def test_translation_memory_rejects_corrupt_files(tmp_path: Path) -> None:
    """损坏、语言不一致或 ABI 头信息非法的 PO 文件明确报错。"""
    _, glossary = _memory_glossary(tmp_path)
    path = tmp_path / "cache.po"
    path.write_text("not a po file", encoding="utf-8")
    with pytest.raises(TranslationMemoryError, match="无法读取或解析"):
        TranslationMemory(path, source_lang="zh", target_lang="en", glossary=glossary)
    base = (
        "# Source-Language: zh\n"
        'msgid ""\n'
        'msgstr ""\n'
        '"Language: en\\n"\n'
        '"Content-Type: text/plain; charset=UTF-8\\n"\n\n'
        'msgid "中文"\n'
        'msgstr "Chinese"\n'
    )
    bad_cases = [
        base.replace("Language: en", "Language: zh"),
        base.replace("Source-Language: zh", "Source-Language: fr"),
        base.replace("# Source-Language: zh\n", ""),
        'msgid "broken\nmsgstr "x"\n',
    ]
    for content in bad_cases:
        path.write_text(content, encoding="utf-8")
        with pytest.raises(TranslationMemoryError):
            TranslationMemory(
                path, source_lang="zh", target_lang="en", glossary=glossary
            )
    with pytest.raises(TranslationMemoryError):
        TranslationMemory(
            tmp_path / "de.po",
            source_lang="de",
            target_lang="en",
            glossary=glossary,
        )


# ----------------------------------------------------------------------
# 命令行端到端
# ----------------------------------------------------------------------


def _prepare_fake_repo(tmp_path: Path) -> tuple[Path, Path]:
    """创建隔离仓库根目录、样例文档与术语表。"""
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    _write_glossary(root / "docs" / "i18n" / "glossary.zh-en.yaml")
    source = root / "docs" / "sample.md"
    source.write_text(
        "# 标题\n\n> 文档类型：开发文档\n> 状态：当前\n\n"
        "第一段介绍 `nasphotosync sync` 和[链接](https://example.com)。\n\n"
        "```bash\necho 中文不变\n```\n\n"
        "第二段说明状态。\n",
        encoding="utf-8",
    )
    return root, source


def test_cli_dry_run_no_key_and_max_chars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """干跑不联网；缺 Key 或超字符上限在请求前退出。"""
    root, _ = _prepare_fake_repo(tmp_path)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    base_args = ["--root", str(root), "docs/sample.md"]

    assert translate_docs.main([*base_args, "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "[dry-run]" in output
    assert "未读取 API Key" in output
    assert not (root / "docs" / "sample.en.md").exists()
    assert not (root / "docs" / "i18n" / "tm").exists()

    assert translate_docs.main(base_args) == 2
    assert "DASHSCOPE_API_KEY" in capsys.readouterr().err

    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-test")
    assert translate_docs.main([*base_args, "--max-chars", "1"]) == 2
    assert "超过 --max-chars" in capsys.readouterr().err


def test_cli_check_reports_missing_mirror_and_cached_translation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """检查模式覆盖未生成镜像与缓存缺失；错误路径返回 2。"""
    root, _ = _prepare_fake_repo(tmp_path)
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-test")
    with fake_qwen_server() as (endpoint, _):
        args = [
            "--root",
            str(root),
            "--endpoint",
            endpoint,
            "--min-interval",
            "0",
            "docs/sample.md",
        ]
        # 先只生成缓存再删掉镜像，检查模式应报告缺失镜像
        assert translate_docs.main(args) == 0
        output_path = root / "docs" / "sample.en.md"
        output_path.unlink()
        capsys.readouterr()
        assert translate_docs.main([*args, "--check"]) == 1
        assert "缺少英文镜像" in capsys.readouterr().err
        # 手动改动镜像内容也会失败
        assert translate_docs.main(args) == 0
        output_path.write_text("手动修改\n", encoding="utf-8")
        capsys.readouterr()
        assert translate_docs.main([*args, "--check"]) == 1
        assert "不一致" in capsys.readouterr().err

    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    cache_path = root / "docs" / "i18n" / "tm" / "zh-en.po"
    cache_path.unlink()
    assert translate_docs.main(["--root", str(root), "--check", "docs/sample.md"]) == 1
    assert "缺少缓存译文" in capsys.readouterr().err

    # 错误输入
    assert (
        translate_docs.main(["--root", str(root), "--dry-run", "docs/missing.md"]) == 2
    )
    assert "源文件不存在" in capsys.readouterr().err
    (root / "docs" / "sample.en.md").write_text("x", encoding="utf-8")
    assert (
        translate_docs.main(["--root", str(root), "--dry-run", "docs/sample.en.md"])
        == 2
    )
    assert "英文镜像" in capsys.readouterr().err
    outside = tmp_path / "outside.md"
    outside.write_text("外部中文\n", encoding="utf-8")
    assert translate_docs.main(["--root", str(root), "--dry-run", str(outside)]) == 2
    assert "仓库根目录" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        translate_docs.main(
            ["--root", str(root), "--dry-run", "--check", "docs/sample.md"]
        )
    with pytest.raises(SystemExit):
        translate_docs.main(
            ["--root", str(root), "--max-chars", "-1", "docs/sample.md"]
        )


def test_cli_qwenmt_translates_comments_placeholders_and_rewrites_links(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """端到端覆盖代码注释、占位符、字面示例保留、链接改写与缓存检查。"""
    root = tmp_path / "repo"
    docs = root / "docs"
    (docs / "dev").mkdir(parents=True)
    _write_glossary(
        docs / "i18n" / "glossary.zh-en.yaml",
        [
            ("文档类型", "Document type"),
            ("状态", "Status"),
            ("指南", "Guide"),
            ("查看状态", "Check status"),
            ("等价于只读检查", "same as read-only check"),
            ("选项", "options"),
            ("设置值", "set value"),
            ("插卡", "insert card"),
            ("同步", "sync"),
            ("用户名", "user"),
            ("开始同步", "sync started"),
            ("替换为随机长主题", "replace-with-a-long-random-topic"),
        ],
    )
    (docs / "guide.md").write_text("# 指南\n", encoding="utf-8")
    (docs / "dev" / "README.md").write_text("# 开发\n", encoding="utf-8")
    source = docs / "sample.md"
    source.write_text(
        "# 标题\n\n"
        "> 文档类型：开发文档\n"
        "> 状态：当前\n\n"
        "见 [指南](guide.md#section) 与 [开发](dev/README.md)。\n\n"
        "```bash\n"
        "# 查看状态\n"
        "nasphotosync status  # 等价于只读检查\n"
        "nasphotosync sync [DEVICE] [选项]\n"
        "echo 中文不变\n"
        "```\n\n"
        "```yaml\n"
        "key: value  # 设置值\n"
        "```\n\n"
        "```text\n"
        "插卡 → 同步\n"
        "```\n\n"
        "```text\n"
        "第一列    第二列说明\n"
        "  → a.md   补充说明\n"
        "```\n\n"
        "行内 `C:\\Users\\<用户名>\\.config`、`上传超时（N 秒）`、"
        "`NAS PhotoSync：开始同步` 与 "
        "`export NTFY_TOPIC='替换为随机长主题'`。\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-test")
    with fake_qwen_server() as (endpoint, server):
        args = [
            "--root",
            str(root),
            "--endpoint",
            endpoint,
            "--min-interval",
            "0",
            "docs/sample.md",
            "docs/guide.md",
        ]
        assert translate_docs.main(args) == 0
        first_requests = len(server.requests)
        assert first_requests == 1
        output = (docs / "sample.en.md").read_text(encoding="utf-8")
        assert "[Guide](guide.en.md#section)" in output
        assert (docs / "guide.en.md").read_text(encoding="utf-8") == "# [EN] Guide\n"
        assert "[开发](dev/README.md)" in output
        assert "[EN] Document type: 开发文档" in output
        assert "。" not in output
        assert all(not line.endswith((" ", "\t")) for line in output.splitlines())
        assert "[EN] 第一列" in output
        assert "  → a.md" in output
        assert "# [EN] Check status" in output
        assert "same as read-only check" in output
        assert "查看状态" not in output
        assert "等价于只读检查" not in output
        assert "nasphotosync sync [DEVICE] [[EN] options]" in output
        assert "echo 中文不变" in output
        assert "# [EN] set value" in output
        assert "[EN] insert card → sync" in output
        assert "`C:\\Users\\<user>\\.config`" in output
        assert "`上传超时（N 秒）`" in output
        assert "`NAS PhotoSync: sync started`" in output
        assert "`export NTFY_TOPIC='replace-with-a-long-random-topic'`" in output

        capsys.readouterr()
        assert translate_docs.main(args) == 0
        assert len(server.requests) == first_requests
        assert "未变化" in capsys.readouterr().out
        capsys.readouterr()
        assert translate_docs.main([*args, "--check"]) == 0
        assert "翻译检查通过" in capsys.readouterr().out


def test_cli_qwenmt_retries_item_when_placeholder_dropped(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """批量翻译遗漏占位标签时逐条重译一次并继续写出镜像。"""
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    _write_glossary(root / "docs" / "i18n" / "glossary.zh-en.yaml")
    source = root / "docs" / "sample.md"
    source.write_text("# 标题\n\n中文 `code` 继续。\n", encoding="utf-8")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-test")
    calls = {"count": 0}

    def responder(
        path: str, headers: dict[str, str], payload: dict[str, Any]
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        """首次响应丢掉占位标签，重试时返回完整译文。"""
        calls["count"] += 1
        status, extra, body = _default_qwen(path, headers, payload)
        assert isinstance(body, dict)
        if calls["count"] == 1:
            message = body["choices"][0]["message"]
            message["content"] = message["content"].replace('<x id="0"/>', "")
        return status, extra, body

    with fake_qwen_server(responder) as (endpoint, server):
        assert (
            translate_docs.main(
                [
                    "--root",
                    str(root),
                    "--endpoint",
                    endpoint,
                    "--min-interval",
                    "0",
                    "docs/sample.md",
                ]
            )
            == 0
        )
        assert len(server.requests) == 2
    output = (root / "docs" / "sample.en.md").read_text(encoding="utf-8")
    assert "`code`" in output
    assert "翻译完成" in capsys.readouterr().out


def test_cli_qwenmt_splits_fragment_when_retry_drops_placeholders(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """单条重译仍丢失多个占位标签时，拆小片段重译并完整恢复。"""
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    _write_glossary(root / "docs" / "i18n" / "glossary.zh-en.yaml")
    source = root / "docs" / "sample.md"
    source.write_text(
        "# 标题\n\n中文 `a`、`b`、`c`、`d`、`e`，继续。\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-test")

    def responder(
        path: str, headers: dict[str, str], payload: dict[str, Any]
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        """包含四个以上占位标签时丢掉第一个，迫使脚本拆分片段。"""
        status, extra, body = _default_qwen(path, headers, payload)
        content = payload["messages"][0]["content"]
        assert isinstance(body, dict)
        if content.count("<x ") >= 4:
            message = body["choices"][0]["message"]
            translated = message["content"]
            start = translated.find('<x id="')
            assert start >= 0
            end = translated.find("/>", start)
            message["content"] = translated[:start] + translated[end + 2 :]
        return status, extra, body

    with fake_qwen_server(responder) as (endpoint, server):
        assert (
            translate_docs.main(
                [
                    "--root",
                    str(root),
                    "--endpoint",
                    endpoint,
                    "--min-interval",
                    "0",
                    "docs/sample.md",
                ]
            )
            == 0
        )
        assert len(server.requests) > 2
    output = source.with_name("sample.en.md").read_text(encoding="utf-8")
    for token in ("`a`", "`b`", "`c`", "`d`", "`e`"):
        assert token in output
    assert "翻译完成" in capsys.readouterr().out


def test_cli_qwenmt_splits_short_two_placeholder_fragment_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """仅含两个占位标签的短句反复丢失标签时，也能降阈值按标点拆开。"""
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    _write_glossary(root / "docs" / "i18n" / "glossary.zh-en.yaml")
    source = root / "docs" / "sample.md"
    source.write_text("# 标题\n\n中文 `a` 与 `b`。\n", encoding="utf-8")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-test")

    def responder(
        path: str, headers: dict[str, str], payload: dict[str, Any]
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        """只要包含两个占位标签就丢掉第一个。"""
        status, extra, body = _default_qwen(path, headers, payload)
        content = payload["messages"][0]["content"]
        assert isinstance(body, dict)
        if content.count("<x ") >= 2:
            message = body["choices"][0]["message"]
            translated = message["content"]
            start = translated.find('<x id="')
            assert start >= 0
            end = translated.find("/>", start)
            message["content"] = translated[:start] + translated[end + 2 :]
        return status, extra, body

    with fake_qwen_server(responder) as (endpoint, server):
        assert (
            translate_docs.main(
                [
                    "--root",
                    str(root),
                    "--endpoint",
                    endpoint,
                    "--min-interval",
                    "0",
                    "docs/sample.md",
                ]
            )
            == 0
        )
        assert len(server.requests) > 2
    output = source.with_name("sample.en.md").read_text(encoding="utf-8")
    assert "`a`" in output
    assert "`b`" in output
    assert "翻译完成" in capsys.readouterr().out


def test_cli_retry_still_missing_placeholder_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """重试后仍缺失占位标签时失败退出且不写出损坏镜像。"""
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    _write_glossary(root / "docs" / "i18n" / "glossary.zh-en.yaml")
    (root / "docs" / "sample.md").write_text("中文 `code` 继续。\n", encoding="utf-8")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-test")

    def responder(
        path: str, headers: dict[str, str], payload: dict[str, Any]
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        """每次响应都丢掉占位标签。"""
        status, extra, body = _default_qwen(path, headers, payload)
        assert isinstance(body, dict)
        message = body["choices"][0]["message"]
        message["content"] = message["content"].replace('<x id="0"/>', "")
        return status, extra, body

    with fake_qwen_server(responder) as (endpoint, server):
        assert (
            translate_docs.main(
                [
                    "--root",
                    str(root),
                    "--endpoint",
                    endpoint,
                    "--min-interval",
                    "0",
                    "docs/sample.md",
                ]
            )
            == 2
        )
        assert len(server.requests) == 2
    assert "占位标签不完整或重复" in capsys.readouterr().err
    assert not (root / "docs" / "sample.en.md").exists()


# ----------------------------------------------------------------------
# Qwen-MT 客户端与默认 provider
# ----------------------------------------------------------------------


def test_tokenize_only_protects_markup_and_leaves_terms_to_engine() -> None:
    """分词只保护 Markdown 结构与模板占位符，术语交由 Qwen-MT 原生干预。"""
    pattern = build_tokenizer()
    source = (
        "文档类型 状态 使用 `nasphotosync sync` 见 [文档](https://example.com) "
        "与 %(name)s，A & B > C。"
    )
    tokenized = tokenize(source, pattern)
    assert "文档类型" in tokenized.text
    assert "状态" in tokenized.text
    assert "`nasphotosync sync`" not in tokenized.text
    assert "https://example.com" not in tokenized.text
    assert "&" not in tokenized.text
    assert restore(tokenized.text, tokenized) == source


def test_qwenmt_client_request_shape_batching_and_terms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """请求体符合兼容接口，按批打包并只发送命中的术语，累计 Token 消耗。"""
    assert qwenmt_client.resolve_endpoint() == qwenmt_client.DASHSCOPE_DEFAULT_ENDPOINT
    assert (
        qwenmt_client.resolve_endpoint(" https://example.test/v1/ ")
        == "https://example.test/v1"
    )
    with fake_qwen_server() as (endpoint, server):
        monkeypatch.setattr(qwenmt_client, "MAX_BATCH_ITEMS", 2)
        client = QwenMTClient(
            "sk-test",
            endpoint=endpoint + "/",
            model="qwen-mt-plus",
            source_lang="Chinese",
            target_lang="English",
            domain_hint="Technical docs",
            terms=(("文档类型", "Document type"), ("缓存", "cache")),
            min_interval=0,
        )
        result = client.translate(
            ["文档类型一", "段落缓存二", "第三段", "文档类型四", "第五段"]
        )
    assert result.texts == (
        "[EN] Document type一",
        "[EN] 段落cache二",
        "[EN] 第三段",
        "[EN] Document type四",
        "[EN] 第五段",
    )
    assert len(server.requests) == 3
    expected_contents = ["文档类型一\n段落缓存二", "第三段\n文档类型四", "第五段"]
    for request, expected_content in zip(
        server.requests, expected_contents, strict=True
    ):
        assert request["path"] == "/chat/completions"
        assert request["headers"]["authorization"] == "Bearer sk-test"
        payload = request["payload"]
        assert payload["model"] == "qwen-mt-plus"
        assert payload["stream"] is False
        assert payload["messages"] == [{"role": "user", "content": expected_content}]
        options = payload["translation_options"]
        assert options["source_lang"] == "Chinese"
        assert options["target_lang"] == "English"
        assert options["domains"] == "Technical docs"
    first_options = server.requests[0]["payload"]["translation_options"]
    assert first_options["terms"] == [
        {"source": "文档类型", "target": "Document type"},
        {"source": "缓存", "target": "cache"},
    ]
    second_options = server.requests[1]["payload"]["translation_options"]
    assert second_options["terms"] == [
        {"source": "文档类型", "target": "Document type"}
    ]
    assert "terms" not in server.requests[2]["payload"]["translation_options"]

    expected_prompt = sum(len(item) for item in expected_contents)
    # 跨行换行符只在返回内容中存在（批次分别为 2、2、1 行，共 2 个换行）
    expected_completion = sum(len(text) for text in result.texts) + 2
    assert result.prompt_tokens == expected_prompt
    assert result.completion_tokens == expected_completion
    assert result.total_tokens == expected_prompt + expected_completion


def test_qwenmt_client_omits_empty_terms_and_domains() -> None:
    """未命中术语或领域提示为空时不在请求中包含对应选项。"""
    with fake_qwen_server() as (endpoint, server):
        client = QwenMTClient(
            "sk-test",
            endpoint=endpoint,
            domain_hint="",
            terms=(("不存在的术语", "missing"),),
            min_interval=0,
        )
        result = client.translate(["纯中文"])
    assert result.texts == ("[EN] 纯中文",)
    options = server.requests[0]["payload"]["translation_options"]
    assert options == {"source_lang": "Chinese", "target_lang": "English"}


def test_qwenmt_client_falls_back_when_line_count_mismatches() -> None:
    """多行返回行数不一致时逐条回退重译，保证顺序与数量。"""
    seen: list[str] = []

    def responder(
        path: str, headers: dict[str, str], payload: dict[str, Any]
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        """对多行内容合并返回一行，对单条内容按默认规则翻译。"""
        content = payload["messages"][0]["content"]
        seen.append(content)
        if "\n" in content:
            return (
                200,
                {},
                {
                    "choices": [{"message": {"content": "合并译文"}}],
                    "usage": {"prompt_tokens": 7, "completion_tokens": 3},
                },
            )
        return _default_qwen(path, headers, payload)

    with fake_qwen_server(responder) as (endpoint, server):
        client = QwenMTClient("sk-test", endpoint=endpoint, min_interval=0)
        result = client.translate(["第一段", "第二段"])
    assert result.texts == ("[EN] 第一段", "[EN] 第二段")
    assert len(server.requests) == 3
    assert seen == ["第一段\n第二段", "第一段", "第二段"]
    assert result.prompt_tokens == 7 + len("第一段") + len("第二段")
    assert result.completion_tokens == (3 + len("[EN] 第一段") + len("[EN] 第二段"))
    assert result.total_tokens == 10 + (
        len("第一段") + len("[EN] 第一段") + len("第二段") + len("[EN] 第二段")
    )


def test_qwenmt_client_retries_429_and_5xx() -> None:
    """429 与 5xx 按 Retry-After/指数退避重试，成功后返回结果。"""
    calls = {"count": 0}

    def responder(
        path: str, headers: dict[str, str], payload: dict[str, Any]
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        """前两次分别返回 429 与 500，第三次成功。"""
        _ = headers
        calls["count"] += 1
        if calls["count"] == 1:
            return (
                429,
                {"Retry-After": "0.25", "x-request-id": "trace-1"},
                {"error": {"message": "slow down"}},
            )
        if calls["count"] == 2:
            return 500, {"x-request-id": "trace-2"}, {"message": "boom"}
        return _default_qwen(path, {}, payload)

    sleeps: list[float] = []
    with fake_qwen_server(responder) as (endpoint, server):
        client = QwenMTClient(
            "sk-test",
            endpoint=endpoint,
            max_retries=2,
            retry_backoff=0.5,
            sleep=sleeps.append,
            min_interval=0,
        )
        result = client.translate(["中文"])
    assert result.texts == ("[EN] 中文",)
    assert len(server.requests) == 3
    assert sleeps[0] == pytest.approx(0.25)
    assert sleeps[1] == pytest.approx(1.0)


def test_qwenmt_client_errors_validation_and_pacing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """错误保留状态与追踪号；非法响应、超长、网络错误与最小间隔均按预期处理。"""

    def bad_request(
        path: str, headers: dict[str, str], payload: dict[str, Any]
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        """固定返回 400 参数错误，追踪号来自响应体。"""
        _ = (path, headers, payload)
        return (
            400,
            {"Retry-After": "7"},
            {"error": {"code": "InvalidParameter"}, "request_id": "req-400"},
        )

    with fake_qwen_server(bad_request) as (endpoint, server):
        client = QwenMTClient(
            "sk-test", endpoint=endpoint, max_retries=3, retry_backoff=0, min_interval=0
        )
        with pytest.raises(QwenMTError) as exc_info:
            client.translate(["中文"])
        assert exc_info.value.status == 400
        assert exc_info.value.trace_id == "req-400"
        assert exc_info.value.retry_after == "7"
        assert "InvalidParameter" in str(exc_info.value)
        assert len(server.requests) == 1

    def broken_error(
        path: str, headers: dict[str, str], payload: dict[str, Any]
    ) -> tuple[int, dict[str, str], bytes]:
        """错误响应体不是 JSON 时从响应头读取追踪号。"""
        _ = (path, headers, payload)
        return 400, {"x-request-id": "header-trace"}, b"not-json"

    with fake_qwen_server(broken_error) as (endpoint, _):
        client = QwenMTClient(
            "sk-test", endpoint=endpoint, max_retries=0, min_interval=0
        )
        with pytest.raises(QwenMTError) as exc_info:
            client.translate(["中文"])
        assert exc_info.value.status == 400
        assert exc_info.value.trace_id == "header-trace"
        assert exc_info.value.retry_after is None

    with fake_qwen_server(lambda path, headers, payload: (200, {}, b"not-json")) as (
        endpoint,
        _,
    ):
        with pytest.raises(QwenMTError, match="JSON"):
            QwenMTClient("sk-test", endpoint=endpoint, min_interval=0).translate(
                ["中文"]
            )

    with fake_qwen_server(lambda path, headers, payload: (200, {}, [])) as (
        endpoint,
        _,
    ):
        with pytest.raises(QwenMTError, match="顶层"):
            QwenMTClient("sk-test", endpoint=endpoint, min_interval=0).translate(
                ["中文"]
            )

    with fake_qwen_server(
        lambda path, headers, payload: (200, {}, {"choices": []})
    ) as (endpoint, _):
        with pytest.raises(QwenMTError, match="choices"):
            QwenMTClient("sk-test", endpoint=endpoint, min_interval=0).translate(
                ["中文"]
            )

    with fake_qwen_server(
        lambda path, headers, payload: (
            200,
            {},
            {"choices": [{"message": {"content": None}}]},
        )
    ) as (endpoint, _):
        with pytest.raises(QwenMTError, match="message.content"):
            QwenMTClient("sk-test", endpoint=endpoint, min_interval=0).translate(
                ["中文"]
            )

    with fake_qwen_server(
        lambda path, headers, payload: (
            200,
            {},
            {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {
                    "prompt_tokens": True,
                    "completion_tokens": -1,
                    "total_tokens": "x",
                },
            },
        )
    ) as (endpoint, _):
        result = QwenMTClient("sk-test", endpoint=endpoint, min_interval=0).translate(
            ["中文"]
        )
    assert result.texts == ("ok",)
    assert result.prompt_tokens == 0
    assert result.completion_tokens == 0
    assert result.total_tokens == 0

    retry_calls = {"count": 0}

    def retry_after_text(
        path: str, headers: dict[str, str], payload: dict[str, Any]
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        """首次返回不可解析的 Retry-After，第二次成功。"""
        _ = headers
        retry_calls["count"] += 1
        if retry_calls["count"] == 1:
            return 429, {"Retry-After": "soon"}, {"error": {"message": "slow"}}
        return _default_qwen(path, {}, payload)

    sleeps: list[float] = []
    with fake_qwen_server(retry_after_text) as (endpoint, server):
        result = QwenMTClient(
            "sk-test",
            endpoint=endpoint,
            max_retries=1,
            retry_backoff=0.5,
            sleep=sleeps.append,
            min_interval=0,
        ).translate(["中文"])
    assert result.texts == ("[EN] 中文",)
    assert len(server.requests) == 2
    assert sleeps == [pytest.approx(0.5)]

    network_calls = {"count": 0}

    def forbidden_opener(request: Any, timeout: float) -> Any:  # noqa: ARG001
        """空输入不得访问网络。"""
        network_calls["count"] += 1
        raise AssertionError("不应发起请求")

    empty_client = QwenMTClient(
        "sk-test",
        endpoint="https://example.invalid",
        opener=forbidden_opener,
        min_interval=0,
    )
    empty = empty_client.translate([])
    assert empty.texts == ()
    assert empty.total_tokens == 0
    assert network_calls["count"] == 0

    with pytest.raises(ValueError):
        QwenMTClient("  ")
    with pytest.raises(ValueError):
        QwenMTClient("sk-test", min_interval=-1)

    monkeypatch.setattr(qwenmt_client, "MAX_SINGLE_TEXT_CHARS", 5)
    with pytest.raises(QwenMTError, match="过大"):
        empty_client.translate(["六个字中文超"])

    def bad_transport(request: Any, timeout: float) -> Any:  # noqa: ARG001
        """抛出网络错误，验证重试耗尽后的错误信息。"""
        network_calls["count"] += 1
        raise qwenmt_client.URLError("connection refused")

    network_client = QwenMTClient(
        "sk-test",
        endpoint="https://example.invalid",
        max_retries=1,
        retry_backoff=0,
        sleep=lambda seconds: None,
        opener=bad_transport,
        min_interval=0,
    )
    before_calls = network_calls["count"]
    with pytest.raises(QwenMTError, match="无法连接"):
        network_client.translate(["中文"])
    assert network_calls["count"] == before_calls + 2

    def timeout_transport(request: Any, timeout: float) -> Any:  # noqa: ARG001
        """抛出超时错误，不重试直接失败。"""
        raise TimeoutError("timed out")

    timeout_client = QwenMTClient(
        "sk-test",
        endpoint="https://example.invalid",
        max_retries=0,
        opener=timeout_transport,
        min_interval=0,
    )
    with pytest.raises(QwenMTError, match="timed out"):
        timeout_client.translate(["中文"])

    # 最小请求间隔 5 秒：第一次无等待，第二次距上次 2 秒只等待 3 秒
    times = iter([0.0, 0.0, 2.0, 5.0])
    pacing_sleeps: list[float] = []
    with fake_qwen_server() as (endpoint, server):
        paced = QwenMTClient(
            "sk-test",
            endpoint=endpoint,
            min_interval=5,
            sleep=pacing_sleeps.append,
            clock=lambda: next(times),
        )
        assert paced.translate(["一"]).texts == ("[EN] 一",)
        assert paced.translate(["二"]).texts == ("[EN] 二",)
        assert len(server.requests) == 2
    assert pacing_sleeps == [pytest.approx(3.0)]


def test_cli_qwenmt_default_provider_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """默认走 Qwen-MT：术语干预、缓存命中、增量、检查与刷新切换模型。"""
    root, source = _prepare_fake_repo(tmp_path)
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-test")
    with fake_qwen_server() as (endpoint, server):
        args = [
            "--root",
            str(root),
            "--endpoint",
            endpoint,
            "--min-interval",
            "0",
            "docs/sample.md",
        ]
        assert translate_docs.main(args) == 0
        first_requests = len(server.requests)
        assert first_requests == 1
        request = server.requests[0]
        assert request["path"] == "/chat/completions"
        assert request["headers"]["authorization"] == "Bearer sk-test"
        payload = request["payload"]
        assert payload["model"] == "qwen-mt-flash"
        assert payload["stream"] is False
        assert len(payload["messages"]) == 1
        assert payload["messages"][0]["role"] == "user"
        content = payload["messages"][0]["content"]
        assert "\n" in content
        options = payload["translation_options"]
        assert options["source_lang"] == "Chinese"
        assert options["target_lang"] == "English"
        assert options["domains"] == translate_docs.DEFAULT_DOMAIN_HINT
        assert {item["source"] for item in options["terms"]} == {"文档类型", "状态"}

        output_path = root / "docs" / "sample.en.md"
        rendered = output_path.read_text(encoding="utf-8")
        assert "# [EN] 标题" in rendered
        assert "Document type" in rendered
        assert "Status" in rendered
        assert "`nasphotosync sync`" in rendered
        assert "[链接](https://example.com)" in rendered
        assert "```bash\necho 中文不变\n```" in rendered
        cache_path = root / "docs" / "i18n" / "tm" / "zh-en.po"
        cache_text = cache_path.read_text(encoding="utf-8")
        assert "# Source-Language: zh" in cache_text
        assert '"Language: en\\n"' in cache_text
        assert 'msgid "标题"' in cache_text
        assert "provider: qwen-mt:qwen-mt-plus" not in cache_text

        capsys.readouterr()
        assert translate_docs.main(args) == 0
        assert len(server.requests) == first_requests
        output = capsys.readouterr().out
        assert "未变化" in output
        assert "翻译完成" not in output

        capsys.readouterr()
        assert translate_docs.main([*args, "--check"]) == 0
        assert "翻译检查通过" in capsys.readouterr().out

        # 追加段落只发送新增片段，且保持术语与占位符处理
        source.write_text(
            source.read_text(encoding="utf-8") + "\n第三段新增内容。\n",
            encoding="utf-8",
        )
        before_incremental = len(server.requests)
        assert translate_docs.main(args) == 0
        assert len(server.requests) == before_incremental + 1
        last_payload = server.requests[-1]["payload"]
        assert len(last_payload["messages"]) == 1
        assert "第三段新增内容" in last_payload["messages"][0]["content"]
        assert "第三段新增内容" in output_path.read_text(encoding="utf-8")

        # 刷新时切换模型、关闭领域提示，接受英文全称语言别名
        capsys.readouterr()
        refresh_args = [
            *args,
            "--refresh",
            "--model",
            "qwen-mt-plus",
            "--domain-hint",
            "",
            "--source-lang",
            "Chinese",
            "--target-lang",
            "English",
        ]
        before_refresh = len(server.requests)
        assert translate_docs.main(refresh_args) == 0
        assert len(server.requests) == before_refresh + 1
        refresh_out = capsys.readouterr().out
        assert "来源 qwen-mt:qwen-mt-plus" in refresh_out
        refresh_payload = server.requests[-1]["payload"]
        assert refresh_payload["model"] == "qwen-mt-plus"
        refresh_options = refresh_payload["translation_options"]
        assert "domains" not in refresh_options
        assert refresh_options["source_lang"] == "Chinese"
        assert refresh_options["target_lang"] == "English"
        refreshed_cache = cache_path.read_text(encoding="utf-8")
        assert "provider: qwen-mt:qwen-mt-plus" in refreshed_cache


def test_cli_qwenmt_missing_key_error_and_invalid_language(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """缺 Key、非法语言与接口错误返回 2；400 带追踪号且不写缓存。"""
    root, _ = _prepare_fake_repo(tmp_path)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    assert (
        translate_docs.main(["--root", str(root), "--dry-run", "docs/sample.md"]) == 0
    )
    output = capsys.readouterr().out
    assert "[dry-run] provider=qwen-mt（模型 qwen-mt-flash）" in output
    assert "未读取 API Key" in output
    assert not (root / "docs" / "sample.en.md").exists()

    assert translate_docs.main(["--root", str(root), "docs/sample.md"]) == 2
    error = capsys.readouterr().err
    assert "DASHSCOPE_API_KEY" in error
    assert "bailian.console.aliyun.com" in error

    assert (
        translate_docs.main(
            ["--root", str(root), "--source-lang", "fr", "--dry-run", "docs/sample.md"]
        )
        == 2
    )
    assert "不支持的语言" in capsys.readouterr().err

    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-test")

    def bad_request(
        path: str, headers: dict[str, str], payload: dict[str, Any]
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        """固定返回 400 参数错误。"""
        _ = (path, headers, payload)
        return (
            400,
            {},
            {"error": {"code": "InvalidParameter"}, "request_id": "req-cli-400"},
        )

    with fake_qwen_server(bad_request) as (endpoint, server):
        assert (
            translate_docs.main(
                [
                    "--root",
                    str(root),
                    "--endpoint",
                    endpoint,
                    "--min-interval",
                    "0",
                    "docs/sample.md",
                ]
            )
            == 2
        )
        error = capsys.readouterr().err
        assert "InvalidParameter" in error
        assert "req-cli-400" in error
        assert "请求追踪号" in error
        assert len(server.requests) == 1
        assert not (root / "docs" / "sample.en.md").exists()
        assert not (root / "docs" / "i18n" / "tm" / "zh-en.po").exists()

    with pytest.raises(SystemExit):
        translate_docs.main(
            ["--root", str(root), "--min-interval", "-1", "docs/sample.md"]
        )


def test_cli_all_discovers_dev_docs_and_runs_offline_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--all 只选择 docs/dev 中文文档（排除 archive 与英文镜像）并可离线检查。"""
    root = tmp_path / "repo"
    dev = root / "docs" / "dev"
    (dev / "design").mkdir(parents=True)
    (dev / "archive").mkdir(parents=True)
    _write_glossary(root / "docs" / "i18n" / "glossary.zh-en.yaml")
    (dev / "README.md").write_text("# 开发\n\n入口说明。\n", encoding="utf-8")
    (dev / "design" / "a.md").write_text("# 设计\n\n设计说明。\n", encoding="utf-8")
    (dev / "archive" / "old.md").write_text("# 归档\n\n归档中文。\n", encoding="utf-8")
    (dev / "README.en.md").write_text("# English\n", encoding="utf-8")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-test")
    with fake_qwen_server() as (endpoint, _):
        args = [
            "--root",
            str(root),
            "--endpoint",
            endpoint,
            "--min-interval",
            "0",
            "--all",
        ]
        assert translate_docs.main(args) == 0
    assert (dev / "README.en.md").is_file()
    assert (dev / "design" / "a.en.md").is_file()
    assert not (dev / "archive" / "old.en.md").exists()
    capsys.readouterr()
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    assert translate_docs.main(["--root", str(root), "--check", "--all"]) == 0
    assert "翻译检查通过（共 2 个文件）" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        translate_docs.main(["--root", str(root), "--dry-run"])
    with pytest.raises(SystemExit):
        translate_docs.main(
            ["--root", str(root), "--dry-run", "--all", "docs/dev/README.md"]
        )
