"""Chat orchestration: graph execution, streaming and persistence."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, AsyncIterator
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, cast

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.graph import build_graph
from app.agents.state import AgentState
from app.config.settings import Settings
from app.core.exceptions import AppError, GuardrailError, InvalidRequestError, RateLimitError
from app.core.ids import new_id
from app.core.request_scope import request_session
from app.infra.rate_limit import RateLimiter
from app.observability.llm_ledger import current_report, execution_ledger
from app.observability.metrics import REQUEST_LATENCY, REQUESTS, ROUTING, STAGE_LATENCY, TOKEN_USAGE
from app.providers.base import LLMProvider
from app.repositories.session_repository import SessionRepository
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.reranker import DocumentReranker
from app.schemas.agent import AgentPlan
from app.schemas.chat import ActionProposal, ChatRequest, ChatResponse
from app.schemas.common import LatencyBreakdown, TokenUsage
from app.tools.factory import build_tool_registry
from app.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

_CONFIRM_TEXTS = {"确认", "确认执行", "继续", "y", "yes", "是", "好的"}


@dataclass(frozen=True)
class PendingConfirmation:
    session_id: str
    user_id: str
    action: ActionProposal
    expires_at: float
    tool_call_messages: list[dict[str, Any]] = field(default_factory=list)
    tool_call_id: str | None = None


class ChatService:
    def __init__(
        self,
        *,
        settings: Settings,
        llm: LLMProvider,
        retriever: HybridRetriever,
        reranker: DocumentReranker,
        session_factory: async_sessionmaker[AsyncSession],
        rate_limiter: RateLimiter,
        registry: ToolRegistry | None = None,
    ) -> None:
        self._settings = settings
        self._llm = llm
        self._retriever = retriever
        self._reranker = reranker
        self._session_factory = session_factory
        self._rate_limiter = rate_limiter
        self.registry = registry or build_tool_registry(retriever)
        self._pending_actions: dict[str, PendingConfirmation] = {}
        self._graph = build_graph(
            llm=llm,
            settings=settings,
            retriever=retriever,
            reranker=reranker,
            registry=self.registry,
        )

    def update_llm(self, llm: LLMProvider, settings: Settings) -> None:
        self._llm = llm
        self._settings = settings
        self._graph = build_graph(
            llm=llm,
            settings=settings,
            retriever=self._retriever,
            reranker=self._reranker,
            registry=self.registry,
        )

    async def chat(self, request: ChatRequest, *, trace_id: str) -> ChatResponse:
        with execution_ledger(trace_id=trace_id):
            return await self._chat(request, trace_id=trace_id)

    async def _chat(self, request: ChatRequest, *, trace_id: str) -> ChatResponse:
        await self._enforce_rate_limit(request.user_id)
        started = time.perf_counter()
        session_id = request.session_id or new_id("sess_")
        async with request_session(self._session_factory) as db:
            state = await self._initial_state(db, request, session_id, trace_id)
            result = await self._invoke(state)
            response = self._to_response(result, session_id=session_id, trace_id=trace_id)
            await self._persist(db, request, response, summary=result.get("summary") or "")
            await db.commit()
        self._remember_pending(request, response, plan=result.get("plan"))
        self._observe(response, started)
        return response

    async def stream(self, request: ChatRequest, *, trace_id: str) -> AsyncIterator[dict]:
        with execution_ledger(trace_id=trace_id):
            stream = self._stream(request, trace_id=trace_id)
            try:
                async for event in stream:
                    yield event
            finally:
                await stream.aclose()

    async def _stream(self, request: ChatRequest, *, trace_id: str) -> AsyncGenerator[dict, None]:
        """SSE: report progress, then send only the validated user-facing answer."""
        await self._enforce_rate_limit(request.user_id)
        started = time.perf_counter()
        session_id = request.session_id or new_id("sess_")
        async with request_session(self._session_factory) as db:
            state = await self._initial_state(db, request, session_id, trace_id)
            yield {"event": "started", "trace_id": trace_id}
            queue: asyncio.Queue[dict | None] = asyncio.Queue()
            holder: dict = {"merged": dict(state), "guardrail": None, "error": None}

            async def _run_graph() -> None:
                try:
                    async for update in self._graph.astream(state, stream_mode="updates"):
                        for node, payload in update.items():
                            if isinstance(payload, dict):
                                holder["merged"].update(payload)
                            event: dict = {"event": "node", "node": node}
                            if isinstance(payload, dict) and payload.get("intent"):
                                event["intent"] = payload["intent"].label.value
                            if isinstance(payload, dict) and payload.get("strategy"):
                                event["strategy"] = payload["strategy"].value
                            await queue.put(event)
                except GuardrailError as exc:
                    holder["guardrail"] = exc
                except Exception as exc:  # graph failures surface after the queue drains
                    holder["error"] = exc
                finally:
                    await queue.put(None)

            task = asyncio.create_task(_run_graph())
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    yield item
                await task
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

            if holder["guardrail"] is not None:
                exc = holder["guardrail"]
                await db.commit()
                yield {
                    "event": "answer",
                    "data": ChatResponse(
                        answer=exc.message,
                        session_id=session_id,
                        trace_id=trace_id,
                        refused=True,
                        error_code=exc.error_code.value,
                        llm_usage=current_report(),
                    ).model_dump(mode="json"),
                }
                yield {"event": "done", "trace_id": trace_id}
                return
            if holder["error"] is not None:
                raise holder["error"]
            merged: AgentState = holder["merged"]
            response = self._to_response(merged, session_id=session_id, trace_id=trace_id)
            await self._persist(db, request, response, summary=merged.get("summary") or "")
            await db.commit()
        self._remember_pending(request, response, plan=merged.get("plan"))
        self._observe(response, started)
        # Never stream the LLM's JSON envelope or an answer that may still be
        # replaced by the faithfulness check. Only the final answer is public.
        for index in range(0, len(response.answer), 48):
            yield {"event": "token", "text": response.answer[index : index + 48]}
        yield {"event": "answer", "data": response.model_dump(mode="json")}
        yield {"event": "done", "trace_id": trace_id}

    async def _enforce_rate_limit(self, user_id: str) -> None:
        allowed = await self._rate_limiter.allow(f"user:{user_id}")
        if not allowed:
            raise RateLimitError()

    async def _initial_state(
        self,
        db: AsyncSession,
        request: ChatRequest,
        session_id: str,
        trace_id: str,
    ) -> AgentState:
        confirmed_action = self._resolve_confirmation(request, session_id)
        pending = (
            self._pending_actions.get(request.confirm_action_id)
            if confirmed_action and request.confirm_action_id
            else None
        )
        sessions = SessionRepository(db)
        session = await sessions.get_or_create(session_id, request.user_id)
        history = await sessions.recent_messages(session_id)
        logger.info(
            "chat_started",
            extra={
                "query": request.message,
                "user_id": request.user_id,
                "session_id": session_id,
                "history_turns": len(history) // 2,
                "confirm_action_id": request.confirm_action_id or "",
            },
        )
        return {
            "trace_id": trace_id,
            "session_id": session_id,
            "user_id": request.user_id,
            "user_query": request.message,
            "messages": history,
            "summary": session.summary or "",
            "retrieved_chunks": [],
            "tool_results": [],
            "citations": [],
            "refused": False,
            "step_count": 0,
            "token_usage": TokenUsage(),
            "latency": LatencyBreakdown(),
            "confirm_action_id": request.confirm_action_id,
            "confirmed_action": confirmed_action,
            "confirmed_tool_call_id": pending.tool_call_id if pending else None,
            "confirmed_tool_messages": deepcopy(pending.tool_call_messages) if pending else [],
            "idempotency_key": request.idempotency_key,
        }

    def _resolve_confirmation(self, request: ChatRequest, session_id: str) -> ActionProposal | None:
        now = time.monotonic()
        if request.confirm_action_id:
            # 前端带回了明确的 action_id：按 id 取待确认动作并校验归属/过期
            pending = self._pending_actions.get(request.confirm_action_id)
            if (
                pending is None
                or pending.expires_at < now
                or pending.session_id != session_id
                or pending.user_id != request.user_id
            ):
                raise InvalidRequestError("待确认操作不存在或已过期，请重新发起。")
            chosen = pending
        else:
            # 没有 action_id：用户用「确认」等文本确认，取该会话最新的一条待确认动作
            text = request.message.strip().lower()
            if text not in _CONFIRM_TEXTS:
                return None
            candidates = [
                value
                for value in self._pending_actions.values()
                if value.session_id == session_id
                and value.user_id == request.user_id
                and value.expires_at > now
            ]
            if not candidates:
                return None
            chosen = max(candidates, key=lambda value: value.expires_at)
            request.confirm_action_id = chosen.action.action_id
        logger.info(
            "confirmation_resolved",
            extra={
                "action_id": chosen.action.action_id,
                "tool": chosen.action.tool_name,
                "risk": chosen.action.risk,
            },
        )
        return chosen.action

    def _remember_pending(
        self, request: ChatRequest, response: ChatResponse, *, plan: AgentPlan | None = None
    ) -> None:
        now = time.monotonic()
        self._pending_actions = {
            key: value for key, value in self._pending_actions.items() if value.expires_at > now
        }
        action = response.pending_action
        if action is not None:
            logger.info(
                "confirmation_required",
                extra={
                    "action_id": action.action_id,
                    "tool": action.tool_name,
                    "risk": action.risk,
                },
            )
            self._pending_actions[action.action_id] = PendingConfirmation(
                session_id=response.session_id,
                user_id=request.user_id,
                action=action,
                expires_at=now + 15 * 60,
                tool_call_messages=deepcopy(plan.tool_call_messages) if plan else [],
                tool_call_id=next(
                    (
                        step.tool_call_id
                        for step in plan.steps
                        if step.tool_name == action.tool_name and step.arguments == action.arguments
                    ),
                    None,
                )
                if plan
                else None,
            )

    async def _invoke(self, state: AgentState) -> AgentState:
        try:
            # LangGraph widens the state to dict[str, Any]; the graph contract is AgentState.
            return cast(AgentState, await self._graph.ainvoke(state))
        except GuardrailError as exc:
            return {
                **state,
                "final_answer": exc.message,
                "refused": True,
                "error": exc.error_code.value,
            }
        except AppError:
            raise

    async def _persist(
        self,
        db: AsyncSession,
        request: ChatRequest,
        response: ChatResponse,
        *,
        summary: str = "",
    ) -> None:
        sessions = SessionRepository(db)
        await sessions.append_message(response.session_id, "user", request.message)
        await sessions.append_message(response.session_id, "assistant", response.answer)
        if summary:
            await sessions.save_summary(response.session_id, summary)

    def _to_response(
        self,
        result: AgentState,
        *,
        session_id: str,
        trace_id: str,
    ) -> ChatResponse:
        answer = result.get("final_answer") or "暂时无法回答，请稍后重试。"
        strategy = result.get("strategy")
        intent = result.get("intent")
        report = current_report()
        return ChatResponse(
            answer=answer,
            session_id=session_id,
            trace_id=trace_id,
            intent=intent.label if intent else None,
            complexity=result.get("query_complexity"),
            strategy=strategy,
            citations=result.get("citations") or [],
            pending_action=result.get("pending_action"),
            refused=bool(result.get("refused")),
            error_code=result.get("error"),
            token_usage=report.known_tokens
            if report is not None
            else (result.get("token_usage") or TokenUsage()),
            llm_usage=report,
            latency=result.get("latency") or LatencyBreakdown(),
        )

    def _observe(self, response: ChatResponse, started: float) -> None:
        total_ms = (time.perf_counter() - started) * 1000
        response.latency.total_ms = total_ms
        REQUESTS.labels(
            strategy=(response.strategy.value if response.strategy else "unknown"),
            intent=(response.intent.value if response.intent else "unknown"),
            status="ok" if not response.refused else "refused",
        ).inc()
        if response.strategy:
            ROUTING.labels(strategy=response.strategy.value).inc()
        REQUEST_LATENCY.observe(total_ms / 1000)
        STAGE_LATENCY.labels(stage="intent").observe(response.latency.intent_ms / 1000)
        STAGE_LATENCY.labels(stage="retrieval").observe(response.latency.retrieval_ms / 1000)
        STAGE_LATENCY.labels(stage="llm").observe(response.latency.llm_ms / 1000)
        TOKEN_USAGE.labels(kind="total").inc(response.token_usage.total_tokens)
        logger.info(
            "chat_completed",
            extra={
                "trace_id": response.trace_id,
                "strategy": response.strategy.value if response.strategy else None,
                "intent": response.intent.value if response.intent else None,
                "latency_ms": round(total_ms, 1),
                "answer": response.answer,
            },
        )
