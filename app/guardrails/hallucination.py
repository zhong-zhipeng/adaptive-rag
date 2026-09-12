"""Faithfulness scoring against retrieved evidence."""

from __future__ import annotations

import logging

from pydantic import BaseModel, Field

from app.core.exceptions import LLMOutputError, LLMProviderError
from app.observability.llm_ledger import meter_operation
from app.prompts.faithfulness import FAITHFULNESS_SYSTEM, FAITHFULNESS_USER
from app.providers.base import LLMProvider
from app.providers.json_parser import parse_model
from app.schemas.retrieval import RetrievedChunk

logger = logging.getLogger(__name__)


class FaithfulnessResult(BaseModel):
    supported: bool
    hallucinated_spans: list[str] = Field(default_factory=list)
    rationale: str = ""


class FaithfulnessChecker:
    def __init__(self, llm: LLMProvider) -> None:
        self._llm = llm

    @meter_operation("check_faithfulness", "judge")
    async def check(
        self,
        *,
        query: str,
        answer: str,
        chunks: list[RetrievedChunk],
        tool_results_text: str,
    ) -> FaithfulnessResult:
        evidence = "\n".join(f"[{c.chunk_id}] {c.content}" for c in chunks[:8]) or "(none)"
        try:
            response = await self._llm.generate(
                [
                    {"role": "system", "content": FAITHFULNESS_SYSTEM},
                    {
                        "role": "user",
                        "content": FAITHFULNESS_USER.format(
                            query=query,
                            answer=answer,
                            evidence=evidence,
                            tool_results=tool_results_text or "(none)",
                        ),
                    },
                ],
                temperature=0.0,
                max_tokens=256,
                response_format={"type": "json_object"},
            )
            result = parse_model(response.content, FaithfulnessResult)
        except (LLMProviderError, LLMOutputError):
            result = FaithfulnessResult(supported=False, rationale="checker_unavailable")
        logger.info(
            "faithfulness_result",
            extra={
                "supported": result.supported,
                "rationale": result.rationale[:160],
                "spans": "、".join(result.hallucinated_spans[:3]),
            },
        )
        return result
