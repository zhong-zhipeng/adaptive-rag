"""Actual HTTP payload protocol, real graph/SQL tools, synthetic remote responses."""

import json

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select

from app.config.settings import Settings
from app.infra.rate_limit import InMemoryRateLimiter
from app.providers.deepseek import DeepSeekProvider
from app.repositories.db import create_engine, create_session_factory, init_schema
from app.repositories.models import AuditLogRow, OrderRow
from app.schemas.chat import ChatRequest
from app.services.chat_service import ChatService
from app.services.container import build_retrieval
from app.services.seed import seed_demo_data


def call(name="get_order", order="ORD10003", call_id="native-1", arguments=None):
    return {
        "id": call_id,
        "type": "function",
        "function": {
            "name": name,
            "arguments": arguments if arguments is not None else json.dumps({"order_id": order}),
        },
    }


class ModelHTTP:
    def __init__(self, calls, *, label="order_inquiry", retry_plan=False):
        self.calls = calls
        self.label = label
        self.retry_plan = retry_plan
        self.requests = []
        self.exchanges = []
        self.plan_attempts = 0

    def __call__(self, request):
        payload = json.loads(request.content)
        self.requests.append(payload)
        systems = [m["content"] for m in payload["messages"] if m["role"] == "system"]
        system = systems[-1]
        if "tools" in payload:
            self.plan_attempts += 1
            if self.retry_plan and self.plan_attempts == 1:
                return httpx.Response(503, json={"error": "temporary"})
            if self.label == "cancel_order":
                assert payload["tool_choice"] == {
                    "type": "function",
                    "function": {"name": "cancel_order"},
                }
            else:
                assert payload["tool_choice"] == "auto"
            assert "response_format" not in payload
            message = {"role": "assistant", "content": None, "tool_calls": self.calls}
        else:
            if "意图分类器" in system:
                data = {"label": self.label, "confidence": 0.9, "prompt_version": "test"}
            elif "复杂度分类器" in system:
                data = {"strategy": "agent", "complexity": "tool_required", "confidence": 0.9}
            elif "检测客服回答" in system:
                data = {"supported": True}
            else:
                assert "电商平台客服助手" in system
                tool_messages = [m for m in payload["messages"] if m["role"] == "tool"]
                assistant_calls = [
                    c
                    for m in payload["messages"]
                    if m["role"] == "assistant"
                    for c in m.get("tool_calls", [])
                ]
                assert [c["id"] for c in assistant_calls] == [
                    m["tool_call_id"] for m in tool_messages
                ]
                results = [json.loads(m["content"]) for m in tool_messages]
                self.exchanges.append(results)
                statuses = [r.get("output", {}).get("status") for r in results if r.get("success")]
                answer = (
                    "订单已取消。"
                    if "cancelled" in statuses
                    else (
                        "订单已支付。" if "paid" in statuses else "工具未执行或失败，请核对信息。"
                    )
                )
                data = {"answer": answer, "citation_chunk_ids": []}
            message = {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)}
        return httpx.Response(
            200,
            json={
                "choices": [{"message": message}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
            },
        )


@pytest.fixture
async def runtime(tmp_path):
    settings = Settings(
        _env_file=None,
        app_env="testing",
        deepseek_api_key=SecretStr("synthetic-test-key"),
        embedding_api_key="",
        redis_url="",
        qdrant_url="",
        local_embedding_enabled=False,
        cross_encoder_enabled=False,
        unstructured_enabled=False,
        database_url=f"sqlite+aiosqlite:///{(tmp_path/'business.sqlite3').as_posix()}",
    )
    engine = create_engine(settings)
    await init_schema(engine)
    factory = create_session_factory(engine)
    async with factory() as db:
        await seed_demo_data(db)
        await db.commit()
    retriever, reranker, _ = await build_retrieval(settings, None)
    clients = []

    def service(handler, max_tools=6):
        client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="https://test.invalid"
        )
        clients.append(client)
        return ChatService(
            settings=settings.model_copy(update={"max_tool_calls": max_tools}),
            llm=DeepSeekProvider(settings, client),
            retriever=retriever,
            reranker=reranker,
            session_factory=factory,
            rate_limiter=InMemoryRateLimiter(limit=100),
        )

    yield service, factory
    for client in clients:
        await client.aclose()
    await engine.dispose()


@pytest.mark.parametrize("stream", [False, True])
async def test_native_read_round_trip_and_ledger(runtime, stream):
    service, _ = runtime
    model = ModelHTTP([call()])
    chat = service(model)
    request = ChatRequest(message="查订单 ORD10003", user_id="u_demo")
    if stream:
        events = [e async for e in chat.stream(request, trace_id="native-stream")]
        result = next(e["data"] for e in events if e["event"] == "answer")
        assert result["answer"] == "订单已支付。"
        assert result["llm_usage"]["logical_calls"] == 5
    else:
        result = await chat.chat(request, trace_id="native-read")
        assert result.answer == "订单已支付。"
        assert result.llm_usage.logical_calls == result.llm_usage.http_attempts == 5
        assert result.token_usage.total_tokens == 60
    offered = {t["function"]["name"] for p in model.requests for t in p.get("tools", [])}
    assert "get_order" in offered and "cancel_order" not in offered
    assert model.exchanges[0][0]["tool_call_id"] == "native-1"


async def test_write_waits_for_confirmation_and_reuses_original_native_message(runtime):
    service, factory = runtime
    model = ModelHTTP([call("cancel_order")], label="cancel_order")
    chat = service(model)
    first = await chat.chat(
        ChatRequest(message="取消订单 ORD10003", user_id="u_demo"), trace_id="propose"
    )
    assert first.pending_action and first.llm_usage.logical_calls == 3
    assert model.exchanges == []
    async with factory() as db:
        assert (await db.get(OrderRow, "ORD10003")).status == "paid"
    request = ChatRequest(
        message="确认执行",
        user_id="u_demo",
        session_id=first.session_id,
        confirm_action_id=first.pending_action.action_id,
    )
    confirmed = await chat.chat(request, trace_id="confirm")
    assert confirmed.answer == "订单已取消。"
    assert confirmed.llm_usage.logical_calls == 3
    assert model.plan_attempts == 1  # Confirmation does not replan with the model.
    assert model.exchanges[-1][0]["tool_call_id"] == "native-1"
    repeated = await chat.chat(request, trace_id="confirm-again")
    assert repeated.answer == confirmed.answer
    async with factory() as db:
        assert (await db.get(OrderRow, "ORD10003")).status == "cancelled"
        assert (
            await db.scalar(
                select(func.count())
                .select_from(AuditLogRow)
                .where(AuditLogRow.action == "cancel_order")
            )
            == 1
        )


async def test_disallowed_write_is_not_executed_and_every_call_gets_a_reply(runtime):
    service, factory = runtime
    model = ModelHTTP([call(), call("cancel_order", call_id="blocked-write")])
    result = await service(model).chat(
        ChatRequest(message="查订单 ORD10003", user_id="u_demo"), trace_id="blocked"
    )
    assert result.pending_action is None
    assert [r["success"] for r in model.exchanges[0]] == [True, False]
    async with factory() as db:
        assert (await db.get(OrderRow, "ORD10003")).status == "paid"


@pytest.mark.parametrize(
    "bad_call", [call(arguments="{"), call("not_registered")], ids=["bad-json", "unknown-tool"]
)
async def test_bad_call_is_returned_as_failure_without_execution(runtime, bad_call):
    service, factory = runtime
    model = ModelHTTP([bad_call])
    result = await service(model).chat(
        ChatRequest(message="查订单 ORD10003", user_id="u_demo"), trace_id="bad"
    )
    assert "失败" in result.answer
    assert model.exchanges[0][0]["success"] is False
    async with factory() as db:
        assert (await db.get(OrderRow, "ORD10003")).status == "paid"


@pytest.mark.parametrize("max_tools", [1, 6])
async def test_same_tool_multiple_ids_and_execution_limit(runtime, max_tools):
    service, _ = runtime
    model = ModelHTTP([call(call_id="one"), call(order="ORD10001", call_id="two")])
    await service(model, max_tools=max_tools).chat(
        ChatRequest(message="查订单 ORD10003", user_id="u_demo"), trace_id="limited"
    )
    assert len(model.exchanges[0]) == 2
    assert model.exchanges[0][0]["output"]["order_id"] == "ORD10003"
    assert model.exchanges[0][1]["success"] is (max_tools > 1)
    if max_tools > 1:
        assert model.exchanges[0][1]["output"]["order_id"] == "ORD10001"


async def test_pydantic_failure_uses_existing_read_fallback_and_keeps_call_id(runtime):
    service, _ = runtime
    model = ModelHTTP([call(arguments="{}")])
    await service(model).chat(
        ChatRequest(message="查订单 ORD10003", user_id="u_demo"), trace_id="args"
    )
    result = model.exchanges[0][0]
    assert result["tool_call_id"] == "native-1"
    assert result["name"] == "search_knowledge"
    assert result["output"]["fallback_from"] == "get_order"


async def test_no_tool_call_response_does_not_invent_an_execution(runtime):
    service, factory = runtime
    model = ModelHTTP([])
    result = await service(model).chat(
        ChatRequest(message="查订单 ORD10003", user_id="u_demo"), trace_id="no-call"
    )
    assert result.pending_action is None
    assert model.exchanges == [[]]
    async with factory() as db:
        assert (await db.get(OrderRow, "ORD10003")).status == "paid"


async def test_planning_retry_is_one_logical_call_and_no_repeated_execution(runtime, monkeypatch):
    service, _ = runtime
    monkeypatch.setattr("app.core.retry._full_jitter_delay", lambda *args: 0)
    model = ModelHTTP([call()], retry_plan=True)
    result = await service(model).chat(
        ChatRequest(message="查订单 ORD10003", user_id="u_demo"), trace_id="retry"
    )
    assert model.plan_attempts == 2 and len(model.exchanges) == 1
    assert result.llm_usage.logical_calls == 5
    assert result.llm_usage.http_attempts == 6 and result.llm_usage.retries == 1
    assert result.llm_usage.known_tokens.total_tokens == 60
    assert result.llm_usage.unknown_usage_attempts == 1
