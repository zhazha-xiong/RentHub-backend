"""OpenAI 兼容接口客户端。

实际网关（aigw.dlut.edu.cn）的行为与标准 OpenAI 有两点差异，这里一并兼容：

1. **无论 `stream` 传什么，响应都是 SSE 流**（`data: {...}` 分块）。
   所以不区分流式/非流式，统一按 SSE 解析，逐个产出增量文本。
2. **长输出会挂住不返回**，短输出（几十 token）0.5 秒内就回。
   因此限制 `max_tokens`，并在超时时抛 `AiUpstreamError` 交给上层降级。

一切失败都抛 `AiUpstreamError`，由调用方决定降级，不在这里吞掉。
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import httpx

from app.core.config import settings

#: 单次生成的 token 上限。网关对长输出不友好，压小以保证及时返回。
MAX_TOKENS = 200
#: 流式对话的首包等待上限（秒）。上游网关偶发排队 15~30s，快速降级到规则结果避免页面假死。
STREAM_FIRST_BYTE_TIMEOUT = 6.0
STREAM_READ_TIMEOUT = 8.0


class AiUpstreamError(RuntimeError):
    """模型不可用（网络、超时、非 200、格式异常）。"""


def enabled() -> bool:
    return settings.ai_enabled


def _endpoint() -> str:
    base = (settings.LLM_BASE_URL or "").rstrip("/")
    if base.endswith("/v1"):
        return f"{base}/chat/completions"
    return f"{base}/v1/chat/completions"


def _payload(messages: list[dict[str, str]]) -> dict[str, object]:
    return {
        "model": settings.LLM_MODEL,
        "messages": messages,
        "stream": True,
        "temperature": 0.3,
        "max_tokens": MAX_TOKENS,
    }


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.LLM_API_KEY}",
        "Content-Type": "application/json",
    }


def _extract_delta(chunk: str) -> str | None:
    """从一行 SSE 数据里取增量文本。"""
    if not chunk.startswith("data:"):
        return None
    body = chunk[len("data:") :].strip()
    if not body or body == "[DONE]":
        return None
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        return None
    choices = parsed.get("choices") or []
    if not choices:
        return None
    choice = choices[0]
    delta = choice.get("delta") or {}
    content = delta.get("content")
    if isinstance(content, str) and content:
        return content
    # 少数实现只在 message 里给全文
    message = choice.get("message") or {}
    final = message.get("content")
    return final if isinstance(final, str) and final else None


def stream_chat(
    messages: list[dict[str, str]],
    *,
    read_timeout: float | None = None,
) -> Iterator[str]:
    """流式产出模型增量文本。调用方负责捕获 `AiUpstreamError` 做降级。"""
    if not enabled():
        raise AiUpstreamError("模型未配置")

    effective_read = (
        read_timeout if read_timeout is not None else float(settings.LLM_TIMEOUT_SECONDS)
    )
    timeout = httpx.Timeout(
        connect=3.0,
        read=effective_read,
        write=5.0,
        pool=3.0,
    )
    try:
        with (
            httpx.Client(timeout=timeout) as client,
            client.stream(
                "POST", _endpoint(), headers=_headers(), json=_payload(messages)
            ) as response,
        ):
            if response.status_code != 200:
                raise AiUpstreamError(f"模型返回 {response.status_code}")
            for raw in response.iter_lines():
                if raw.strip() == "data: [DONE]":
                    break
                piece = _extract_delta(raw)
                if piece:
                    yield piece
    except httpx.TimeoutException as exc:
        raise AiUpstreamError("模型响应超时") from exc
    except httpx.HTTPError as exc:
        raise AiUpstreamError(f"模型请求失败：{exc}") from exc


def complete(messages: list[dict[str, str]]) -> str:
    """把流式增量拼成整段，用于文案生成这类一次性输出。"""
    parts = list(stream_chat(messages))
    text = "".join(parts).strip()
    if not text:
        raise AiUpstreamError("模型返回空内容")
    return text
