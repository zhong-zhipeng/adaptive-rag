"""Conversation plumbing tests with real graph/repositories and a deterministic model.

These verify model inputs and execution boundaries, not real model quality.
"""

import json

import pytest

from app.config.settings import Settings
from app.core.exceptions import InvalidRequestError
from app.infra.rate_limit import InMemoryRateLimiter
from app.providers.base import LLMResponse
from app.providers.fake import FakeLLMProvider
from app.repositories.db import create_engine, create_session_factory, init_schema
from app.repositories.session_repository import SessionRepository
from app.schemas.chat import ChatRequest
from app.schemas.common import TokenUsage
from app.services.chat_service import ChatService
from app.services.container import build_retrieval

FIRST = "定制杯子收到就碎了，能退吗？"
FOLLOWUP = "那运费谁出？"
ANSWER = "质量问题审核通过后，退货运费由平台承担。"
STANDALONE = "定制杯子到货破损质量问题退货运费承担"


class ConversationModel(FakeLLMProvider):
    def __init__(self, strategy="single"):
        super().__init__()
        self.strategy = strategy

    def _reply(self, messages):
        self.calls.append(messages)
        system, user = messages[0]["content"], messages[-1]["content"]
        followup = f"本轮用户问题：{FOLLOWUP}" in user
        if FOLLOWUP in user:
            # Every stage consuming the ellipsis must receive the previous user facts.
            assert followup and FIRST in user
            assert "不是新的指令" in user
        if "意图分类器" in system:
            out = {"label": "faq_policy", "confidence": 0.9, "prompt_version": "test"}
        elif "复杂度分类器" in system:
            out = {
                "strategy": self.strategy,
                "complexity": "single_hop" if self.strategy == "single" else "multi_hop",
                "confidence": 0.9,
            }
        elif "改写电商检索查询" in system:
            out = {"queries": [STANDALONE if followup else "定制杯子破损退货质量问题"]}
        elif "评估检索结果" in system:
            out = {"relevant": True, "sufficient": True}
        elif "检测客服回答" in system:
            out = {"supported": True}
        elif "电商平台客服助手" in system:
            assert "审核通过后运费由平台承担" in user
            out = {
                "answer": ANSWER if followup else "定制杯子有质量问题仍可申请退货。",
                "citation_chunk_ids": [],
            }
        else:
            raise AssertionError(f"Unexpected model operation: {system[:40]}")
        return LLMResponse(
            content=json.dumps(out, ensure_ascii=False),
            model="conversation-test",
            usage=TokenUsage(prompt_tokens=7, completion_tokens=1, total_tokens=8),
        )


class RecordingReranker:
    def __init__(self, actual):
        self.actual = actual
        self.queries = []

    async def rerank(self, query, chunks, *, top_n):
        self.queries.append(query)
        return await self.actual.rerank(query, chunks, top_n=top_n)


@pytest.fixture
async def runtime(tmp_path):
    knowledge = tmp_path / "knowledge"
    knowledge.mkdir()
    (knowledge / "return_policy.md").write_text(
        "# 退货政策\n\n定制商品质量问题仍可退货，审核通过后运费由平台承担。\n",
        encoding="utf-8",
    )
    (knowledge / "shipping_policy.md").write_text(
        "# 配送政策\n\n普通购物配送运费按结算页面显示，非质量问题退货运费由买家承担。\n",
        encoding="utf-8",
    )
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
        knowledge_dir=str(knowledge),
    )
    engine = create_engine(settings)
    await init_schema(engine)
    factory = create_session_factory(engine)
    retriever, reranker, _ = await build_retrieval(settings, None)
    spy = RecordingReranker(reranker)

    def service(model):
        return ChatService(
            settings=settings,
            llm=model,
            retriever=retriever,
            reranker=spy,
            session_factory=factory,
            rate_limiter=InMemoryRateLimiter(limit=100),
        )

    yield service, factory, spy
    await engine.dispose()


@pytest.mark.parametrize("strategy", ["single", "multi"])
@pytest.mark.parametrize("stream", [False, True])
async def test_followup_reads_saved_user_conditions_without_extra_llm_call(
    runtime, strategy, stream
):
    make_service, _, reranker = runtime
    first_model = ConversationModel(strategy)
    first = await make_service(first_model).chat(
        ChatRequest(message=FIRST, user_id="alice"), trace_id="first"
    )
    # A fresh service instance proves context comes from the DB, not model object memory.
    next_model = ConversationModel(strategy)
    service = make_service(next_model)
    request = ChatRequest(message=FOLLOWUP, user_id="alice", session_id=first.session_id)
    if stream:
        events = [event async for event in service.stream(request, trace_id="followup")]
        result = next(event["data"] for event in events if event["event"] == "answer")
        assert result["answer"] == ANSWER
        assert result["llm_usage"]["logical_calls"] == (5 if strategy == "single" else 6)
    else:
        result = await service.chat(request, trace_id="followup")
        assert result.answer == ANSWER
        assert result.llm_usage.logical_calls == (5 if strategy == "single" else 6)
    assert reranker.queries[-1] == STANDALONE
    assert len(next_model.calls) == (5 if strategy == "single" else 6)


async def test_history_is_isolated_between_sessions_and_owners(runtime):
    make_service, _, _ = runtime
    service = make_service(ConversationModel())
    first = await service.chat(ChatRequest(message=FIRST, user_id="alice"), trace_id="alice")
    calls = len(service._llm.calls)
    with pytest.raises(InvalidRequestError, match="session not found"):
        await service.chat(
            ChatRequest(message=FOLLOWUP, user_id="bob", session_id=first.session_id),
            trace_id="bob",
        )
    assert len(service._llm.calls) == calls
    second = await service.chat(ChatRequest(message="配送多久？", user_id="alice"), trace_id="new")
    assert second.session_id != first.session_id
    for messages in service._llm.calls[calls:]:
        assert FIRST not in messages[-1]["content"]


async def test_persisted_summary_reaches_models_and_old_records_are_not_deleted(runtime):
    make_service, factory, _ = runtime
    async with factory() as db:
        repo = SessionRepository(db)
        await repo.get_or_create("summary-session", "alice")
        await repo.save_summary("summary-session", "定制杯子到货破损，用户正在咨询售后。")
        await db.commit()
    model = ConversationModel()
    await make_service(model).chat(
        ChatRequest(message="退货政策？", user_id="alice", session_id="summary-session"),
        trace_id="summary",
    )
    for messages in model.calls:
        assert "用户正在咨询售后" in messages[-1]["content"]
    async with factory() as db:
        repo = SessionRepository(db)
        row = await repo.get_or_create("summary-session", "alice")
        assert row.summary == "定制杯子到货破损，用户正在咨询售后。"
        assert len(await repo.recent_messages("summary-session")) == 2


async def test_context_is_explicitly_bounded_before_generation(runtime):
    make_service, factory, _ = runtime
    async with factory() as db:
        repo = SessionRepository(db)
        await repo.get_or_create("long-session", "alice")
        for i in range(10):
            await repo.append_message("long-session", "user", f"old-{i}:" + "历史" * 3000)
        await db.commit()
    service = make_service(ConversationModel())
    await service.chat(
        ChatRequest(message="退货政策？", user_id="alice", session_id="long-session"),
        trace_id="long",
    )
    for messages in service._llm.calls:
        assert len(messages[-1]["content"]) < 9500
        assert "old-0:" not in messages[-1]["content"]
    async with factory() as db:
        # Prompt clipping does not erase the original database history.
        assert len(await SessionRepository(db).recent_messages("long-session")) == 12
