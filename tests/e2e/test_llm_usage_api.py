import json

import pytest
from fastapi.testclient import TestClient
from sse_starlette.sse import AppStatus

from app.config.settings import clear_settings_cache
from app.core.exceptions import LLMProviderError
from app.main import create_app
from app.providers.fake import FakeLLMProvider
from app.schemas.common import TokenUsage
from app.services.chat_service import ChatService


@pytest.fixture(autouse=True)
def isolate_sse_test_loop(monkeypatch):
    # Each TestClient owns a new loop; sse-starlette 2.x keeps this event globally.
    # Reset only the test-library shutdown signal, never the application's ledger.
    monkeypatch.setattr(AppStatus, "should_exit_event", None)


def test_offline_chat_and_sse_expose_zero_call_ledger(monkeypatch):
    monkeypatch.setenv("POLICY_CHECKPOINT_ENABLED", "false")
    clear_settings_cache()
    with TestClient(create_app()) as client:
        response = client.post("/api/v1/chat", json={"message": "你好"})
        assert response.status_code == 200
        data = response.json()
        assert data["llm_usage"]["logical_calls"] == 0
        assert data["llm_usage"]["trace_id"] == data["trace_id"]
        assert data["token_usage"] == data["llm_usage"]["known_tokens"]
        with client.stream("POST", "/api/v1/chat/stream", json={"message": "你好"}) as stream:
            events = [
                json.loads(line[5:].strip())
                for line in stream.iter_lines()
                if line.startswith("data:")
            ]
        answer = next(e["data"] for e in events if e["event"] == "answer")
        assert answer["llm_usage"]["logical_calls"] == 0
        assert answer["llm_usage"]["execution_id"] != data["llm_usage"]["execution_id"]


@pytest.mark.parametrize("exception,status", [(LLMProviderError, 503), (RuntimeError, 500)])
def test_error_responses_retain_observed_usage(monkeypatch, exception, status):
    async def failed_chat(self, request, *, trace_id):
        await FakeLLMProvider(
            usages=[TokenUsage(prompt_tokens=10, completion_tokens=1, total_tokens=11)]
        ).generate([])
        raise exception("synthetic failure after a paid response")

    monkeypatch.setenv("POLICY_CHECKPOINT_ENABLED", "false")
    monkeypatch.setattr(ChatService, "_chat", failed_chat)
    clear_settings_cache()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        response = client.post("/api/v1/chat", json={"message": "退货政策"})
        assert response.status_code == status
        assert response.json()["llm_usage"]["known_tokens"]["total_tokens"] == 11
        assert response.json()["llm_usage"]["logical_calls"] == 1
