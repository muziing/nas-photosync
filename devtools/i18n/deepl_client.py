"""
DeepL 文本翻译客户端

只依赖标准库 ``urllib``，支持 Free/Pro 端点、请求体大小限制分批、
429/5xx 指数退避重试以及 456 配额耗尽快速失败。API Key 只从调用方传入
并写入请求头，不写入日志、异常消息或输出。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# Free Key 统一带 :fx 后缀，用于自动选择免费端点
DEEPL_FREE_ENDPOINT = "https://api-free.deepl.com"
DEEPL_PRO_ENDPOINT = "https://api.deepl.com"
# DeepL 官方限制单次请求总大小 128 KiB，这里留出余量
MAX_REQUEST_BYTES = 100 * 1024
MAX_BATCH_ITEMS = 40
# 单条文本过大时直接失败，避免发送必然被服务端拒绝的请求
MAX_SINGLE_TEXT_BYTES = 110 * 1024


class DeepLError(RuntimeError):
    """DeepL API 调用失败。"""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        trace_id: str | None = None,
        retry_after: str | None = None,
    ) -> None:
        """保存错误信息与可选的 HTTP 状态、追踪号、重试等待提示。

        Args:
            message: 人类可读的错误说明。
            status: HTTP 状态码；网络错误时为 None。
            trace_id: DeepL 响应头 ``X-Trace-ID``。
            retry_after: DeepL 响应头 ``Retry-After`` 原始值。
        """
        super().__init__(message)
        self.status = status
        self.trace_id = trace_id
        self.retry_after = retry_after


@dataclass(frozen=True)
class DeepLTranslationResult:
    """一批文本的翻译结果。

    Attributes:
        texts: 与请求顺序一致的译文列表。
        billed_characters: DeepL 返回的计费字符总数；未提供时为 None。
    """

    texts: tuple[str, ...]
    billed_characters: int | None


def resolve_endpoint(api_key: str, override: str | None = None) -> str:
    """解析 DeepL API 基地址。

    Args:
        api_key: DeepL API Key。
        override: 显式指定的基地址；为空时按 Key 后缀自动判断。

    Returns:
        去掉末尾斜杠的 API 基地址。
    """
    if override and override.strip():
        return override.strip().rstrip("/")
    if api_key.endswith(":fx"):
        return DEEPL_FREE_ENDPOINT
    return DEEPL_PRO_ENDPOINT


class DeepLClient:
    """DeepL ``/v2/translate`` 的轻量同步客户端。"""

    def __init__(
        self,
        api_key: str,
        *,
        endpoint: str | None = None,
        source_lang: str = "ZH",
        target_lang: str = "EN-US",
        timeout: float = 60.0,
        max_retries: int = 3,
        retry_backoff: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
        opener: Callable[..., Any] = urlopen,
    ) -> None:
        """初始化客户端。

        Args:
            api_key: DeepL API Key，不得为空。
            endpoint: 可选的 API 基地址覆盖。
            source_lang: 源语言代码。
            target_lang: 目标语言代码。
            timeout: 单次 HTTP 请求超时秒数。
            max_retries: 429/5xx/网络错误的最大重试次数。
            retry_backoff: 首次重试等待秒数，之后指数翻倍。
            sleep: 可注入的等待函数，测试中可替换为无阻塞实现。
            opener: 可注入的 ``urlopen`` 兼容函数，默认使用标准库。
        """
        if not api_key.strip():
            raise ValueError("DeepL API Key 不能为空")
        self._api_key = api_key.strip()
        self.endpoint = resolve_endpoint(self._api_key, endpoint)
        self.source_lang = source_lang
        self.target_lang = target_lang
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff
        self._sleep = sleep
        self._opener = opener

    def _payload(self, texts: list[str]) -> dict[str, Any]:
        """构造单次翻译请求体。

        Args:
            texts: 待翻译文本列表。

        Returns:
            JSON 可序列化的请求体字典。
        """
        return {
            "text": texts,
            "source_lang": self.source_lang,
            "target_lang": self.target_lang,
            "tag_handling": "xml",
            "preserve_formatting": True,
            "show_billed_characters": True,
        }

    def _encode(self, texts: list[str]) -> bytes:
        """把请求体编码为 UTF-8 JSON 字节串。

        Args:
            texts: 待翻译文本列表。

        Returns:
            JSON 字节串。
        """
        return json.dumps(self._payload(texts), ensure_ascii=False).encode("utf-8")

    def _batches(self, texts: list[str]) -> list[list[str]]:
        """按请求体字节数与条目数限制切分文本。

        Args:
            texts: 待翻译文本列表。

        Returns:
            分批后的文本列表。

        Raises:
            DeepLError: 单条文本超过请求大小限制。
        """
        batches: list[list[str]] = []
        current: list[str] = []
        for text in texts:
            single = self._encode([text])
            if len(single) > MAX_SINGLE_TEXT_BYTES:
                raise DeepLError(
                    f"单个文本片段过大（{len(single)} 字节），请拆分后再翻译"
                )
            candidate = [*current, text]
            if current and (
                len(candidate) > MAX_BATCH_ITEMS
                or len(self._encode(candidate)) > MAX_REQUEST_BYTES
            ):
                batches.append(current)
                candidate = [text]
            current = candidate
        if current:
            batches.append(current)
        return batches

    def _retry_delay(self, attempt: int, retry_after: str | None) -> float:
        """计算下一次重试前的等待时间。

        Args:
            attempt: 从 0 开始的重试序号。
            retry_after: 响应头 ``Retry-After`` 的原始值。

        Returns:
            等待秒数，优先采用可解析的 ``Retry-After``。
        """
        if retry_after:
            try:
                return max(0.0, float(retry_after))
            except ValueError:
                pass
        return self.retry_backoff * (2**attempt)

    def _post(self, body: bytes) -> dict[str, Any]:
        """发送一次 HTTP 请求并解析 JSON 响应。

        Args:
            body: 请求体 JSON 字节串。

        Returns:
            解析后的 JSON 对象。

        Raises:
            DeepLError: HTTP 错误、网络错误或响应格式非法。
        """
        request = Request(
            f"{self.endpoint}/v2/translate",
            data=body,
            headers={
                "Authorization": f"DeepL-Auth-Key {self._api_key}",
                "Content-Type": "application/json",
                "User-Agent": "nas-photosync-i18n-poc/0.1",
            },
            method="POST",
        )
        try:
            with self._opener(request, timeout=self.timeout) as response:
                raw = response.read()
        except HTTPError as exc:
            detail = ""
            try:
                payload = json.loads(exc.read().decode("utf-8", errors="replace"))
                if isinstance(payload, dict):
                    detail = str(payload.get("message") or "")
            except (OSError, ValueError):
                detail = ""
            trace_id = exc.headers.get("X-Trace-ID") if exc.headers else None
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            message = detail or exc.reason or "请求失败"
            raise DeepLError(
                f"DeepL API 返回 HTTP {exc.code}: {message}",
                status=exc.code,
                trace_id=trace_id,
                retry_after=retry_after,
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise DeepLError(f"无法连接 DeepL API: {reason}") from exc
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise DeepLError("DeepL API 返回的不是合法 JSON") from exc
        if not isinstance(payload, dict):
            raise DeepLError("DeepL API 响应顶层不是 JSON 对象")
        return payload

    def _translate_chunk(self, texts: list[str]) -> DeepLTranslationResult:
        """翻译一个已满足大小限制的批次，必要时重试。

        Args:
            texts: 文本列表。

        Returns:
            译文与计费字符数。

        Raises:
            DeepLError: 重试耗尽或遇到不可重试错误。
        """
        body = self._encode(texts)
        for attempt in range(self.max_retries + 1):
            try:
                payload = self._post(body)
            except DeepLError as exc:
                retryable = (
                    exc.status is None
                    or exc.status == 429
                    or (exc.status is not None and 500 <= exc.status < 600)
                )
                if not retryable or attempt >= self.max_retries:
                    raise
                self._sleep(self._retry_delay(attempt, exc.retry_after))
                continue

            translations = payload.get("translations")
            if not isinstance(translations, list) or len(translations) != len(texts):
                raise DeepLError("DeepL API 响应中的 translations 数量与请求不一致")
            restored: list[str] = []
            total_billed: int | None = None
            for item in translations:
                if not isinstance(item, dict) or not isinstance(item.get("text"), str):
                    raise DeepLError("DeepL API 响应条目缺少 text 字段")
                restored.append(item["text"])
                item_billed = item.get("billed_characters")
                if isinstance(item_billed, int):
                    total_billed = (total_billed or 0) + item_billed
            return DeepLTranslationResult(
                texts=tuple(restored), billed_characters=total_billed
            )
        # 理论上循环内必然 return 或 raise
        raise DeepLError("DeepL API 重试逻辑异常结束")

    def translate(self, texts: list[str]) -> DeepLTranslationResult:
        """翻译一组文本，自动分批并汇总结果。

        Args:
            texts: 待翻译文本列表。

        Returns:
            与输入等长的译文列表及计费字符总数。

        Raises:
            DeepLError: 任意批次翻译失败。
        """
        if not texts:
            return DeepLTranslationResult(texts=(), billed_characters=0)
        all_texts: list[str] = []
        billed_total: int | None = None
        for batch in self._batches(texts):
            result = self._translate_chunk(batch)
            all_texts.extend(result.texts)
            if result.billed_characters is not None:
                billed_total = (billed_total or 0) + result.billed_characters
        return DeepLTranslationResult(
            texts=tuple(all_texts), billed_characters=billed_total
        )
