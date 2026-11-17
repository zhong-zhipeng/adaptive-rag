import asyncio
import json

import httpx
import pytest
from pydantic import SecretStr

from app.agents.nodes.intent import IntentClassifier
from app.config.settings import Settings
from app.core.exceptions import LLMProviderError
from app.observability.llm_ledger import current_report, execution_ledger, meter_operation
from app.providers.deepseek import DeepSeekProvider
from app.providers.fake import FakeLLMProvider, OfflineLLMProvider
from app.schemas.common import TokenUsage


def usage(total):
    return TokenUsage(prompt_tokens=total - 1, completion_tokens=1, total_tokens=total)


def body(total=51, content="{}"):
    return {"choices": [{"message": {"content": content}}], "usage": usage(total).model_dump()}


@meter_operation("test_node", "test_operation")
async def invoke(provider):
    return await provider.generate([{"role": "user", "content": "private-test-prompt"}])


def provider(client, *, key="synthetic-test-key"):
    return DeepSeekProvider(
        Settings(
            _env_file=None,
            app_env="testing",
            deepseek_api_key=SecretStr(key),
            llm_max_retries=3,
        ),
        client,
    )


async def test_three_known_calls_are_not_dropped_or_double_counted():
    fake = FakeLLMProvider(usages=[usage(11), usage(17), usage(23)])
    with execution_ledger(trace_id="three") as ledger:
        for _ in range(3):
            await invoke(fake)
    report = ledger.report()
    assert report.logical_calls == report.attempts == 3
    assert report.known_tokens.total_tokens == 51
    assert report.known_tokens.prompt_tokens == 48
    assert report.known_tokens.completion_tokens == 3
    assert report.http_attempts == 0
    assert report.unknown_usage_attempts == 0
    assert report.unattributed_calls == 0
    assert len({c.call_id for c in report.calls}) == 3
    assert all(c.operation == "test_operation" for c in report.calls)
    assert current_report() is None
    assert "private-test-prompt" not in report.model_dump_json()


async def test_context_isolation_across_interleaved_tasks_and_nested_scopes():
    first_bound, second_bound = asyncio.Event(), asyncio.Event()
    shared = FakeLLMProvider(usages=[usage(23), usage(11)])

    async def first():
        with execution_ledger(trace_id="alice") as ledger:
            first_bound.set()
            await second_bound.wait()
            await invoke(shared)
        return ledger.report()

    async def second():
        await first_bound.wait()
        with execution_ledger(trace_id="bob") as ledger:
            await invoke(shared)
            second_bound.set()
        return ledger.report()

    with execution_ledger(trace_id="outer") as outer:
        a, b = await asyncio.gather(first(), second())
        assert current_report().execution_id == outer.execution_id
    assert a.trace_id == "alice" and a.known_tokens.total_tokens == 11
    assert b.trace_id == "bob" and b.known_tokens.total_tokens == 23
    assert a.execution_id != b.execution_id
    assert outer.report().logical_calls == 0
    assert current_report() is None


async def test_retries_share_one_logical_call_and_preserve_unknown_usage(monkeypatch):
    monkeypatch.setattr("app.core.retry._full_jitter_delay", lambda *args: 0)
    count = 0

    async def handler(request):
        nonlocal count
        count += 1
        if count == 1:
            raise httpx.ReadTimeout("injected", request=request)
        if count == 2:
            return httpx.Response(503, json={"error": "synthetic failure"})
        return httpx.Response(200, json=body())

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://test.invalid"
    ) as client:
        with execution_ledger(trace_id="retry") as ledger:
            await invoke(provider(client))
    report = ledger.report()
    assert count == report.http_attempts == report.attempts == 3
    assert report.logical_calls == 1 and report.retries == 2
    assert report.known_tokens.total_tokens == 51
    assert report.unknown_total_attempts == report.unknown_usage_attempts == 2
    assert [a.success for a in report.calls[0].attempts] == [False, False, True]
    assert [a.attempt for a in report.calls[0].attempts] == [1, 2, 3]
    assert report.calls[0].attempts[0].usage.total_tokens is None
    assert "synthetic-test-key" not in report.model_dump_json()


@pytest.mark.parametrize(
    "reported,unknown,unknown_total,total",
    [
        (None, 1, 1, 0),
        ({}, 1, 1, 0),
        ({"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}, 0, 0, 0),
        ({"total_tokens": 9}, 1, 0, 9),
        ({"prompt_tokens": -1, "completion_tokens": True, "total_tokens": "9"}, 1, 1, 0),
    ],
)
async def test_missing_partial_and_zero_usage_are_distinguished(
    reported, unknown, unknown_total, total
):
    response = {"choices": [{"message": {"content": "{}"}}]}
    if reported is not None:
        response["usage"] = reported
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=response)),
        base_url="https://test.invalid",
    ) as client:
        with execution_ledger(trace_id="usage") as ledger:
            await invoke(provider(client))
    report = ledger.report()
    assert report.unknown_usage_attempts == unknown
    assert report.unknown_total_attempts == unknown_total
    assert report.known_tokens.total_tokens == total


async def test_auth_error_has_one_attempt_and_error_response_accounting():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(401)),
        base_url="https://test.invalid",
    ) as client:
        with pytest.raises(LLMProviderError) as caught:
            with execution_ledger(trace_id="auth"):
                await invoke(provider(client))
    report = caught.value.llm_usage
    assert report.logical_calls == report.failed_calls == report.attempts == 1
    assert report.retries == 0 and report.failed_attempts == 1
    assert report.unknown_total_attempts == 1
    assert current_report() is None


async def test_local_configuration_failure_is_not_an_http_attempt():
    def should_not_call(request):
        raise AssertionError("no request should be sent")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(should_not_call), base_url="https://test.invalid"
    ) as client:
        with pytest.raises(LLMProviderError):
            with execution_ledger(trace_id="local") as ledger:
                await invoke(provider(client, key=""))
    report = ledger.report()
    assert report.logical_calls == report.failed_calls == 1
    assert report.attempts == report.http_attempts == 0


async def test_schema_failure_keeps_provider_usage_and_records_output_issue():
    fake = FakeLLMProvider(canned={"": '{"label":"faq_policy","confidence":2}'}, usages=[usage(17)])
    with execution_ledger(trace_id="invalid") as ledger:
        await IntentClassifier(fake).classify("退货政策")
    report = ledger.report()
    assert report.logical_calls == 1 and report.known_tokens.total_tokens == 17
    assert report.calls[0].success is True
    assert len(report.output_issues) == 1
    assert report.output_issues[0].call_id == report.calls[0].call_id
    assert report.output_issues[0].operation == "classify"


async def test_cancelled_request_retains_attempt_and_resets_context():
    entered = asyncio.Event()
    ledgers = []

    async def handler(request):
        entered.set()
        await asyncio.Event().wait()

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://test.invalid"
    ) as client:

        async def run():
            with execution_ledger(trace_id="cancel") as ledger:
                ledgers.append(ledger)
                await invoke(provider(client))

        task = asyncio.create_task(run())
        await asyncio.wait_for(entered.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    report = ledgers[0].report()
    assert report.attempts == report.failed_attempts == 1
    assert report.calls[0].attempts[0].error_code == "CANCELLED"
    assert report.unknown_total_attempts == 1
    assert current_report() is None


async def test_real_provider_stream_records_one_call_and_final_usage():
    chunks = [
        {"choices": [{"delta": {"content": "hello"}}]},
        {"choices": [], "usage": usage(23).model_dump()},
    ]
    content = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, text=content)),
        base_url="https://test.invalid",
    ) as client:
        with execution_ledger(trace_id="stream") as ledger:
            text = "".join([c async for c in provider(client).stream([])])
    assert text == "hello"
    assert ledger.report().logical_calls == ledger.report().attempts == 1
    assert ledger.report().known_tokens.total_tokens == 23


async def test_fake_stream_does_not_double_count_generate():
    fake = FakeLLMProvider(usages=[usage(11)])
    with execution_ledger(trace_id="fake-stream") as ledger:
        _ = [part async for part in fake.stream([])]
    assert ledger.report().logical_calls == ledger.report().attempts == 1
    assert ledger.report().known_tokens.total_tokens == 11
    assert len(fake.calls) == 1


async def test_offline_marker_and_greeting_behavior_are_preserved():
    fake = OfflineLLMProvider()
    assert isinstance(fake, OfflineLLMProvider)
    with execution_ledger(trace_id="offline") as ledger:
        await IntentClassifier(fake).classify("你好")
    assert ledger.report().logical_calls == 0
    assert fake.calls == []


async def test_usage_survives_invalid_choices_and_retry(monkeypatch):
    monkeypatch.setattr("app.core.retry._full_jitter_delay", lambda *args: 0)
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(200, json={"choices": [], "usage": usage(17).model_dump()})
        return httpx.Response(200, json=body(total=23))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://test.invalid"
    ) as client:
        with execution_ledger(trace_id="invalid-choices") as ledger:
            await invoke(provider(client))
    report = ledger.report()
    assert report.logical_calls == 1 and report.attempts == 2
    assert report.known_tokens.total_tokens == 40
    assert report.unknown_usage_attempts == 0
    assert report.calls[0].attempts[0].success is False


async def test_closing_raw_stream_marks_cancelled_and_usage_unknown():
    class SlowBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
            await asyncio.Event().wait()

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, stream=SlowBody())),
        base_url="https://test.invalid",
    ) as client:
        with execution_ledger(trace_id="partial") as ledger:
            stream = provider(client).stream([])
            assert await anext(stream) == "hi"
            await stream.aclose()
    report = ledger.report()
    assert report.logical_calls == report.attempts == report.failed_attempts == 1
    assert report.calls[0].error_code == "CANCELLED"
    assert report.unknown_total_attempts == 1


async def test_standalone_accounting_experiment_matches_independent_fixture():
    from eval.llm_ledger import evaluate

    result = await evaluate()
    assert result["passed"] is True
    assert result["observed"]["known_tokens"]["total_tokens"] == 123
    assert result["observed"]["unknown_total_attempts"] == 2
