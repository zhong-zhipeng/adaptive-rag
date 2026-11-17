import asyncio

import pytest

import app.agents.graph as graph_module
from app.agents.nodes.generate import generate_node
from app.config.settings import Settings
from app.core.exceptions import AppError
from app.infra.policy_checkpoints import PolicyCheckpoints
from app.infra.rate_limit import InMemoryRateLimiter
from app.providers.fake import FakeEmbeddingProvider, OfflineLLMProvider
from app.providers.reranker import LexicalRerankProvider
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.ingest import ingest_to_memory
from app.retrieval.reranker import DocumentReranker
from app.retrieval.vector import VectorRetriever
from app.schemas.policy_run import PolicyRunRequest
from app.services.policy_runs import PolicyRunService
from app.tools.factory import build_tool_registry


class CountingRetriever(HybridRetriever):
    calls = 0

    async def retrieve(self, query: str, *, top_k: int):
        self.calls += 1
        return await super().retrieve(query, top_k=top_k)


@pytest.fixture
async def policy_factory(tmp_path):
    settings = Settings(
        _env_file=None,
        app_env="testing",
        deepseek_api_key="",
        embedding_api_key="",
        local_embedding_enabled=False,
        cross_encoder_enabled=False,
        unstructured_enabled=False,
        policy_checkpoint_path=str(tmp_path / "checkpoints.sqlite3"),
    )
    embedder = FakeEmbeddingProvider()
    bm25, vectors, _ = await ingest_to_memory("knowledge", embedder, settings)
    services = []

    async def create(*, timeout=30.0, path=None):
        retriever = CountingRetriever(bm25, VectorRetriever(vectors, embedder), rrf_k=60)
        configured = settings.model_copy(update={"policy_run_timeout_seconds": timeout})
        if path is not None:
            configured.policy_checkpoint_path = str(path)
        service = await PolicyRunService.create(
            settings=configured,
            llm=OfflineLLMProvider(),
            retriever=retriever,
            reranker=DocumentReranker(LexicalRerankProvider()),
            registry=build_tool_registry(retriever),
            rate_limiter=InMemoryRateLimiter(limit=100),
        )
        services.append(service)
        return service, retriever

    yield create
    for service in services:
        await service.aclose()


@pytest.mark.parametrize(
    "query,strategy",
    [
        ("七天无理由退货需要满足什么条件？", "single"),
        ("积分和优惠券同时使用时分别有哪些限制？", "multi"),
    ],
)
async def test_restart_resumes_after_retrieval_without_repeating_it(
    policy_factory,
    monkeypatch,
    query,
    strategy,
):
    async def fail_generation(*args, **kwargs):
        raise RuntimeError("injected failure after retrieval")

    monkeypatch.setattr(graph_module, "generate_node", fail_generation)
    first, original_retriever = await policy_factory()
    failed = await first.start(PolicyRunRequest(message=query, user_id="alice"), trace_id="first")
    assert failed.status == "failed"
    assert failed.resumable
    assert failed.next_nodes == ["generate_answer"]
    assert failed.retrieved_count > 0
    original_count = original_retriever.calls
    assert original_count > 0
    await first.aclose()

    monkeypatch.setattr(graph_module, "generate_node", generate_node)
    restarted, fresh_retriever = await policy_factory()
    restored = await restarted.status(failed.run_id, "alice")
    assert restored.checkpoint_id == failed.checkpoint_id
    completed = await restarted.resume(failed.run_id, "alice", trace_id="resume")
    assert completed.status == "completed"
    assert completed.result.answer
    assert completed.result.strategy.value == strategy
    assert completed.next_nodes == []
    assert fresh_retriever.calls == 0
    assert original_retriever.calls == original_count
    again = await restarted.resume(failed.run_id, "alice", trace_id="again")
    assert again.result == completed.result
    assert fresh_retriever.calls == 0


async def test_owner_and_task_isolation(policy_factory):
    service, _ = await policy_factory()
    first = await service.start(
        PolicyRunRequest(message="七天无理由退货条件", user_id="alice"), trace_id="a"
    )
    second = await service.start(
        PolicyRunRequest(message="优惠券使用规则", user_id="alice"), trace_id="b"
    )
    assert first.status == second.status == "completed"
    assert first.run_id != second.run_id
    assert first.session_id != second.session_id
    for operation in (service.status, service.resume):
        with pytest.raises(AppError) as exc:
            if operation == service.resume:
                await operation(first.run_id, "bob", trace_id="forged")
            else:
                await operation(first.run_id, "bob")
        assert exc.value.http_status == 404
    a = await service._graph.aget_state(service._config(first.run_id))
    b = await service._graph.aget_state(service._config(second.run_id))
    assert a.values["user_query"] != b.values["user_query"]
    assert a.values["session_id"] == first.session_id


@pytest.mark.parametrize("query", ["查一下订单 ORD10003", "取消订单 ORD10003", "你好"])
async def test_non_policy_routes_cannot_execute_or_resume(policy_factory, query):
    service, _ = await policy_factory()
    nodes = service._graph.nodes
    assert "execute_tools" not in nodes
    assert "plan_tasks" not in nodes
    result = await service.start(PolicyRunRequest(message=query), trace_id="reject")
    assert result.status == "rejected"
    assert not result.resumable
    assert result.error_code == "POLICY_ONLY"
    with pytest.raises(AppError):
        await service.resume(result.run_id, "anonymous", trace_id="forged-resume")


async def test_concurrent_resume_conflicts(policy_factory, monkeypatch):
    async def fail(*args, **kwargs):
        raise RuntimeError("failure")

    monkeypatch.setattr(graph_module, "generate_node", fail)
    service, _ = await policy_factory()
    failed = await service.start(PolicyRunRequest(message="退货条件"), trace_id="first")
    await service.aclose()
    entered, release = asyncio.Event(), asyncio.Event()

    async def wait_then_generate(*args, **kwargs):
        entered.set()
        await release.wait()
        return await generate_node(*args, **kwargs)

    monkeypatch.setattr(graph_module, "generate_node", wait_then_generate)
    restarted, _ = await policy_factory()
    task = asyncio.create_task(restarted.resume(failed.run_id, "anonymous", trace_id="r1"))
    await asyncio.wait_for(entered.wait(), timeout=5)
    try:
        with pytest.raises(AppError) as exc:
            await restarted.resume(failed.run_id, "anonymous", trace_id="r2")
        assert exc.value.http_status == 409
    finally:
        release.set()
        await task


async def test_timeout_preserves_retrieval_checkpoint(policy_factory, monkeypatch):
    async def slow_generation(*args, **kwargs):
        await asyncio.sleep(10)

    monkeypatch.setattr(graph_module, "generate_node", slow_generation)
    service, _ = await policy_factory(timeout=0.5)
    result = await service.start(PolicyRunRequest(message="退货条件"), trace_id="timeout")
    assert result.status == "failed"
    assert result.error_code == "POLICY_RUN_TIMEOUT"
    assert result.resumable
    assert result.next_nodes == ["generate_answer"]


async def test_process_ownership_and_restart_status(tmp_path):
    path = str(tmp_path / "checkpoints.sqlite3")
    first = await PolicyCheckpoints.open(path)
    try:
        with pytest.raises(RuntimeError, match="another API process"):
            await PolicyCheckpoints.open(path)
        await first.create("run-test", "alice", "session-test", "退货政策")
    finally:
        await first.aclose()
    second = await PolicyCheckpoints.open(path)
    try:
        row = await second.get("run-test", "alice")
        assert row["status"] == "interrupted"
    finally:
        await second.aclose()


async def test_cancelled_request_is_recoverable(policy_factory, monkeypatch):
    entered = asyncio.Event()

    async def wait_forever(*args, **kwargs):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(graph_module, "generate_node", wait_forever)
    service, _ = await policy_factory()
    task = asyncio.create_task(
        service.start(PolicyRunRequest(message="退货条件"), trace_id="cancel")
    )
    await asyncio.wait_for(entered.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with service._store._db.execute("SELECT run_id FROM policy_runs") as cursor:
        row = await cursor.fetchone()
    result = await service.status(row[0], "anonymous")
    assert result.status == "interrupted"
    assert result.resumable


async def test_finished_checkpoint_can_repair_result_index(policy_factory, monkeypatch):
    calls = 0

    async def counted_generation(*args, **kwargs):
        nonlocal calls
        calls += 1
        return await generate_node(*args, **kwargs)

    monkeypatch.setattr(graph_module, "generate_node", counted_generation)
    service, retriever = await policy_factory()
    update = service._store.update

    async def fail_completion_once(run_id, status, **kwargs):
        if status == "completed":
            monkeypatch.setattr(service._store, "update", update)
            raise RuntimeError("injected result index write failure")
        return await update(run_id, status, **kwargs)

    monkeypatch.setattr(service._store, "update", fail_completion_once)
    failed = await service.start(PolicyRunRequest(message="退货条件"), trace_id="failure")
    assert failed.status == "failed"
    assert failed.resumable
    assert failed.next_nodes == []
    prior_retrievals = retriever.calls
    completed = await service.resume(failed.run_id, "anonymous", trace_id="repair")
    assert completed.status == "completed"
    assert completed.result.answer
    assert calls == 1
    assert retriever.calls == prior_retrievals
