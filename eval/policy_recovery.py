"""Offline recovery experiment using real SQLite and separate Python processes.

Run: python -m eval.policy_recovery
This evaluates recovery/equivalence, NOT real LLM answer quality or token savings.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from pydantic import SecretStr

import app.agents.graph as graph_module
from app.agents.nodes.generate import generate_node
from app.config.settings import Settings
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

QUERIES = [
    "七天无理由退货需要满足什么条件？",
    "积分和优惠券同时使用时分别有哪些限制？",
]
CRASH_EXIT = 23


class CountingRetriever(HybridRetriever):
    calls = 0

    async def retrieve(self, query: str, *, top_k: int):
        self.calls += 1
        return await super().retrieve(query, top_k=top_k)


async def worker(phase: str, directory: Path, case: int) -> dict:
    settings = Settings(  # type: ignore[call-arg]  # BaseSettings supports the runtime _env_file override.
        _env_file=None,
        app_env="testing",
        deepseek_api_key=SecretStr(""),
        embedding_api_key=SecretStr(""),
        local_embedding_enabled=False,
        cross_encoder_enabled=False,
        unstructured_enabled=False,
        policy_checkpoint_path=str(directory / "checkpoints.sqlite3"),
    )
    embedder = FakeEmbeddingProvider()
    knowledge = Path(__file__).resolve().parent.parent / "knowledge"
    bm25, vectors, _ = await ingest_to_memory(str(knowledge), embedder, settings)
    retriever = CountingRetriever(bm25, VectorRetriever(vectors, embedder), rrf_k=60)

    if phase == "crash":

        async def crash_after_retrieval(state, llm):
            run_id = next(iter(service._active))
            # Wait for the preceding super-step's checkpoint to be durable.
            for _ in range(100):
                snapshot = await service._graph.aget_state(service._config(run_id))
                if snapshot.values.get("retrieved_chunks") and snapshot.next == (
                    "generate_answer",
                ):
                    print(
                        json.dumps(
                            {
                                "run_id": run_id,
                                "retrieval_calls": retriever.calls,
                                "checkpoint_id": snapshot.config["configurable"]["checkpoint_id"],
                                "retrieved_count": len(snapshot.values["retrieved_chunks"]),
                            }
                        ),
                        flush=True,
                    )
                    # Deliberately skip finally/aclose, as with abrupt process death.
                    os._exit(CRASH_EXIT)
                await asyncio.sleep(0.01)
            raise RuntimeError("retrieval checkpoint did not become durable")

        graph_module.generate_node = crash_after_retrieval

    service = await PolicyRunService.create(
        settings=settings,
        llm=OfflineLLMProvider(),
        retriever=retriever,
        reranker=DocumentReranker(LexicalRerankProvider()),
        registry=build_tool_registry(retriever),
        rate_limiter=InMemoryRateLimiter(limit=100),
    )
    try:
        if phase == "resume":
            manifest = json.loads((directory / "crash.json").read_text(encoding="utf-8"))
            before = await service.status(manifest["run_id"], "synthetic-eval-user")
            assert before.status == "interrupted"
            assert before.resumable
            assert before.checkpoint_id == manifest["checkpoint_id"]
            result = await service.resume(
                manifest["run_id"], "synthetic-eval-user", trace_id="resume"
            )
        else:
            result = await service.start(
                PolicyRunRequest(message=QUERIES[case], user_id="synthetic-eval-user"),
                trace_id=phase,
            )
        return {"run": result.model_dump(mode="json"), "retrieval_calls": retriever.calls}
    finally:
        graph_module.generate_node = generate_node
        await service.aclose()


def child(phase: str, directory: Path, case: int) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "eval.policy_recovery",
            "--worker",
            phase,
            "--directory",
            str(directory),
            "--case",
            str(case),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    expected = CRASH_EXIT if phase == "crash" else 0
    if completed.returncode != expected:
        raise RuntimeError(f"{phase} worker failed ({completed.returncode}): {completed.stderr}")
    return json.loads(completed.stdout.strip().splitlines()[-1])


def stable_result(value: dict) -> dict:
    result = value["run"]["result"]
    return {key: result[key] for key in ("answer", "citations", "strategy", "refused")}


def evaluate() -> dict:
    directory = Path(tempfile.mkdtemp(prefix="policy-recovery-eval-"))
    cases = []
    for case, query in enumerate(QUERIES):
        baseline = child("baseline", directory / f"baseline-{case}", case)
        recovery_dir = directory / f"recovery-{case}"
        crashed = child("crash", recovery_dir, case)
        (recovery_dir / "crash.json").write_text(json.dumps(crashed), encoding="utf-8")
        recovered = child("resume", recovery_dir, case)
        row = {
            "query": query,
            "strategy": recovered["run"]["result"]["strategy"],
            "status": recovered["run"]["status"],
            "saved_chunks": crashed["retrieved_count"],
            "retrieval_calls_before_crash": crashed["retrieval_calls"],
            "retrieval_calls_during_resume": recovered["retrieval_calls"],
            "answer_and_citations_match_baseline": stable_result(baseline)
            == stable_result(recovered),
        }
        assert row["status"] == "completed"
        assert row["retrieval_calls_during_resume"] == 0
        assert row["answer_and_citations_match_baseline"]
        cases.append(row)
    return {
        "mode": "offline_process_crash_recovery",
        "cases": cases,
        "passed": len(cases),
        "total": len(QUERIES),
        "llm": "OfflineLLMProvider",
        "embedding": "hash",
        "reranker": "lexical",
        "limits": "Recovery and deterministic equivalence only; not real-model quality/token evaluation.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", choices=["baseline", "crash", "resume"])
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--case", type=int, default=0)
    args = parser.parse_args()
    if args.worker:
        if args.directory is None:
            parser.error("--directory is required for workers")
        result = asyncio.run(worker(args.worker, args.directory, args.case))
    else:
        result = evaluate()
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
