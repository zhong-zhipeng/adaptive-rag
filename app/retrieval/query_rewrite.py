"""Query rewriting for multi-hop and ambiguous queries."""

from __future__ import annotations

import logging

from app.core.exceptions import LLMOutputError, LLMProviderError
from app.memory.context import contextual_question
from app.observability.llm_ledger import meter_operation
from app.prompts.query_rewrite import REWRITE_SYSTEM, REWRITE_USER
from app.providers.base import LLMProvider
from app.providers.fake import OfflineLLMProvider
from app.providers.json_parser import extract_json_object

logger = logging.getLogger(__name__)


class QueryRewriter:
    def __init__(self, llm: LLMProvider) -> None:
        self._llm = llm

    @meter_operation("retrieve_docs", "rewrite")
    async def rewrite(
        self, query: str, *, missing_aspect: str = "", context: str = ""
    ) -> list[str]:
        result: list[str]
        if isinstance(self._llm, OfflineLLMProvider):
            result = [query]
        else:
            try:
                response = await self._llm.generate(
                    [
                        {"role": "system", "content": REWRITE_SYSTEM},
                        {
                            "role": "user",
                            "content": REWRITE_USER.format(
                                query=contextual_question(query, context),
                                missing_aspect=missing_aspect or "none",
                            ),
                        },
                    ],
                    temperature=0.0,
                    max_tokens=256,
                    response_format={"type": "json_object"},
                )
                payload = extract_json_object(response.content)
                queries = payload.get("queries") or []
                cleaned = [str(item).strip() for item in queries if str(item).strip()]
                result = cleaned[:3] or [query]
            except (LLMProviderError, LLMOutputError):
                result = [query]
        logger.info(
            "queries_rewritten",
            extra={
                "original_query": query,
                "contextual_question": contextual_question(query, context),
                "missing_aspect": missing_aspect,
                "queries": result,
                "count": len(result),
            },
        )
        return result
