import asyncio
import json

import httpx
import pytest
from pydantic import SecretStr

from app.config.settings import Settings
from app.infra.policy_checkpoints import PolicyCheckpoints
from app.infra.rate_limit import InMemoryRateLimiter
from app.memory.summarizer import ConversationSummarizer
from app.observability.llm_ledger import current_report, execution_ledger
from app.providers.base import LLMResponse, NativeToolCall
from app.providers.deepseek import DeepSeekProvider
from app.providers.fake import FakeLLMProvider, OfflineLLMProvider
from app.schemas.chat import ChatRequest
from app.schemas.common import TokenUsage
from app.schemas.policy_run import PolicyRunRequest
from app.services.chat_service import ChatService
from app.services.container import build_infrastructure, build_retrieval
from app.services.policy_runs import PolicyRunService
from app.tools.factory import build_tool_registry

QUERY = "七天无理由退货需要满足什么条件？"
ANSWER = {"answer": "请按照退货政策核对商品状态和申请期限。", "citation_chunk_ids": []}
JUDGE = {"supported": True}


def intent(label="faq_policy"):
    return {"label": label, "confidence": 0.9, "prompt_version": "test"}


def route(strategy="single"):
    return {
        "strategy": strategy,
        "complexity": {
            "single": "single_hop",
            "multi": "multi_hop",
            "agent": "tool_required",
        }[strategy],
        "confidence": 0.9,
    }


class ScriptedFake(FakeLLMProvider):
    """Deterministic responses use the actual instrumented fake provider boundary."""

    def __init__(self, replies, totals):
        super().__init__()
        self.replies, self.totals = replies, totals

    def _reply(self, messages):
        index = len(self.calls)
        self.calls.append(messages)
        reply = self.replies[index]
        if isinstance(reply, Exception):
            raise reply
        total = self.totals[index]
        if isinstance(reply, LLMResponse):
            reply.usage = TokenUsage(
                prompt_tokens=total - 1, completion_tokens=1, total_tokens=total
            )
            return reply
        return LLMResponse(
            content=json.dumps(reply),
            model="scripted-fake",
            usage=TokenUsage(prompt_tokens=total - 1, completion_tokens=1, total_tokens=total),
        )


@pytest.fixture
async def accounting_runtime(tmp_path):
    settings = Settings(
        _env_file=None,
        app_env="testing",
        deepseek_api_key="",
        embedding_api_key="",
        database_url=f"sqlite+aiosqlite:///{(tmp_path/'business.sqlite3').as_posix()}",
        redis_url="",
        qdrant_url="",
        local_embedding_enabled=False,
        cross_encoder_enabled=False,
        unstructured_enabled=False,
        policy_checkpoint_path=str(tmp_path / "checkpoints.sqlite3"),
    )
    engine, factory, redis = await build_infrastructure(settings)
    retriever, reranker, _ = await build_retrieval(settings, redis)
    registry = build_tool_registry(retriever)
    services = []

    def chat(fake):
        return ChatService(
            settings=settings,
            llm=fake,
            retriever=retriever,
            reranker=reranker,
            session_factory=factory,
            rate_limiter=InMemoryRateLimiter(limit=100),
            registry=registry,
        )

    async def policy(fake):
        service = await PolicyRunService.create(
            settings=settings,
            llm=fake,
            retriever=retriever,
            reranker=reranker,
            rate_limiter=InMemoryRateLimiter(limit=100),
            registry=registry,
        )
        services.append(service)
        return service

    yield chat, policy, settings
    for service in services:
        await service.aclose()
    await engine.dispose()


def single_replies():
    return [intent(), route(), {"queries": [QUERY]}, ANSWER, JUDGE]


async def test_single_response_counts_all_five_operations_once(accounting_runtime):
    make_chat, _, _ = accounting_runtime
    fake = ScriptedFake(single_replies(), [11, 17, 23, 31, 41])
    result = await make_chat(fake).chat(ChatRequest(message=QUERY), trace_id="single")
    assert len(fake.calls) == result.llm_usage.logical_calls == 5
    assert [c.operation for c in result.llm_usage.calls] == [
        "classify",
        "route",
        "rewrite",
        "generate",
        "judge",
    ]
    assert result.llm_usage.known_tokens.total_tokens == result.token_usage.total_tokens == 123
    assert result.llm_usage.unknown_usage_attempts == 0
    assert result.llm_usage.unattributed_calls == 0
    assert current_report() is None


async def test_multi_separates_rewrite_and_grade_in_two_hops(accounting_runtime):
    make_chat, _, _ = accounting_runtime
    replies = [
        intent(),
        route("multi"),
        {"queries": [QUERY]},
        {"relevant": True, "sufficient": False, "missing_aspect": "运费"},
        {"queries": [QUERY]},
        {"relevant": True, "sufficient": True},
        ANSWER,
        JUDGE,
    ]
    fake = ScriptedFake(replies, list(range(1, 9)))
    result = await make_chat(fake).chat(ChatRequest(message=QUERY), trace_id="multi")
    report = result.llm_usage
    assert report.logical_calls == 8
    assert result.token_usage.total_tokens == 36
    retrieval = [c for c in report.calls if c.node == "retrieve_docs"]
    assert [c.operation for c in retrieval] == ["rewrite", "grade", "rewrite", "grade"]
    assert [c.attempts[0].usage.total_tokens for c in retrieval] == [3, 4, 5, 6]


async def test_answer_correction_and_rejudging_are_separate(accounting_runtime):
    make_chat, _, _ = accounting_runtime
    replies = single_replies()[:-1] + [
        {"supported": False, "rationale": "synthetic correction"},
        ANSWER,
        JUDGE,
    ]
    fake = ScriptedFake(replies, [11, 17, 23, 31, 41, 43, 47])
    result = await make_chat(fake).chat(ChatRequest(message=QUERY), trace_id="correct")
    assert result.llm_usage.logical_calls == 7
    assert [c.operation for c in result.llm_usage.calls][-3:] == ["judge", "correct", "judge"]
    assert result.token_usage.total_tokens == 213


async def test_planning_is_counted_in_agent_path(accounting_runtime):
    make_chat, _, _ = accounting_runtime
    replies = [
        intent("order_inquiry"),
        route("agent"),
        LLMResponse(
            content="",
            tool_calls=[
                NativeToolCall.model_validate(
                    {
                        "id": "native-order",
                        "type": "function",
                        "function": {
                            "name": "get_order",
                            "arguments": json.dumps({"order_id": "ORD10003"}),
                        },
                    }
                )
            ],
        ),
        ANSWER,
        JUDGE,
    ]
    fake = ScriptedFake(replies, [11, 17, 23, 31, 41])
    result = await make_chat(fake).chat(ChatRequest(message="查询订单 ORD10003"), trace_id="plan")
    assert [c.operation for c in result.llm_usage.calls] == [
        "classify",
        "route",
        "plan",
        "generate",
        "judge",
    ]
    assert result.token_usage.total_tokens == 123


async def test_sse_final_response_has_complete_accounting(accounting_runtime):
    make_chat, _, _ = accounting_runtime
    fake = ScriptedFake(single_replies(), [11, 17, 23, 31, 41])
    events = [e async for e in make_chat(fake).stream(ChatRequest(message=QUERY), trace_id="sse")]
    final = next(e["data"] for e in events if e["event"] == "answer")
    assert final["llm_usage"]["logical_calls"] == 5
    assert final["token_usage"]["total_tokens"] == 123
    assert "".join(e["text"] for e in events if e["event"] == "token") == final["answer"]
    assert current_report() is None


async def test_sse_closed_early_does_not_leave_ledger_bound(accounting_runtime):
    make_chat, _, _ = accounting_runtime
    service = make_chat(OfflineLLMProvider())
    stream = service.stream(ChatRequest(message="你好"), trace_id="close")
    assert (await anext(stream))["event"] == "started"
    await stream.aclose()
    assert current_report() is None
    result = await service.chat(ChatRequest(message="你好"), trace_id="next")
    assert result.llm_usage.logical_calls == 0


async def test_summarization_operation_is_counted():
    fake = ScriptedFake([{"summary": "synthetic summary"}], [17])
    with execution_ledger(trace_id="summary") as ledger:
        await ConversationSummarizer(fake).summarize([])
    assert ledger.report().calls[0].operation == "summarize"
    assert ledger.report().known_tokens.total_tokens == 17


async def test_policy_resume_counts_only_new_calls_and_persists_last_execution(accounting_runtime):
    _, make_policy, _ = accounting_runtime
    fake = ScriptedFake(
        single_replies()[:-1] + [RuntimeError("injected judge failure")], [11, 17, 23, 31, 41]
    )
    first = await make_policy(fake)
    failed = await first.start(PolicyRunRequest(message=QUERY, user_id="alice"), trace_id="first")
    assert failed.status == "failed" and failed.next_nodes == ["check_faithfulness"]
    assert failed.llm_usage.logical_calls == 5
    assert failed.llm_usage.known_tokens.total_tokens == 82
    first_id = failed.llm_usage.execution_id
    await first.aclose()

    # Restored graph state includes the old generation's token count, but it must not be added again.
    resumed = await make_policy(ScriptedFake([JUDGE], [47]))
    completed = await resumed.resume(failed.run_id, "alice", trace_id="resume")
    assert completed.status == "completed"
    assert completed.result.token_usage.total_tokens == 47
    assert completed.llm_usage.logical_calls == 1
    assert completed.llm_usage.calls[0].operation == "judge"
    assert completed.llm_usage.execution_id != first_id
    assert completed.llm_usage.run_id == failed.run_id
    saved = await resumed.status(failed.run_id, "alice")
    assert saved.llm_usage.known_tokens.total_tokens == 47
    assert saved.llm_usage.trace_id == "resume"
    await resumed.aclose()
    reopened = await make_policy(OfflineLLMProvider())
    saved_after_restart = await reopened.status(failed.run_id, "alice")
    assert saved_after_restart.llm_usage.execution_id == completed.llm_usage.execution_id


async def test_existing_checkpoint_index_is_migrated_without_losing_tasks(tmp_path):
    import aiosqlite

    path = str(tmp_path / "old.sqlite3")
    async with aiosqlite.connect(path) as db:
        await db.execute(
            "CREATE TABLE policy_runs (run_id TEXT PRIMARY KEY,user_id TEXT,session_id TEXT,query TEXT,status TEXT,error_code TEXT,result_json TEXT)"
        )
        await db.execute(
            "INSERT INTO policy_runs VALUES ('old','alice','s','政策','failed',NULL,NULL)"
        )
        await db.commit()
    store = await PolicyCheckpoints.open(path)
    try:
        row = await store.get("old", "alice")
        assert row["query"] == "政策"
        assert row["status"] == "failed"
        assert row["last_ledger_json"] is None
    finally:
        await store.aclose()


async def test_sse_disconnect_awaits_running_provider_cancellation(accounting_runtime):
    make_chat, _, _ = accounting_runtime
    entered, cancelled = asyncio.Event(), asyncio.Event()
    count = 0

    async def handler(request):
        nonlocal count
        count += 1
        if count == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps(intent())}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11},
                },
            )
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    settings = Settings(_env_file=None, deepseek_api_key=SecretStr("synthetic-test-key"))
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://test.invalid"
    ) as client:
        service = make_chat(DeepSeekProvider(settings, client))
        stream = service.stream(ChatRequest(message=QUERY), trace_id="disconnect")
        assert (await anext(stream))["event"] == "started"
        assert (await anext(stream))["event"] == "node"
        await asyncio.wait_for(entered.wait(), timeout=2)
        await stream.aclose()
    assert cancelled.is_set()
    assert count == 2
    assert current_report() is None
