import asyncio
import threading
import time

from fastapi.testclient import TestClient

from app.config.settings import clear_settings_cache
from app.main import create_app


def wait_for_run(client, run_id, user_id="alice"):
    for _ in range(100):
        result = client.get(f"/api/v1/policy/runs/{run_id}", params={"user_id": user_id})
        assert result.status_code == 200
        body = result.json()
        if body["status"] != "running":
            return body
        time.sleep(0.02)
    raise AssertionError("policy task did not finish")


def test_policy_run_status_and_resume_api(tmp_path, monkeypatch):
    monkeypatch.setenv("POLICY_CHECKPOINT_PATH", str(tmp_path / "checkpoints.sqlite3"))
    clear_settings_cache()
    with TestClient(create_app()) as client:
        started = client.post(
            "/api/v1/policy/runs", json={"message": "退货政策", "user_id": "alice"}
        )
        assert started.status_code == 202
        body = started.json()
        run_id = body["run_id"]
        body = wait_for_run(client, run_id)
        assert body["status"] == "completed"
        status = client.get(f"/api/v1/policy/runs/{run_id}", params={"user_id": "alice"})
        assert status.json()["checkpoint_id"]
        assert status.json()["result"]["answer"]
        assert (
            client.get(f"/api/v1/policy/runs/{run_id}", params={"user_id": "bob"}).status_code
            == 404
        )
        resumed = client.post(f"/api/v1/policy/runs/{run_id}/resume", json={"user_id": "alice"})
        assert resumed.json()["result"] == body["result"]
        assert (
            client.post(f"/api/v1/policy/runs/{run_id}/resume", json={"user_id": "bob"}).status_code
            == 404
        )
        assert client.get(f"/api/v1/policy/runs/{run_id}").status_code == 422
        rejected = client.post("/api/v1/policy/runs", json={"message": "取消订单 ORD10003"})
        assert wait_for_run(client, rejected.json()["run_id"], "anonymous")["status"] == "rejected"
        assert (
            client.post(
                f"/api/v1/policy/runs/{run_id}/resume",
                json={"user_id": "alice", "message": "取消订单 ORD10003"},
            ).status_code
            == 422
        )


def test_policy_feature_can_be_disabled(monkeypatch):
    monkeypatch.setenv("POLICY_CHECKPOINT_ENABLED", "false")
    clear_settings_cache()
    with TestClient(create_app()) as client:
        assert client.post("/api/v1/chat", json={"message": "你好"}).status_code == 200
        assert client.post("/api/v1/policy/runs", json={"message": "退货政策"}).status_code == 400


def test_api_exposes_run_id_before_failure_and_recovers_after_restart(tmp_path, monkeypatch):
    import app.agents.graph as graph_module
    from app.agents.nodes.generate import generate_node

    async def fail(*args, **kwargs):
        raise RuntimeError("injected generation failure")

    monkeypatch.setenv("POLICY_CHECKPOINT_PATH", str(tmp_path / "checkpoints.sqlite3"))
    monkeypatch.setattr(graph_module, "generate_node", fail)
    clear_settings_cache()
    with TestClient(create_app()) as client:
        started = client.post(
            "/api/v1/policy/runs", json={"message": "退货政策", "user_id": "alice"}
        )
        assert started.status_code == 202
        run_id = started.json()["run_id"]
        failed = wait_for_run(client, run_id)
        assert failed["status"] == "failed"
        assert failed["resumable"]
        assert failed["next_nodes"] == ["generate_answer"]

    monkeypatch.setattr(graph_module, "generate_node", generate_node)
    clear_settings_cache()
    with TestClient(create_app()) as restarted:
        response = restarted.post(f"/api/v1/policy/runs/{run_id}/resume", json={"user_id": "alice"})
        assert response.status_code == 200
        assert response.json()["status"] == "completed"
        assert response.json()["result"]["answer"]


def test_submission_returns_id_while_generation_is_still_running(tmp_path, monkeypatch):
    import app.agents.graph as graph_module
    from app.agents.nodes.generate import generate_node

    entered, release = threading.Event(), threading.Event()

    async def blocked_generation(*args, **kwargs):
        entered.set()
        while not release.is_set():
            await asyncio.sleep(0.01)
        return await generate_node(*args, **kwargs)

    monkeypatch.setenv("POLICY_CHECKPOINT_PATH", str(tmp_path / "checkpoints.sqlite3"))
    monkeypatch.setattr(graph_module, "generate_node", blocked_generation)
    clear_settings_cache()
    with TestClient(create_app()) as client:
        try:
            submitted = client.post(
                "/api/v1/policy/runs", json={"message": "退货政策", "user_id": "alice"}
            )
            assert submitted.status_code == 202
            run_id = submitted.json()["run_id"]
            assert entered.wait(timeout=2)
            running = client.get(f"/api/v1/policy/runs/{run_id}", params={"user_id": "alice"})
            assert running.json()["status"] == "running"
            assert running.json()["result"] is None
        finally:
            release.set()
        assert wait_for_run(client, run_id)["status"] == "completed"
