"""Explicit, opt-in API for recoverable policy questions."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.chat import ChatResponse
from app.schemas.common import LLMLedgerReport

RunStatus = Literal["running", "failed", "interrupted", "completed", "rejected"]


class PolicyRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4000)
    user_id: str = Field(default="anonymous", min_length=1, max_length=64)


class PolicyResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Resuming accepts neither a replacement question nor arbitrary graph state.
    user_id: str = Field(min_length=1, max_length=64)


class PolicyRunResponse(BaseModel):
    run_id: str
    session_id: str
    status: RunStatus
    resumable: bool = False
    checkpoint_id: str | None = None
    next_nodes: list[str] = Field(default_factory=list)
    retrieved_count: int = 0
    error_code: str | None = None
    result: ChatResponse | None = None
    llm_usage: LLMLedgerReport | None = None
