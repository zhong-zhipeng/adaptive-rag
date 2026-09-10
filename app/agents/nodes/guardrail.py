"""Input guardrail node for injection and scope checks."""

import logging

from app.agents.state import AgentState
from app.core.enums import RetrievalStrategy
from app.core.exceptions import GuardrailError
from app.guardrails.injection import detect_prompt_injection

logger = logging.getLogger(__name__)


async def guardrail_node(state: AgentState) -> dict:
    try:
        detect_prompt_injection(state["user_query"])
    except GuardrailError as exc:
        logger.info("guardrail_blocked", extra={"code": exc.error_code.value})
        return {
            "refused": True,
            "strategy": RetrievalStrategy.REFUSE,
            "final_answer": "请求被安全策略拦截。",
            "error": exc.error_code.value,
        }
    logger.info("guardrail_passed")
    return {}
