import json

import httpx
import pytest
from pydantic import BaseModel, Field, SecretStr

from app.agents.nodes.planner import Planner
from app.config.settings import Settings
from app.core.exceptions import LLMProviderError
from app.observability.llm_ledger import execution_ledger
from app.providers.base import NativeToolCall
from app.providers.deepseek import DeepSeekProvider
from app.providers.fake import FakeLLMProvider
from app.schemas.agent import ToolResult
from app.tools.base import Tool
from app.tools.calling import tool_exchange
from app.tools.registry import ToolRegistry


def native_call(name="echo", arguments=None, call_id="call-1"):
    return NativeToolCall.model_validate(
        {
            "id": call_id,
            "type": "function",
            "function": {
                "name": name,
                "arguments": json.dumps(arguments if arguments is not None else {"text": "hello"}),
            },
        }
    )


class EchoInput(BaseModel):
    text: str = Field(min_length=1)


class EchoTool(Tool):
    name = "echo"
    description = "echo text"
    input_model = EchoInput

    async def execute(self, parsed, context):
        return ToolResult(name=self.name, success=True, output={"text": parsed.text})


def registry():
    result = ToolRegistry()
    result.register(EchoTool())
    return result


async def test_provider_sends_schema_and_parses_null_content_native_reply_with_usage():
    seen = []
    call = native_call()

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [call.model_dump()],
                            "reasoning_content": "trace",
                        }
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
            },
        )

    settings = Settings(_env_file=None, deepseek_api_key=SecretStr("synthetic-test-key"))
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://test.invalid"
    ) as client:
        with execution_ledger(trace_id="native-provider") as ledger:
            response = await DeepSeekProvider(settings, client).generate(
                [{"role": "user", "content": "echo"}],
                tools=registry().openai_tools(),
                tool_choice="auto",
            )
            assert ledger.report().known_tokens.total_tokens == 12
            assert ledger.report().logical_calls == ledger.report().http_attempts == 1
    assert response.content == "" and response.tool_calls == [call]
    assert response.assistant_message()["reasoning_content"] == "trace"
    assert seen[0]["tools"][0]["function"]["parameters"]["required"] == ["text"]
    assert seen[0]["tool_choice"] == "auto"
    assert seen[0]["thinking"] == {"type": "disabled"}
    assert "response_format" not in seen[0]


@pytest.mark.parametrize(
    "calls",
    [
        "invalid",
        [{"id": "", "function": {"name": "echo", "arguments": "{}"}}],
        [{"id": "c", "function": {"name": "echo", "arguments": {}}}],
    ],
)
async def test_invalid_native_response_is_not_retried_and_observed_usage_is_retained(calls):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": None, "tool_calls": calls}}],
                "usage": {"total_tokens": 9},
            },
        )

    settings = Settings(_env_file=None, deepseek_api_key=SecretStr("synthetic-test-key"))
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://test.invalid"
    ) as client:
        with execution_ledger(trace_id="invalid-native") as ledger:
            with pytest.raises(LLMProviderError):
                await DeepSeekProvider(settings, client).generate(
                    [], tools=registry().openai_tools()
                )
            assert ledger.report().known_tokens.total_tokens == 9
            assert ledger.report().failed_attempts == 1
    assert len(requests) == 1


async def test_planner_uses_native_calls_and_filters_unregistered_names():
    llm = FakeLLMProvider(tool_calls=[native_call(), native_call("unknown", call_id="other")])
    plan = await Planner(llm, registry()).create_plan("测试调用", "faq_policy", "")
    assert [(s.tool_name, s.arguments, s.tool_call_id) for s in plan.steps] == [
        ("echo", {"text": "hello"}, "call-1")
    ]
    assert len(plan.tool_call_messages[-1]["tool_calls"]) == 2
    assert llm.tool_requests[0]["tools"][0]["function"]["name"] == "echo"


@pytest.mark.parametrize("arguments", ["{", "[]", '"text"'])
async def test_invalid_argument_json_never_becomes_a_plan_step(arguments):
    call = native_call()
    call.function.arguments = arguments
    llm = FakeLLMProvider(tool_calls=[call])
    with execution_ledger(trace_id="bad-args") as ledger:
        plan = await Planner(llm, registry()).create_plan("测试调用", "faq_policy", "")
        assert len(ledger.report().output_issues) == 1
    assert plan.steps == []
    reply = tool_exchange(plan, [])[-1]
    assert reply["tool_call_id"] == call.id
    assert json.loads(reply["content"])["success"] is False


async def test_json_steps_in_text_are_not_interpreted_as_native_calls():
    llm = FakeLLMProvider(canned={"": '{"steps":[{"tool_name":"echo","arguments":{"text":"x"}}]}'})
    plan = await Planner(llm, registry()).create_plan("测试调用", "faq_policy", "")
    assert plan.steps == [] and plan.rationale == "no_native_tool_calls"


@pytest.mark.parametrize("count,duplicate", [(2, True), (7, False)])
async def test_invalid_batch_is_not_executed(count, duplicate):
    calls = [native_call(call_id="same" if duplicate else f"call-{i}") for i in range(count)]
    plan = await Planner(FakeLLMProvider(tool_calls=calls), registry()).create_plan(
        "测试调用", "faq_policy", ""
    )
    assert plan.steps == []  # This registry has no rule-based fallback tools.


async def test_tool_messages_match_ids_not_function_names_or_result_order():
    calls = [
        native_call(arguments={"text": "a"}, call_id="a"),
        native_call(arguments={"text": "b"}, call_id="b"),
    ]
    plan = await Planner(FakeLLMProvider(tool_calls=calls), registry()).create_plan(
        "测试调用", "faq_policy", ""
    )
    results = [
        ToolResult(name="echo", success=True, output={"text": x}, tool_call_id=x)
        for x in ["b", "a"]
    ]
    messages = tool_exchange(plan, results)
    tool_messages = [m for m in messages if m["role"] == "tool"]
    assert [
        (m["tool_call_id"], json.loads(m["content"])["output"]["text"]) for m in tool_messages
    ] == [("a", "a"), ("b", "b")]
    assert (
        len(plan.tool_call_messages) == 3
    )  # Building the exchange does not mutate the stored proposal.


async def test_unexecuted_calls_get_failure_replies_not_fabricated_success():
    calls = [native_call(call_id="executed"), native_call(call_id="skipped")]
    plan = await Planner(FakeLLMProvider(tool_calls=calls), registry()).create_plan(
        "测试调用", "faq_policy", ""
    )
    messages = tool_exchange(plan, [ToolResult(name="echo", success=True, tool_call_id="executed")])
    assert [m["tool_call_id"] for m in messages if m["role"] == "tool"] == ["executed", "skipped"]
    assert json.loads(messages[-1]["content"])["success"] is False


@pytest.mark.parametrize(
    "query,forced",
    [
        ("取消订单 ORD10003", True),
        ("取消订单有什么规则？", False),
        ("帮我取消订单", False),
        ("不要取消订单 ORD10003", False),
    ],
)
async def test_named_choice_only_for_explicit_write_with_current_order(query, forced):
    from app.tools.aftersale_tools import CancelOrderTool

    tools = ToolRegistry()
    tools.register(CancelOrderTool())
    llm = FakeLLMProvider(tool_calls=[native_call("cancel_order", {"order_id": "ORD10003"})])
    await Planner(llm, tools).create_plan(query, "cancel_order", "")
    assert llm.tool_requests[0]["tool_choice"] == (
        {"type": "function", "function": {"name": "cancel_order"}} if forced else "auto"
    )
