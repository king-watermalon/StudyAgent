"""LLM 客户端：DeepSeek（OpenAI 兼容接口）+ 工具调用。

只做一件事：把 messages + tools 发出去，把 content / tool_calls 原样取回来。
不做任何"模型失败就编个答案"的兜底——失败必须冒泡到用户。
"""

from __future__ import annotations

import time
from typing import Any

from .config import settings


class LLMError(RuntimeError):
    """模型调用失败。上层必须如实告知用户，不得伪造结果。"""


class LLMClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        temperature: float = 0.2,
        max_retries: int = 3,
    ):
        self.api_key = api_key or settings.api_key
        self.base_url = base_url or settings.base_url
        self.model = model or settings.model
        self.temperature = temperature
        self.max_retries = max_retries
        self._client: Any = None

    @property
    def client(self):
        if self._client is None:
            if not self.api_key:
                raise LLMError(
                    "未配置 DEEPSEEK_API_KEY。请复制 .env.example 为 .env 并填入自己的 key。"
                )
            from openai import OpenAI

            self._client = OpenAI(api_key=self.api_key, base_url=self.base_url, timeout=60.0)
        return self._client

    def chat(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        temperature: float | None = None,
    ) -> dict:
        """返回 {"content": str, "tool_calls": [{"id","name","arguments"}], "usage": dict}。"""
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        last_err: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self.client.chat.completions.create(**kwargs)
                msg = resp.choices[0].message
                tool_calls = [
                    {
                        "id": tc.id,
                        "name": tc.function.name,
                        "arguments": tc.function.arguments or "{}",
                    }
                    for tc in (msg.tool_calls or [])
                ]
                usage = {}
                if resp.usage:
                    usage = {
                        "prompt_tokens": resp.usage.prompt_tokens,
                        "completion_tokens": resp.usage.completion_tokens,
                        "total_tokens": resp.usage.total_tokens,
                    }
                return {"content": msg.content or "", "tool_calls": tool_calls, "usage": usage}
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                name = type(exc).__name__
                retryable = any(
                    k in name for k in ("RateLimit", "Timeout", "APIConnection", "InternalServer", "Overloaded")
                )
                if attempt < self.max_retries and retryable:
                    time.sleep(min(2 ** attempt, 8))
                    continue
                break
        raise LLMError(f"模型调用失败（{type(last_err).__name__}）：{last_err}")
