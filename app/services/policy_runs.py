"""Recover policy retrieval runs without replaying any business tools."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import cast

from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph

from app.agents.graph import build_graph
from app.agents.state import AgentState
from app.config.settings import Settings
from app.core.error_codes import ErrorCode
from app.core.exceptions import AppError, InvalidRequestError, RateLimitError
from app.core.ids import new_id
from app.infra.policy_checkpoints import PolicyCheckpoints
from app.infra.rate_limit import RateLimiter
from app.observability.llm_ledger import ExecutionLedger, current_report, execution_ledger
from app.schemas.chat import ChatResponse
from app.schemas.common import LatencyBreakdown, LLMLedgerReport, TokenUsage
from app.schemas.policy_run import PolicyRunRequest, PolicyRunResponse

logger = logging.getLogger(__name__)


class PolicyRunService:
    def __init__(
        self,
        graph: CompiledStateGraph,
        store: PolicyCheckpoints,
        rate_limiter: RateLimiter,
        *,
        timeout_seconds: float,
    ) -> None:
        self._graph = graph
        self._store = store
        self._rate_limiter = rate_limiter
        self._timeout = timeout_seconds
        self._active: set[str] = set()
        self._tasks: set[asyncio.Task] = set()
        self._ledgers: dict[str, ExecutionLedger] = {}

    @classmethod
    async def create(cls, *, settings: Settings, rate_limiter: RateLimiter, **graph_dependencies):
        store = await PolicyCheckpoints.open(settings.policy_checkpoint_path)
        try:
            graph = build_graph(
                settings=settings, checkpointer=store.saver, policy_only=True, **graph_dependencies
            )
            return cls(
                graph, store, rate_limiter, timeout_seconds=settings.policy_run_timeout_seconds
            )
        except BaseException:
            await store.aclose()
            raise

    async def aclose(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self._store.aclose()

    @staticmethod
    def _config(run_id: str) -> RunnableConfig:
        # One task per thread; reusing a conversation ID would merge unrelated questions.
        return {"configurable": {"thread_id": run_id}}

    async def _limit(self, user_id: str) -> None:
        if not await self._rate_limiter.allow(f"user:{user_id}"):
            raise RateLimitError()

    async def _prepare(self, request: PolicyRunRequest, *, trace_id: str) -> tuple[str, AgentState]:
        await self._limit(request.user_id)
        run_id, session_id = new_id("run_"), new_id("sess_")
        await self._store.create(run_id, request.user_id, session_id, request.message)
        state: AgentState = {
            "trace_id": trace_id,
            "session_id": session_id,
            "user_id": request.user_id,
            "user_query": request.message,
            "messages": [],
            "summary": "",
            "retrieved_chunks": [],
            "tool_results": [],
            "citations": [],
            "refused": False,
            "step_count": 0,
            "token_usage": TokenUsage(),
            "latency": LatencyBreakdown(),
        }
        return run_id, state

    async def start(self, request: PolicyRunRequest, *, trace_id: str) -> PolicyRunResponse:
        """Await a complete attempt; also used by the isolated recovery experiment."""
        run_id, state = await self._prepare(request, trace_id=trace_id)
        return await self._execute(run_id, request.user_id, trace_id=trace_id, initial=state)

    async def submit(self, request: PolicyRunRequest, *, trace_id: str) -> PolicyRunResponse:
        """Return the durable task ID without waiting for model calls to complete."""
        run_id, state = await self._prepare(request, trace_id=trace_id)
        task = asyncio.create_task(
            self._execute(run_id, request.user_id, trace_id=trace_id, initial=state)
        )
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return await self.status(run_id, request.user_id)

    def _task_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("policy_background_task_failed")

    async def status(self, run_id: str, user_id: str) -> PolicyRunResponse:
        row = await self._store.get(run_id, user_id)
        snapshot = await self._graph.aget_state(self._config(run_id))
        values = snapshot.values or {}
        checkpoint_id = snapshot.config.get("configurable", {}).get("checkpoint_id")
        live = self._ledgers.get(run_id)
        saved = row.get("last_ledger_json")
        report = (
            live.report()
            if live
            else (LLMLedgerReport.model_validate_json(saved) if saved else None)
        )
        return PolicyRunResponse(
            run_id=run_id,
            session_id=row["session_id"],
            status=row["status"],
            resumable=(row["status"] in {"failed", "interrupted"} and bool(checkpoint_id)),
            checkpoint_id=checkpoint_id,
            next_nodes=list(snapshot.next),
            retrieved_count=len(values.get("retrieved_chunks") or []),
            error_code=row["error_code"],
            result=ChatResponse.model_validate_json(row["result_json"])
            if row["result_json"]
            else None,
            llm_usage=report,
        )

    async def resume(self, run_id: str, user_id: str, *, trace_id: str) -> PolicyRunResponse:
        status = await self.status(run_id, user_id)
        if status.status == "completed":
            return status
        if run_id in self._active or status.status == "running":
            raise AppError("任务正在执行", error_code=ErrorCode.INVALID_REQUEST, http_status=409)
        if not status.resumable:
            raise InvalidRequestError("该任务没有可恢复检查点，或不是可恢复的政策任务。")
        await self._limit(user_id)
        # Claim before the first await in _execute, so concurrent resumes cannot both enter.
        if run_id in self._active:
            raise AppError("任务正在执行", error_code=ErrorCode.INVALID_REQUEST, http_status=409)
        return await self._execute(run_id, user_id, trace_id=trace_id, initial=None)

    async def _execute(
        self,
        run_id: str,
        user_id: str,
        *,
        trace_id: str,
        initial: AgentState | None,
    ) -> PolicyRunResponse:
        if run_id in self._active:
            raise AppError("任务正在执行", error_code=ErrorCode.INVALID_REQUEST, http_status=409)
        self._active.add(run_id)
        with execution_ledger(trace_id=trace_id, run_id=run_id) as ledger:
            self._ledgers[run_id] = ledger
            try:
                return await self._execute_once(
                    run_id,
                    user_id,
                    trace_id=trace_id,
                    initial=initial,
                )
            finally:
                ledger.finish()
                try:
                    await asyncio.shield(
                        self._store.save_ledger(run_id, ledger.report().model_dump_json())
                    )
                finally:
                    self._ledgers.pop(run_id, None)
                    self._active.discard(run_id)

    async def _execute_once(
        self,
        run_id: str,
        user_id: str,
        *,
        trace_id: str,
        initial: AgentState | None,
    ) -> PolicyRunResponse:
        started = time.perf_counter()
        try:
            await self._store.update(run_id, "running")
            # None resumes the pending graph tasks. Rebuilding initial state would erase evidence.
            result = cast(
                AgentState,
                await asyncio.wait_for(
                    self._graph.ainvoke(initial, self._config(run_id)), timeout=self._timeout
                ),
            )
            latency = result.get("latency") or LatencyBreakdown()
            latency.total_ms = (time.perf_counter() - started) * 1000
            intent = result.get("intent")
            report = current_report()
            response = ChatResponse(
                answer=result.get("final_answer") or "暂时无法回答，请稍后重试。",
                session_id=result["session_id"],
                trace_id=trace_id,
                intent=intent.label if intent else None,
                complexity=result.get("query_complexity"),
                strategy=result.get("strategy"),
                citations=result.get("citations") or [],
                refused=bool(result.get("refused")),
                error_code=result.get("error"),
                token_usage=report.known_tokens if report else TokenUsage(),
                llm_usage=report,
                latency=latency,
            )
            await self._store.update(run_id, "completed", result_json=response.model_dump_json())
        except asyncio.CancelledError:
            await asyncio.shield(self._store.update(run_id, "interrupted"))
            raise
        except InvalidRequestError:
            await self._store.update(run_id, "rejected", error_code="POLICY_ONLY")
        except Exception as exc:
            code = exc.error_code.value if isinstance(exc, AppError) else "POLICY_RUN_FAILED"
            if isinstance(exc, TimeoutError):
                code = "POLICY_RUN_TIMEOUT"
            await self._store.update(run_id, "failed", error_code=code)
            # Never expose raw provider errors or checkpoint contents to clients/logs.
            logger.warning("policy_run_failed run_id=%s error_code=%s", run_id, code)
        return await self.status(run_id, user_id)
