"""Deterministic providers for unit tests. Never call the network."""

from collections.abc import AsyncIterator
from typing import Any

from app.observability.llm_ledger import provider_call
from app.providers.base import LLMResponse, NativeToolCall
from app.providers.embeddings import HashEmbeddingProvider
from app.schemas.common import ObservedUsage, TokenUsage


class FakeLLMProvider:
    def __init__(
        self,
        canned: dict[str, str] | None = None,
        *,
        usages: list[TokenUsage] | None = None,
        tool_calls: list[NativeToolCall] | None = None,
    ) -> None:
        self.canned = canned or {}
        self.calls: list[list[dict[str, Any]]] = []
        self._usages = usages
        self._tool_calls = tool_calls
        self.tool_requests: list[dict[str, Any]] = []

    async def ping(self) -> bool:
        return True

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
        with provider_call("fake", "fake") as call:
            with call.attempt(transport="synthetic", usage_source="synthetic") as attempt:
                if tools is not None:
                    self.tool_requests.append({"tools": tools, "tool_choice": tool_choice})
                response = self._reply(messages)
                if tools is not None and self._tool_calls is not None:
                    response.tool_calls = list(self._tool_calls)
                attempt.usage = ObservedUsage.from_raw(
                    response.usage.model_dump(exclude_unset=True)
                )
                return response

    def _reply(self, messages: list[dict[str, Any]]) -> LLMResponse:
        usage = (
            self._usages[len(self.calls)]
            if self._usages is not None
            else TokenUsage(total_tokens=8)
        )
        self.calls.append(messages)
        user_text = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        for needle, answer in self.canned.items():
            if needle in user_text:
                return LLMResponse(content=answer, usage=usage, model="fake")
        # Default structured-ish reply used by tests that only care about plumbing.
        return LLMResponse(
            content='{"label":"faq_policy","confidence":0.9,"rationale":"fake"}',
            usage=usage,
            model="fake",
        )

    async def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
        response_format: dict[str, str] | None = None,
    ) -> AsyncIterator[str]:
        response = await self.generate(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
        )
        text = response.content or ""
        for index in range(0, len(text), 4):
            yield text[index : index + 4]


class FakeEmbeddingProvider(HashEmbeddingProvider):
    pass


class OfflineLLMProvider(FakeLLMProvider):
    """Marker for a runtime without a configured generation model.

    FakeLLMProvider remains available for tests with canned structured replies.
    Runtime nodes use this marker to avoid presenting its test JSON as an answer.
    """
