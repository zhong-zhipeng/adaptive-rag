"""Deterministic accounting experiment. No external requests or paid models.

Run: python -m eval.llm_ledger
The known response sequence is independent of the ledger aggregation code.
"""

import asyncio
import json

import httpx
from pydantic import SecretStr

from app.config.settings import Settings
from app.observability.llm_ledger import execution_ledger, meter_operation
from app.providers.deepseek import DeepSeekProvider


async def evaluate() -> dict:
    sequence = [11, 17, 23, "timeout", "503", 31, 41]
    sent = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal sent
        outcome = sequence[sent]
        sent += 1
        if outcome == "timeout":
            raise httpx.ReadTimeout("synthetic timeout", request=request)
        if outcome == "503":
            return httpx.Response(503, json={"error": "synthetic unavailable"})
        assert isinstance(outcome, int)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "{}"}}],
                "usage": {
                    "prompt_tokens": outcome - 1,
                    "completion_tokens": 1,
                    "total_tokens": outcome,
                },
            },
        )

    settings = Settings(  # type: ignore[call-arg]  # BaseSettings supports _env_file at runtime.
        _env_file=None,
        app_env="testing",
        deepseek_api_key=SecretStr("synthetic-test-key"),
        deepseek_base_url="https://test.invalid",
        llm_max_retries=3,
    )
    operations = [
        ("classify_intent", "classify"),
        ("route_complexity", "route"),
        ("retrieve_docs", "rewrite"),
        ("generate_answer", "generate"),
        ("check_faithfulness", "judge"),
    ]
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://test.invalid"
    ) as client:
        provider = DeepSeekProvider(settings, client)

        async def invoke() -> None:
            await provider.generate([{"role": "user", "content": "synthetic question"}])

        with execution_ledger(trace_id="synthetic-accounting-eval") as ledger:
            for node, operation in operations:
                await meter_operation(node, operation)(invoke)()
    report = ledger.report()
    assert sent == report.attempts == report.http_attempts == 7
    assert report.logical_calls == 5
    assert report.retries == report.failed_attempts == report.unknown_total_attempts == 2
    assert report.known_tokens.total_tokens == 123
    assert report.known_tokens.prompt_tokens == 118
    assert report.known_tokens.completion_tokens == 5
    assert report.unattributed_calls == 0
    assert [c.operation for c in report.calls] == [operation for _, operation in operations]
    assert len(report.calls[3].attempts) == 3
    return {
        "mode": "synthetic_accounting",
        "network": "httpx.MockTransport; no external requests",
        "expected": {
            "logical_calls": 5,
            "attempts": 7,
            "retries": 2,
            "known_total_tokens": 123,
            "unknown_total_attempts": 2,
        },
        "observed": report.model_dump(mode="json"),
        "passed": True,
        "limits": "Accounting correctness only; no real-model quality, production savings or billing claims.",
    }


def main() -> None:
    print(json.dumps(asyncio.run(evaluate()), ensure_ascii=True))


if __name__ == "__main__":
    main()
