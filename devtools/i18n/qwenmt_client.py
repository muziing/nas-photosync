"""
Qwen-MT 文本翻译客户端（阿里云百炼 OpenAI 兼容接口）

只依赖标准库 ``urllib``，调用 DashScope 兼容模式的 ``/chat/completions``
接口，并通过非标准的 ``translation_options`` 参数传入源/目标语种、术语表
与领域提示。支持多行打包批量翻译、返回行数校验与逐条回退、429/5xx 指数
退避重试以及按最小请求间隔限流。API Key 只从调用方传入并写入
``Authorization`` 请求头，不写入日志、异常消息或输出。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# 华北 2（北京）地域默认的 OpenAI 兼容地址；业务空间专属域名可通过 endpoint 覆盖
DASHSCOPE_DEFAULT_ENDPOINT = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_MODEL = "qwen-mt-flash"
# 北京地域 qwen-mt-flash 限流为 RPM 60 / TPM 35000，且单次输入上限 8192 Token；
# 按字符数保守限制打包规模，为术语表与领域提示的输入 Token 留出余量。
MAX_BATCH_ITEMS = 16
MAX_BATCH_CHARS = 2500
MAX_SINGLE_TEXT_CHARS = 6000
# 默认 1 秒间隔对应 RPM 60 的限流上限
DEFAULT_MIN_INTERVAL = 1.0
DEFAULT_RETRY_BACKOFF = 1.0
DEFAULT_TIMEOUT = 60.0


class QwenMTError(RuntimeError):
    """Qwen-MT API 调用失败。"""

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
            trace_id: 响应头或响应体中的请求追踪号。
            retry_after: 响应头 ``Retry-After`` 原始值。
        """
        super().__init__(message)
        self.status = status
        self.trace_id = trace_id
        self.retry_after = retry_after


@dataclass(frozen=True)
class QwenMTTranslationResult:
    """一批文本的翻译结果与 Token 消耗。

    Attributes:
        texts: 与请求顺序一致的译文列表。
        prompt_tokens: 输入 Token 总数。
        completion_tokens: 输出 Token 总数。
        total_tokens: 总 Token 数（优先采用服务端返回值）。
    """

    texts: tuple[str, ...]
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


@dataclass(frozen=True)
class _CallResult:
    """单次 HTTP 请求的解析结果。

    Attributes:
        content: 模型返回的译文文本。
        prompt_tokens: 本次请求的输入 Token 数。
        completion_tokens: 本次请求的输出 Token 数。
        total_tokens: 本次请求的总 Token 数。
    """

    content: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class _UsageCounter:
    """累计多次请求的 Token 消耗。"""

    def __init__(self) -> None:
        """初始化全零计数器。"""
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0

    def add(self, result: _CallResult) -> None:
        """累加一次请求的 Token 消耗。

        Args:
            result: 单次请求的解析结果。
        """
        self.prompt_tokens += result.prompt_tokens
        self.completion_tokens += result.completion_tokens
        self.total_tokens += result.total_tokens or (
            result.prompt_tokens + result.completion_tokens
        )


def resolve_endpoint(override: str | None = None) -> str:
    """解析 Qwen-MT 兼容模式 API 基地址。

    Args:
        override: 显式指定的基地址；为空时使用北京地域默认地址。

    Returns:
        去掉末尾斜杠的 API 基地址。
    """
    if override and override.strip():
        return override.strip().rstrip("/")
    return DASHSCOPE_DEFAULT_ENDPOINT


def _as_int(value: Any) -> int:
    """把响应中的 Token 数值安全转换为整数。

    Args:
        value: 响应字段原值。

    Returns:
        合法非负整数原样返回，否则返回 0。
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _extract_error(payload: Any) -> tuple[str, str | None]:
    """从 DashScope 错误响应体中提取可读消息与请求追踪号。

    Args:
        payload: 解析后的 JSON 响应体。

    Returns:
        ``(错误消息, 请求追踪号)``；缺失字段时返回空字符串或 None。
    """
    if not isinstance(payload, dict):
        return "", None
    request_id = payload.get("request_id")
    trace_id = str(request_id) if request_id else None
    error = payload.get("error")
    if isinstance(error, dict):
        message = error.get("message") or error.get("code") or ""
        return str(message), trace_id
    message = payload.get("message") or payload.get("code") or ""
    return str(message), trace_id


class QwenMTClient:
    """百炼 Qwen-MT ``/chat/completions`` 的轻量同步客户端。"""

    def __init__(
        self,
        api_key: str,
        *,
        endpoint: str | None = None,
        model: str = DEFAULT_MODEL,
        source_lang: str = "Chinese",
        target_lang: str = "English",
        domain_hint: str | None = None,
        terms: Sequence[tuple[str, str]] = (),
        min_interval: float = DEFAULT_MIN_INTERVAL,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = 3,
        retry_backoff: float = DEFAULT_RETRY_BACKOFF,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        opener: Callable[..., Any] = urlopen,
    ) -> None:
        """初始化客户端。

        Args:
            api_key: 百炼 API Key，不得为空。
            endpoint: 可选的兼容模式 API 基地址覆盖。
            model: Qwen-MT 模型 ID，默认 ``qwen-mt-flash``。
            source_lang: 源语言英文全称（或 ``auto``）。
            target_lang: 目标语言英文全称。
            domain_hint: 英文领域提示语句；为空时不传 ``domains``。
            terms: ``(源术语, 目标术语)`` 序列；每个批次只发送命中的条目。
            min_interval: 相邻 HTTP 请求的最小间隔秒数，用于控制 RPM。
            timeout: 单次 HTTP 请求超时秒数。
            max_retries: 429/5xx/网络错误的最大重试次数。
            retry_backoff: 首次重试等待秒数，之后指数翻倍。
            sleep: 可注入的等待函数，测试中可替换为无阻塞实现。
            clock: 可注入的单调时钟函数，用于最小请求间隔控制。
            opener: 可注入的 ``urlopen`` 兼容函数，默认使用标准库。
        """
        if not api_key.strip():
            raise ValueError("Qwen-MT API Key 不能为空")
        if min_interval < 0:
            raise ValueError("最小请求间隔不能为负数")
        self._api_key = api_key.strip()
        self.endpoint = resolve_endpoint(endpoint)
        self.model = model
        self.source_lang = source_lang
        self.target_lang = target_lang
        self.domain_hint = domain_hint
        self.terms = tuple(terms)
        self.min_interval = min_interval
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff
        self._sleep = sleep
        self._clock = clock
        self._opener = opener
        self._last_request_at: float | None = None

    def _translation_options(self, content: str) -> dict[str, Any]:
        """构造本次请求的 ``translation_options``。

        Args:
            content: 本次请求的待翻译文本（多行以换行拼接）。

        Returns:
            仅包含必需字段与命中术语/领域提示的选项字典。
        """
        options: dict[str, Any] = {
            "source_lang": self.source_lang,
            "target_lang": self.target_lang,
        }
        matched = [
            {"source": source, "target": target}
            for source, target in self.terms
            if source in content
        ]
        if matched:
            options["terms"] = matched
        if self.domain_hint:
            options["domains"] = self.domain_hint
        return options

    def _payload(self, batch: Sequence[str]) -> dict[str, Any]:
        """构造单次请求体。

        Args:
            batch: 打包为一个请求的文本片段列表；以换行拼接为单条 user 消息。

        Returns:
            JSON 可序列化的请求体字典。
        """
        content = "\n".join(batch)
        return {
            "model": self.model,
            "messages": [{"role": "user", "content": content}],
            "translation_options": self._translation_options(content),
            "stream": False,
        }

    def _encode(self, batch: Sequence[str]) -> bytes:
        """把请求体编码为 UTF-8 JSON 字节串。

        Args:
            batch: 打包为一个请求的文本片段列表。

        Returns:
            JSON 字节串。
        """
        return json.dumps(self._payload(batch), ensure_ascii=False).encode("utf-8")

    def _batches(self, texts: Sequence[str]) -> list[list[str]]:
        """按条目数与字符数上限切分文本。

        Args:
            texts: 待翻译文本列表。

        Returns:
            分批后的文本列表。

        Raises:
            QwenMTError: 单条文本超过单次请求安全上限。
        """
        batches: list[list[str]] = []
        current: list[str] = []
        current_chars = 0
        for text in texts:
            if len(text) > MAX_SINGLE_TEXT_CHARS:
                raise QwenMTError(
                    f"单个文本片段过大（{len(text)} 字符），请拆分后再翻译"
                )
            if current and (
                len(current) >= MAX_BATCH_ITEMS
                or current_chars + len(text) + 1 > MAX_BATCH_CHARS
            ):
                batches.append(current)
                current = []
                current_chars = 0
            current.append(text)
            current_chars += len(text) + 1
        if current:
            batches.append(current)
        return batches

    def _wait_turn(self) -> None:
        """按最小请求间隔等待，避免触发每分钟请求数限流。"""
        if self.min_interval <= 0:
            return
        now = self._clock()
        if self._last_request_at is not None:
            remaining = self.min_interval - (now - self._last_request_at)
            if remaining > 0:
                self._sleep(remaining)
        self._last_request_at = self._clock()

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
            QwenMTError: HTTP 错误、网络错误或响应格式非法。
        """
        request = Request(
            f"{self.endpoint}/chat/completions",
            data=body,
            headers={
                "Authorization": f"Bearer {self._api_key}",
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
            trace_id = None
            try:
                payload = json.loads(exc.read().decode("utf-8", errors="replace"))
                detail, trace_id = _extract_error(payload)
            except (OSError, ValueError):
                detail = ""
            if exc.headers:
                trace_id = trace_id or exc.headers.get("x-request-id")
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            message = detail or str(exc.reason or "")
            raise QwenMTError(
                f"Qwen-MT API 返回 HTTP {exc.code}: {message or '请求失败'}",
                status=exc.code,
                trace_id=trace_id,
                retry_after=retry_after,
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise QwenMTError(f"无法连接 Qwen-MT API: {reason}") from exc
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise QwenMTError("Qwen-MT API 返回的不是合法 JSON") from exc
        if not isinstance(payload, dict):
            raise QwenMTError("Qwen-MT API 响应顶层不是 JSON 对象")
        return payload

    def _parse(self, payload: dict[str, Any]) -> _CallResult:
        """校验成功响应并提取译文与 Token 消耗。

        Args:
            payload: 解析后的 JSON 响应对象。

        Returns:
            单次请求的解析结果。

        Raises:
            QwenMTError: 响应缺少 choices、message 或 content。
        """
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise QwenMTError("Qwen-MT API 响应缺少 choices")
        first = choices[0]
        message = first.get("message") if isinstance(first, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise QwenMTError("Qwen-MT API 响应缺少 message.content")
        usage = payload.get("usage")
        usage_dict = usage if isinstance(usage, dict) else {}
        return _CallResult(
            content=content,
            prompt_tokens=_as_int(usage_dict.get("prompt_tokens")),
            completion_tokens=_as_int(usage_dict.get("completion_tokens")),
            total_tokens=_as_int(usage_dict.get("total_tokens")),
        )

    def _request(self, batch: Sequence[str]) -> _CallResult:
        """翻译一个批次，必要时按退避策略重试。

        Args:
            batch: 打包为一个请求的文本片段列表。

        Returns:
            解析后的译文与 Token 消耗。

        Raises:
            QwenMTError: 重试耗尽或遇到不可重试错误。
        """
        body = self._encode(batch)
        for attempt in range(self.max_retries + 1):
            try:
                self._wait_turn()
                payload = self._post(body)
            except QwenMTError as exc:
                retryable = (
                    exc.status is None
                    or exc.status == 429
                    or (exc.status is not None and 500 <= exc.status < 600)
                )
                if not retryable or attempt >= self.max_retries:
                    raise
                self._sleep(self._retry_delay(attempt, exc.retry_after))
                continue
            return self._parse(payload)
        # 理论上循环内必然 return 或 raise
        raise QwenMTError("Qwen-MT API 重试逻辑异常结束")

    def translate(self, texts: Sequence[str]) -> QwenMTTranslationResult:
        """翻译一组文本，自动打包、校验行数并汇总 Token 消耗。

        多行打包依赖模型逐行输出；若返回行数与打包数量不一致，则对该批次
        逐条重新请求，保证译文与输入一一对应。

        Args:
            texts: 待翻译文本列表。

        Returns:
            与输入等长的译文列表及 Token 消耗统计。

        Raises:
            QwenMTError: 任意请求失败或响应结构非法。
        """
        if not texts:
            return QwenMTTranslationResult(
                texts=(), prompt_tokens=0, completion_tokens=0, total_tokens=0
            )
        outputs: list[str] = []
        usage = _UsageCounter()
        for batch in self._batches(texts):
            result = self._request(batch)
            usage.add(result)
            if len(batch) == 1:
                outputs.append(result.content.strip())
                continue
            lines = [line.rstrip("\r") for line in result.content.split("\n")]
            if len(lines) == len(batch):
                outputs.extend(lines)
                continue
            # 模型可能合并或拆分换行，回退为逐条请求以保证顺序与数量一致
            for text in batch:
                single = self._request([text])
                usage.add(single)
                outputs.append(single.content.strip())
        return QwenMTTranslationResult(
            texts=tuple(outputs),
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            total_tokens=usage.total_tokens,
        )
