"""Shared API response primitives."""

from typing import Any

from pydantic import BaseModel, Field

from app.core.error_codes import ErrorCode


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class ObservedUsage(BaseModel):
    """Missing upstream counts stay null; they are not measured zeroes."""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None

    @classmethod
    def from_raw(cls, raw: Any) -> "ObservedUsage":
        values = {}
        if isinstance(raw, dict):
            for key in cls.model_fields:
                value = raw.get(key)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    values[key] = value
        return cls(**values)


class LLMAttemptRecord(BaseModel):
    attempt: int
    transport: str
    usage_source: str
    success: bool | None = None
    error_code: str | None = None
    elapsed_ms: float = 0.0
    usage: ObservedUsage = Field(default_factory=ObservedUsage)


class LLMCallRecord(BaseModel):
    call_id: str
    node: str
    operation: str
    provider: str
    model: str
    success: bool | None = None
    error_code: str | None = None
    elapsed_ms: float = 0.0
    attempts: list[LLMAttemptRecord] = Field(default_factory=list)


class LLMOutputIssue(BaseModel):
    call_id: str | None
    node: str
    operation: str
    error_code: str = "LLM_OUTPUT_INVALID"


class LLMLedgerReport(BaseModel):
    execution_id: str
    trace_id: str
    run_id: str | None = None
    elapsed_ms: float = 0.0
    logical_calls: int = 0
    attempts: int = 0
    http_attempts: int = 0
    retries: int = 0
    failed_calls: int = 0
    failed_attempts: int = 0
    unknown_usage_attempts: int = 0
    unknown_total_attempts: int = 0
    unattributed_calls: int = 0
    known_tokens: TokenUsage = Field(default_factory=TokenUsage)
    calls: list[LLMCallRecord] = Field(default_factory=list)
    output_issues: list[LLMOutputIssue] = Field(default_factory=list)


class APIErrorBody(BaseModel):
    error_code: ErrorCode
    message: str
    trace_id: str
    details: dict[str, Any] | None = None
    llm_usage: LLMLedgerReport | None = None


class LatencyBreakdown(BaseModel):
    intent_ms: float = 0.0
    routing_ms: float = 0.0
    retrieval_ms: float = 0.0
    rerank_ms: float = 0.0
    tool_ms: float = 0.0
    llm_ms: float = 0.0
    total_ms: float = 0.0
