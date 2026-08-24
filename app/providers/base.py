"""Provider protocols and shared response types."""

from collections.abc import AsyncIterator
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from app.schemas.common import TokenUsage


class ChatMessageDict(dict):
    """OpenAI-compatible chat message: role + content."""


class NativeFunction(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    arguments: str


class NativeToolCall(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    type: Literal["function"] = "function"
    function: NativeFunction


class LLMResponse:
    """A single chat-completion result.

    Attributes:
        content: The assistant message text.
        usage: Token accounting for the call; defaults to an empty breakdown.
        model: Identifier of the model that produced the response.
        tool_calls: Native function calls; arguments remain JSON strings until planning.
    """

    __slots__ = ("content", "usage", "model", "tool_calls", "reasoning_content")

    def __init__(
        self,
        content: str,
        usage: TokenUsage | None = None,
        model: str = "",
        *,
        tool_calls: list[NativeToolCall] | None = None,
        reasoning_content: str | None = None,
    ) -> None:
        self.content = content
        self.usage = usage or TokenUsage()
        self.model = model
        self.tool_calls = tool_calls or []
        self.reasoning_content = reasoning_content

    def assistant_message(self) -> dict[str, Any]:
        message: dict[str, Any] = {"role": "assistant", "content": self.content or None}
        if self.tool_calls:
            message["tool_calls"] = [call.model_dump() for call in self.tool_calls]
        if self.reasoning_content is not None:
            message["reasoning_content"] = self.reasoning_content
        return message


class LLMProvider(Protocol):
    """Chat-completion backend (DeepSeek in production, a fake in tests)."""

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
        """Return one completion.

        Args:
            messages: OpenAI-style messages, each with ``role`` and ``content``.
            temperature: Sampling temperature; 0.0 keeps output deterministic.
            max_tokens: Upper bound on generated tokens.
            response_format: Optional constraint such as ``{"type": "json_object"}``.
            tools: Optional native tool definitions, filtered by application policy.
            tool_choice: Optional automatic or named native tool selection.

        Returns:
            The completion together with token usage.

        Raises:
            LLMProviderError: If the upstream call fails after retries.
        """
        ...

    async def ping(self) -> bool:
        """Return True when the backend is reachable."""
        ...

    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
        response_format: dict[str, str] | None = None,
    ) -> AsyncIterator[str]:
        """Yield completion tokens. Implemented by DeepSeek and Fake providers."""
        ...


class EmbeddingProvider(Protocol):
    """Dense-embedding backend used for indexing and query encoding."""

    dim: int

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of texts into vectors of length :attr:`dim`."""
        ...

    async def ping(self) -> bool:
        """Return True when the backend is reachable."""
        ...


class RerankProvider(Protocol):
    """Cross-encoder reranking backend over candidate documents."""

    async def rerank(
        self,
        query: str,
        documents: list[str],
        *,
        top_n: int,
    ) -> list[tuple[int, float]]:
        """Return (original_index, relevance_score) sorted by score desc."""
        ...
