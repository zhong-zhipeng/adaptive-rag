"""Build a complete native assistant/tool exchange for one planned batch."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

from app.schemas.agent import AgentPlan, ToolResult


def tool_exchange(plan: AgentPlan | None, results: list[ToolResult]) -> list[dict[str, Any]]:
    if plan is None or not plan.tool_call_messages:
        return []
    messages = deepcopy(plan.tool_call_messages)
    assistant = messages[-1]
    by_id = {result.tool_call_id: result for result in results if result.tool_call_id}
    for call in assistant.get("tool_calls") or []:
        call_id = call["id"]
        result = by_id.get(call_id)
        # Filtered, invalid, unconfirmed or budget-skipped calls must be closed,
        # but must never be reported as successfully executed.
        output = (
            result.model_dump(mode="json")
            if result is not None
            else {
                "success": False,
                "error": "TOOL_NOT_EXECUTED: blocked, invalid, unconfirmed or over execution limit",
            }
        )
        messages.append(
            {
                "role": "tool",
                "tool_call_id": call_id,
                "content": json.dumps(output, ensure_ascii=False),
            }
        )
    return messages
