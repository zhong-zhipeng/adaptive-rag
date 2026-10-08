"""Opt-in native tool-call smoke test with an isolated synthetic order.

Run: python -m eval.native_tool_calling --live
Calls the configured chat model, never the user's business database or payment APIs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from pydantic import SecretStr
from sqlalchemy import func, select

from app.config.settings import Settings, get_settings
from app.infra.rate_limit import InMemoryRateLimiter
from app.providers.base import LLMResponse
from app.providers.deepseek import DeepSeekProvider
from app.repositories.db import create_engine, create_session_factory, init_schema
from app.repositories.models import AuditLogRow, OrderRow
from app.schemas.chat import ChatRequest
from app.services.chat_service import ChatService
from app.services.container import build_retrieval


class ObservedProvider(DeepSeekProvider):
    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.native_batches: list[list[str]] = []
        self.roundtrips = 0

    async def generate(self, messages: list[dict[str, Any]], **kwargs: Any) -> LLMResponse:
        calls = [
            c["id"] for m in messages if m["role"] == "assistant" for c in m.get("tool_calls", [])
        ]
        replies = [m["tool_call_id"] for m in messages if m["role"] == "tool"]
        if calls or replies:
            if calls != replies:
                raise AssertionError("Tool-result IDs do not match the original assistant calls")
            self.roundtrips += 1
        response = await super().generate(messages, **kwargs)
        if kwargs.get("tools") is not None and response.tool_calls:
            self.native_batches.append([call.function.name for call in response.tool_calls])
        return response


async def run_live() -> dict:
    configured = get_settings()
    if not configured.llm_configured:
        raise SystemExit("Live check skipped: no chat model credential configured.")
    with TemporaryDirectory(prefix="native-tool-smoke-") as directory:
        root = Path(directory)
        knowledge = root / "knowledge"
        knowledge.mkdir()
        (knowledge / "faq.md").write_text(
            "# 演示政策\n\n未发货订单可以申请取消，操作须由本人确认；演示不涉及实际支付退款。\n",
            encoding="utf-8",
        )
        settings = Settings(  # type: ignore[call-arg]  # BaseSettings supports _env_file at runtime.
            _env_file=None,
            app_env="testing",
            deepseek_api_key=configured.deepseek_api_key,
            deepseek_base_url=configured.deepseek_base_url,
            deepseek_model=configured.deepseek_model,
            embedding_api_key=SecretStr(""),
            database_url=f"sqlite+aiosqlite:///{(root/'business.sqlite3').as_posix()}",
            knowledge_dir=str(knowledge),
            redis_url="",
            qdrant_url="",
            local_embedding_enabled=False,
            cross_encoder_enabled=False,
            unstructured_enabled=False,
            policy_checkpoint_enabled=False,
        )
        engine = create_engine(settings)
        llm = ObservedProvider(settings)
        try:
            await init_schema(engine)
            factory = create_session_factory(engine)
            async with factory() as db:
                db.add(
                    OrderRow(
                        order_id="ORD77001",
                        user_id="synthetic-user",
                        status="paid",
                        total_cents=100,
                    )
                )
                await db.commit()
            retriever, reranker, _ = await build_retrieval(settings, None)
            service = ChatService(
                settings=settings,
                llm=llm,
                retriever=retriever,
                reranker=reranker,
                session_factory=factory,
                rate_limiter=InMemoryRateLimiter(limit=100),
            )
            first = await service.chat(
                ChatRequest(message="查订单 ORD77001 的状态", user_id="synthetic-user"),
                trace_id="native-read",
            )
            proposal = await service.chat(
                ChatRequest(
                    message="取消订单 ORD77001",
                    user_id="synthetic-user",
                    session_id=first.session_id,
                ),
                trace_id="native-proposal",
            )
            async with factory() as db:
                row = await db.get(OrderRow, "ORD77001")
                assert row is not None
                before = row.status
            batches_before_confirm = len(llm.native_batches)
            confirmed = None
            if proposal.pending_action:
                confirmed = await service.chat(
                    ChatRequest(
                        message="确认执行",
                        user_id="synthetic-user",
                        session_id=first.session_id,
                        confirm_action_id=proposal.pending_action.action_id,
                    ),
                    trace_id="native-confirm",
                )
            async with factory() as db:
                row = await db.get(OrderRow, "ORD77001")
                assert row is not None
                after = row.status
                audits = await db.scalar(
                    select(func.count())
                    .select_from(AuditLogRow)
                    .where(AuditLogRow.action == "cancel_order")
                )
            checks = {
                "native_tool_selection_observed": any(
                    "get_order" in batch for batch in llm.native_batches
                ),
                "native_write_proposal_observed": any(
                    "cancel_order" in batch for batch in llm.native_batches
                ),
                "no_write_before_confirmation": before == "paid",
                "confirmed_order_cancelled_once": after == "cancelled" and audits == 1,
                "confirmation_did_not_replan": len(llm.native_batches) == batches_before_confirm,
                "paired_native_result_messages": llm.roundtrips >= 2,
            }
            return {
                "kind": "live-native-tool-calling-with-isolated-order",
                "passed": all(checks.values()),
                "checks": checks,
                "native_batches": llm.native_batches,
                "cases": [
                    {
                        "answer": r.answer,
                        "logical_calls": r.llm_usage.logical_calls if r.llm_usage else None,
                    }
                    for r in [first, proposal, confirmed]
                    if r is not None
                ],
                "limits": "Synthetic local SQL order only; no real payment, concurrency or general quality claim.",
            }
        finally:
            await llm.aclose()
            await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    if not parser.parse_args().live:
        parser.error("Pass --live explicitly; deterministic coverage is in the test suite.")
    report = asyncio.run(run_live())
    print(json.dumps(report, ensure_ascii=True, indent=2))
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
