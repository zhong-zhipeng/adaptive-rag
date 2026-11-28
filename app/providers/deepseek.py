"""DeepSeek chat-completion provider."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

import httpx
from pydantic import ValidationError

from app.config.settings import Settings
from app.core.exceptions import LLMProviderError
from app.core.retry import is_retryable_status, with_exponential_backoff
from app.observability.llm_ledger import ProviderCall, provider_call
from app.providers.base import LLMResponse, NativeToolCall
from app.schemas.common import LLMAttemptRecord, ObservedUsage, TokenUsage

logger = logging.getLogger(__name__)


class DeepSeekProvider:
    """OpenAI-compatible DeepSeek chat completions client.

    Timeouts are split so a hung connect does not block a worker forever.
    400/401/403 are not retried.
    """

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=settings.deepseek_base_url.rstrip("/"),
            timeout=httpx.Timeout(
                connect=3.0,
                read=settings.llm_timeout_seconds,
                write=10.0,
                pool=5.0,
            ),
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def ping(self) -> bool:
        """Do not call chat completions here — readiness must stay cheap."""
        return bool(self._settings.deepseek_api_key.get_secret_value())

    async def generate(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
        response_format: dict[str, str] | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
    ) -> LLMResponse:
        with provider_call("deepseek", self._settings.deepseek_model) as call:
            return await self._generate(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                tools=tools,
                tool_choice=tool_choice,
                call=call,
            )

    async def _generate(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float,
        max_tokens: int,
        response_format: dict[str, str] | None,
        tools: list[dict[str, Any]] | None,
        tool_choice: str | dict[str, Any] | None,
        call: ProviderCall,
    ) -> LLMResponse:
        api_key = self._settings.deepseek_api_key.get_secret_value()
        if not api_key:
            raise LLMProviderError("DeepSeek API key is not configured")

        payload: dict[str, object] = {
            "model": self._settings.deepseek_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "thinking": {
                "type": "enabled" if self._settings.deepseek_thinking_enabled else "disabled"
            },
        }
        if response_format is not None:
            payload["response_format"] = response_format
        if tools is not None:
            payload["tools"] = tools
            # Named tool_choice requires non-thinking mode in the DeepSeek API.
            # Keep this one-shot planner's mode explicit; ordinary generation
            # and the raw text-stream interface keep their existing behavior.
            payload["thinking"] = {"type": "disabled"}
        if tool_choice is not None:
            payload["tool_choice"] = tool_choice

        async def _call() -> LLMResponse:
            with call.attempt() as attempt:
                return await self._request_once(payload, api_key, attempt)

        return await with_exponential_backoff(
            _call,
            max_attempts=self._settings.llm_max_retries,
            operation_name="deepseek.generate",
        )

    async def _request_once(
        self,
        payload: dict[str, object],
        api_key: str,
        attempt: LLMAttemptRecord,
    ) -> LLMResponse:
        try:
            response = await self._client.post(
                "/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=payload,
            )
        except httpx.TimeoutException as exc:
            raise LLMProviderError("DeepSeek request timed out", timeout=True) from exc
        except httpx.HTTPError as exc:
            raise LLMProviderError("DeepSeek transport error") from exc
        # A response may carry usage even when its status/choices are invalid.
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            attempt.usage = ObservedUsage.from_raw(body.get("usage"))
        if response.status_code in {400, 401, 403, 404, 422}:
            raise LLMProviderError(f"DeepSeek HTTP {response.status_code}", retryable=False)
        if response.status_code == 429:
            raise LLMProviderError("DeepSeek rate limited", rate_limited=True)
        if response.status_code >= 400:
            raise LLMProviderError(f"DeepSeek HTTP {response.status_code}")
        if body is None:
            body = response.json()  # Preserve the existing malformed-JSON failure behavior.
        try:
            message = body["choices"][0]["message"]
            if not isinstance(message, dict):
                raise TypeError("message must be an object")
            content = message.get("content")
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMProviderError("DeepSeek response missing choices") from exc
        raw_calls = message.get("tool_calls") or []
        if not isinstance(raw_calls, list) or len(raw_calls) > 64:
            raise LLMProviderError("invalid tool-call response", retryable=False)
        try:
            tool_calls = [NativeToolCall.model_validate(item) for item in raw_calls]
        except ValidationError as exc:
            raise LLMProviderError("invalid tool-call response", retryable=False) from exc
        if content is not None and not isinstance(content, str):
            raise LLMProviderError("invalid completion content", retryable=False)
        usage = TokenUsage(
            **{field: getattr(attempt.usage, field) or 0 for field in TokenUsage.model_fields}
        )
        reasoning = message.get("reasoning_content")
        return LLMResponse(
            content=content or "",
            usage=usage,
            model=self._settings.deepseek_model,
            tool_calls=tool_calls,
            reasoning_content=reasoning if isinstance(reasoning, str) else None,
        )

    async def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
        response_format: dict[str, str] | None = None,
    ) -> AsyncIterator[str]:
        from contextlib import aclosing

        with provider_call("deepseek", self._settings.deepseek_model) as call:
            # Key validation is local, not an HTTP attempt.
            if not self._settings.deepseek_api_key.get_secret_value():
                raise LLMProviderError("DeepSeek API key is not configured")
            with call.attempt() as attempt:
                async with aclosing(
                    self._stream(
                        messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        response_format=response_format,
                        attempt=attempt,
                    )
                ) as chunks:
                    async for chunk in chunks:
                        yield chunk

    async def _stream(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float,
        max_tokens: int,
        response_format: dict[str, str] | None,
        attempt: LLMAttemptRecord,
    ) -> AsyncGenerator[str, None]:
        api_key = self._settings.deepseek_api_key.get_secret_value()
        if not api_key:
            raise LLMProviderError("DeepSeek API key is not configured")

        payload: dict[str, object] = {
            "model": self._settings.deepseek_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "thinking": {
                "type": "enabled" if self._settings.deepseek_thinking_enabled else "disabled"
            },
            "stream": True,
        }
        if response_format is not None:
            payload["response_format"] = response_format

        try:
            async with self._client.stream(
                "POST",
                "/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=payload,
            ) as response:
                if response.status_code in {400, 401, 403, 404, 422}:
                    raise LLMProviderError(
                        f"DeepSeek HTTP {response.status_code}",
                        retryable=False,
                    )
                if response.status_code == 429:
                    raise LLMProviderError("DeepSeek rate limited", rate_limited=True)
                if is_retryable_status(response.status_code):
                    raise LLMProviderError(f"DeepSeek HTTP {response.status_code}")
                if response.status_code >= 400:
                    raise LLMProviderError(f"DeepSeek HTTP {response.status_code}")
                async for line in response.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = line[6:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(data)
                        if isinstance(chunk, dict) and chunk.get("usage") is not None:
                            attempt.usage = ObservedUsage.from_raw(chunk["usage"])
                        delta = chunk["choices"][0].get("delta", {}).get("content") or ""
                    except (json.JSONDecodeError, KeyError, IndexError, TypeError):
                        continue
                    if delta:
                        yield delta
        except httpx.TimeoutException as exc:
            raise LLMProviderError("DeepSeek stream timed out", timeout=True) from exc
        except httpx.HTTPError as exc:
            raise LLMProviderError("DeepSeek stream transport error") from exc
