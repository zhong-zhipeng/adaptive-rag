"""Opt-in live smoke test using synthetic policy text and an isolated database.

Run: python -m eval.conversation_memory --live
Only the configured chat model is live. Retrieval uses small synthetic policy
files, hash embeddings and lexical reranking; this is not a BGE quality eval.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import SecretStr

from app.config.settings import Settings, get_settings
from app.infra.rate_limit import InMemoryRateLimiter
from app.providers.deepseek import DeepSeekProvider
from app.repositories.db import create_engine, create_session_factory, init_schema
from app.schemas.chat import ChatRequest, ChatResponse
from app.services.chat_service import ChatService
from app.services.container import build_retrieval


async def run_live() -> dict:
    configured = get_settings()
    if not configured.llm_configured:
        raise SystemExit("Live check skipped: no chat model credential configured.")
    with TemporaryDirectory(prefix="conversation-smoke-") as directory:
        root = Path(directory)
        knowledge = root / "knowledge"
        knowledge.mkdir()
        (knowledge / "return_policy.md").write_text(
            "# 售后政策\n\n定制商品不适用无理由退货；到货破损属于质量问题，仍可申请售后。"
            "质量问题审核通过后，退货运费由平台承担。\n\n"
            "## 无质量问题\n\n普通商品无质量问题、仅不想要了，在满足无理由退货条件时，"
            "退货运费由买家承担。\n",
            encoding="utf-8",
        )
        settings = Settings(  # type: ignore[call-arg]  # BaseSettings supports _env_file at runtime.
            _env_file=None,
            app_env="testing",
            deepseek_api_key=configured.deepseek_api_key,
            deepseek_base_url=configured.deepseek_base_url,
            deepseek_model=configured.deepseek_model,
            llm_timeout_seconds=configured.llm_timeout_seconds,
            database_url=f"sqlite+aiosqlite:///{(root/'business.sqlite3').as_posix()}",
            knowledge_dir=str(knowledge),
            redis_url="",
            qdrant_url="",
            embedding_api_key=SecretStr(""),
            local_embedding_enabled=False,
            cross_encoder_enabled=False,
            unstructured_enabled=False,
            policy_checkpoint_enabled=False,
        )
        engine = create_engine(settings)
        llm = DeepSeekProvider(settings)
        try:
            await init_schema(engine)
            retriever, reranker, _ = await build_retrieval(settings, None)
            service = ChatService(
                settings=settings,
                llm=llm,
                retriever=retriever,
                reranker=reranker,
                session_factory=create_session_factory(engine),
                rate_limiter=InMemoryRateLimiter(limit=100),
            )
            questions = [
                "定制杯子收到就碎了，能退吗？",
                "那运费谁出？",
                "换个话题，普通商品没质量问题，只是不想要了，退货运费谁出？",
            ]
            session_id = None
            cases = []
            responses: list[ChatResponse] = []
            for index, question in enumerate(questions):
                response = await service.chat(
                    ChatRequest(message=question, session_id=session_id, user_id="synthetic-user"),
                    trace_id=f"conversation-smoke-{index+1}",
                )
                session_id = response.session_id
                responses.append(response)
                report = response.llm_usage
                cases.append(
                    {
                        "question": question,
                        "answer": response.answer,
                        "strategy": response.strategy.value if response.strategy else None,
                        "refused": response.refused,
                        "citations": len(response.citations),
                        "logical_calls": report.logical_calls if report else None,
                        "known_total_tokens": report.known_tokens.total_tokens if report else None,
                        "unknown_usage_attempts": report.unknown_usage_attempts if report else None,
                    }
                )
            checks = {
                "followup_preserves_quality_case": "平台" in responses[1].answer
                and "审核" in responses[1].answer
                and not responses[1].refused,
                "topic_change_uses_current_conditions": "买家" in responses[2].answer
                and not responses[2].refused,
            }
            return {
                "kind": "live-chat-model-with-synthetic-policies",
                "retrieval_backend": "hash-embedding+lexical-rerank",
                "checks": checks,
                "passed": all(checks.values()),
                "cases": cases,
                "limitations": "Small smoke check, not a real BGE benchmark or general success rate.",
            }
        finally:
            await llm.aclose()
            await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Call the configured chat model.")
    if not parser.parse_args().live:
        parser.error("Pass --live explicitly; deterministic coverage is in the test suite.")
    report = asyncio.run(run_live())
    # ASCII JSON survives Windows consoles whose code page differs from the caller.
    print(json.dumps(report, ensure_ascii=True, indent=2))
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
