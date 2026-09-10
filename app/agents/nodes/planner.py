"""Planner that turns intent, skills and complexity into tool plans."""

from __future__ import annotations

import json
import logging
import re

from app.agents.state import AgentState
from app.core.exceptions import LLMOutputError, LLMProviderError
from app.core.ids import new_id
from app.memory.context import CONTEXT_RULES, state_context
from app.observability.llm_ledger import meter_operation, record_output_issue
from app.prompts.planner import PLANNER_SYSTEM, PLANNER_USER
from app.providers.base import LLMProvider
from app.providers.fake import OfflineLLMProvider
from app.schemas.agent import AgentPlan, PlanStep
from app.schemas.chat import ActionProposal
from app.skills.loader import match_skill
from app.tools.permissions import WRITE_RISKS
from app.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

_ORDER_RE = re.compile(r"ORD\d+", re.IGNORECASE)
_ALWAYS_AVAILABLE = ("search_knowledge", "escalate_to_human")


class Planner:
    def __init__(self, llm: LLMProvider, registry: ToolRegistry) -> None:
        self._llm = llm
        self._registry = registry

    @meter_operation("plan_tasks", "plan")
    async def create_plan(self, query: str, intent_label: str, summary: str) -> AgentPlan:
        skill = match_skill(query, intent_label)
        allowed = _allowed_tools(skill, self._registry)
        # 记录 skill 是怎么命中的：触发词优先，其次意图映射；没有则走通用工具集
        hit_trigger = ""
        if skill:
            hit_trigger = next(
                (str(t) for t in skill.get("triggers", []) if str(t) in query), ""
            )
        logger.info(
            "skill_matched",
            extra={
                "skill": skill["name"] if skill else "",
                "match_by": ("触发词" if hit_trigger else ("意图映射" if skill else "无")),
                "trigger": hit_trigger,
                "intent": intent_label,
                "allowed_tools": sorted(allowed) if allowed else [],
                "skill_steps": list(skill.get("steps", [])) if skill else [],
            },
        )
        if isinstance(self._llm, OfflineLLMProvider):
            return (
                skill_to_plan(skill, query, self._registry)
                if skill
                else _knowledge_fallback(query, self._registry)
            )
        try:
            messages = [
                {
                    "role": "system",
                    "content": PLANNER_SYSTEM.format(
                        skill_context=_format_skill(skill),
                    ),
                },
                {
                    "role": "user",
                    "content": PLANNER_USER.format(
                        query=query, intent=intent_label, summary=summary or "无"
                    ),
                },
            ]
            response = await self._llm.generate(
                messages,
                temperature=0.0,
                max_tokens=512,
                tools=self._registry.openai_tools(allowed),
                tool_choice=_tool_choice(query, self._registry, allowed),
            )
            if not response.tool_calls:
                return AgentPlan(steps=[], rationale="no_native_tool_calls")
            ids = [call.id for call in response.tool_calls]
            if len(ids) != len(set(ids)) or len(ids) > 6:
                record_output_issue()
                raise LLMOutputError("invalid native tool-call batch")
            steps = []
            for index, call in enumerate(response.tool_calls, start=1):
                try:
                    arguments = json.loads(call.function.arguments)
                    if not isinstance(arguments, dict):
                        raise ValueError("tool arguments must be an object")
                except (ValueError, TypeError):
                    record_output_issue()
                    continue
                steps.append(
                    PlanStep(
                        step_id=index,
                        goal=call.function.name,
                        tool_name=call.function.name,
                        arguments=arguments,
                        tool_call_id=call.id,
                        needs_retrieval=call.function.name == "search_knowledge",
                    )
                )
            plan = AgentPlan(
                steps=steps,
                rationale="native_tool_calls",
                tool_call_messages=[*messages, response.assistant_message()],
            )
            plan = _sanitize_plan(plan, self._registry, allowed)
            if skill:
                plan.rationale = f"skill:{skill['name']};{plan.rationale}"
            return plan
        except (LLMOutputError, LLMProviderError):
            pass
        if skill:
            return skill_to_plan(skill, query, self._registry)
        return _knowledge_fallback(query, self._registry)


def _allowed_tools(skill: dict | None, registry: ToolRegistry) -> set[str] | None:
    if skill is None:
        return None
    names = set(registry.names())
    allowed = {name for name in skill.get("tools", []) if name in names}
    allowed.update(name for name in _ALWAYS_AVAILABLE if name in names)
    return allowed or None


def _tool_choice(query: str, registry: ToolRegistry, allowed: set[str] | None) -> str | dict:
    # One-shot execution cannot fetch state and then replan. For an explicit
    # write request with a supplied target, ask for that proposal directly;
    # the write tool checks current business state only after human confirmation.
    candidates = [
        tool.name
        for tool in registry.all()
        if tool.risk in WRITE_RISKS
        and (allowed is None or tool.name in allowed)
        and _explicit_write_request(query, tool.name)
    ]
    if len(candidates) == 1 and _ORDER_RE.search(query):
        return {"type": "function", "function": {"name": candidates[0]}}
    return "auto"


def _format_skill(skill: dict | None) -> str:
    if skill is None:
        return "无（通用工具集）"
    steps = "、".join(skill.get("steps") or [])
    tools = ", ".join(skill.get("tools") or [])
    return f"{skill['name']}：{skill.get('description', '')}。步骤：{steps}。工具：{tools}"


def _sanitize_plan(
    plan: AgentPlan,
    registry: ToolRegistry,
    allowed: set[str] | None,
) -> AgentPlan:
    names = set(registry.names())
    if allowed is not None:
        names = names & allowed
    steps = [step for step in plan.steps if not step.tool_name or step.tool_name in names]
    return AgentPlan(
        steps=steps[:6], rationale=plan.rationale, tool_call_messages=plan.tool_call_messages
    )


def skill_to_plan(skill: dict, query: str, registry: ToolRegistry) -> AgentPlan:
    steps: list[PlanStep] = []
    for index, tool_name in enumerate(skill.get("tools", []), start=1):
        if tool_name not in registry.names():
            continue
        steps.append(
            PlanStep(
                step_id=index,
                goal=skill["name"],
                tool_name=tool_name,
                arguments=_tool_arguments(tool_name, query),
                needs_retrieval=tool_name == "search_knowledge",
            )
        )
    if steps:
        return AgentPlan(steps=steps, rationale=f"skill:{skill['name']}")
    return _knowledge_fallback(query, registry)


def _tool_arguments(tool_name: str, query: str) -> dict:
    if tool_name in {"search_knowledge"}:
        return {"query": query[:200]}
    if tool_name in {"search_products"}:
        return {"query": query[:80]}
    if tool_name == "recommend_products":
        return {"query": query[:80]}
    if tool_name in {
        "get_order",
        "get_order_items",
        "track_shipment",
        "cancel_order",
        "create_return_request",
        "create_refund_request",
    }:
        match = _ORDER_RE.search(query)
        if match:
            arguments = {"order_id": match.group(0).upper()}
            if tool_name in {"create_return_request", "create_refund_request"}:
                arguments["reason"] = query[:200]
            return arguments
    return {}


def _knowledge_fallback(query: str, registry: ToolRegistry) -> AgentPlan:
    if "search_knowledge" in registry.names():
        return AgentPlan(
            steps=[
                PlanStep(
                    step_id=1,
                    goal="policy lookup",
                    tool_name="search_knowledge",
                    arguments={"query": query},
                    needs_retrieval=True,
                )
            ],
            rationale="fallback_knowledge",
        )
    return AgentPlan(steps=[], rationale="empty")


async def planner_node(state: AgentState, planner: Planner) -> dict:
    confirmed = state.get("confirmed_action")
    if confirmed is not None:
        return {
            "plan": AgentPlan(
                steps=[
                    PlanStep(
                        step_id=1,
                        goal="confirmed action",
                        tool_name=confirmed.tool_name,
                        arguments=confirmed.arguments,
                        tool_call_id=state.get("confirmed_tool_call_id"),
                    )
                ],
                rationale="confirmed_action",
                tool_call_messages=state.get("confirmed_tool_messages") or [],
            ),
            "pending_action": None,
        }
    intent = state.get("intent")
    context = state_context(state)
    plan = await planner.create_plan(
        state["user_query"],
        intent.label.value if intent else "faq_policy",
        f"{CONTEXT_RULES}\n{context}" if context else "",
    )
    write_steps = [
        step
        for step in plan.steps
        if step.tool_name and planner._registry.get(step.tool_name).risk in WRITE_RISKS
    ]
    if any(
        _explicit_write_request(state["user_query"], step.tool_name or "") for step in write_steps
    ):
        if any(
            not _order_in_current_request(state["user_query"], step.arguments.get("order_id"))
            for step in write_steps
        ):
            return {
                "plan": plan.model_copy(update={"steps": []}),
                "extra": {"missing_order_id": True},
            }
    plan = plan.model_copy(
        update={
            "steps": [
                step
                for step in plan.steps
                if step not in write_steps
                or _explicit_write_request(state["user_query"], step.tool_name or "")
            ]
        }
    )
    pending = None
    for step in plan.steps:
        if not step.tool_name:
            continue
        tool = planner._registry.get(step.tool_name)
        if tool.risk in WRITE_RISKS and not state.get("confirm_action_id"):
            pending = ActionProposal(
                action_id=new_id("act_"),
                tool_name=tool.name,
                arguments=step.arguments,
                risk=tool.risk,
                summary=_action_summary(tool.name, step.arguments),
            )
            break
    logger.info(
        "plan_created",
        extra={
            "steps": [step.tool_name for step in plan.steps if step.tool_name],
            "pending_action": pending.tool_name if pending else "",
            "risk": pending.risk if pending else "",
            "rationale": plan.rationale or "",
        },
    )
    return {"plan": plan, "pending_action": pending}


def _order_in_current_request(query: str, order_id: object) -> bool:
    if not isinstance(order_id, str) or not order_id:
        return False
    return (
        re.search(
            rf"(?<![A-Za-z0-9_-]){re.escape(order_id)}(?![A-Za-z0-9_-])", query, re.IGNORECASE
        )
        is not None
    )


def _explicit_write_request(query: str, tool_name: str) -> bool:
    negative = {
        "cancel_order": ("不要取消", "别取消", "不取消"),
        "create_refund_request": ("不要退款", "别退款", "不退款"),
        "create_return_request": ("不要退货", "别退货", "不退货"),
    }
    if any(cue in query for cue in ("不同意", "不执行", *negative.get(tool_name, ()))):
        return False
    if any(
        cue in query
        for cue in (
            "规则",
            "政策",
            "条件",
            "怎么",
            "能不能",
            "是否",
            "可以吗",
            "能退吗",
            "能取消吗",
        )
    ):
        return False
    if tool_name == "cancel_order":
        return any(cue in query for cue in ("取消", "不想要了"))
    if tool_name == "create_refund_request":
        return any(cue in query for cue in ("申请退款", "帮我退款", "我要退款"))
    if tool_name == "create_return_request":
        return any(cue in query for cue in ("申请退货", "帮我退货", "我要退货", "提交退货"))
    return False


def _action_summary(tool_name: str, arguments: dict) -> str:
    order_id = arguments.get("order_id", "该订单")
    if tool_name == "cancel_order":
        return f"确认后将取消订单 {order_id}。请核对订单号。"
    if tool_name == "create_refund_request":
        return f"确认后将为订单 {order_id} 提交退款申请；提交不代表退款已到账。"
    if tool_name == "create_return_request":
        return f"确认后将为订单 {order_id} 提交退货申请；提交不代表退款已到账。"
    return "确认后将提交该操作。"
