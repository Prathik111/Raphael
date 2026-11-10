"""Backend launcher: stack composition, dispatch, CORS (all local)."""

import time

import pytest

from ai_ecosystem.core.config import AppConfig
from ai_ecosystem.interface.serve import build_stack


@pytest.fixture(autouse=True)
def _no_ambient_model(monkeypatch):
    """Tests must never reach a real model from ambient environment."""
    monkeypatch.setattr("ai_ecosystem.interface.serve.list_ollama_models", lambda *_args: [])
    for var in ("AI_ECO_MODEL_ENDPOINT", "AI_ECO_MODEL_API_KEY", "AI_ECO_MODEL_NAME", "MODEL_ENDPOINT", "MODEL_NAME"):
        monkeypatch.delenv(var, raising=False)


def test_stack_serves_on_configured_loopback(tmp_path):
    config = AppConfig(db_path=str(tmp_path / "serve.db"), api_port=0)
    stack = build_stack(config, workspace=str(tmp_path / "ws"))
    server = stack.server.start()
    try:
        from ai_ecosystem.interface import ApiClient

        client = ApiClient(server.url)
        assert client.health() == {"status": "ok"}
        import urllib.request

        req = urllib.request.Request(
            server.url + "/health", headers={"Origin": "http://tauri.localhost"}
        )
        with urllib.request.urlopen(req) as response:
            assert (
                dict(response.headers).get("Access-Control-Allow-Origin")
                == "http://tauri.localhost"
            )
    finally:
        server.stop()
        stack.runtime.shutdown()


def _headers(base_url, path):
    import urllib.request

    with urllib.request.urlopen(base_url + path) as response:
        return {k.lower(): v for k, v in response.headers.items()}


def test_unconfigured_model_fails_tasks_loudly(tmp_path):
    config = AppConfig(db_path=str(tmp_path / "serve.db"), api_port=0)
    stack = build_stack(config, workspace=str(tmp_path / "ws"))
    try:
        assert stack.model_configured is False
        assert stack.agent._registry.get("agent.respond") is not None
        created = stack.api.create_task("do things")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            state = stack.api.get_task(created["task_id"])["state"]
            if state == "FAILED":
                break
            time.sleep(0.05)
        assert state == "FAILED"
        events = stack.api.get_task_events(created["task_id"])
        kinds = [e["type"] for e in events]
        assert "TaskCreated" in kinds and "TaskFailed" in kinds
        assert "Ollama" in str(events[-1]["payload"])
    finally:
        stack.runtime.shutdown()


def test_task_status_route(tmp_path):
    config = AppConfig(db_path=str(tmp_path / "serve.db"), api_port=0)
    stack = build_stack(config, workspace=str(tmp_path / "ws"))
    server = stack.server.start()
    try:
        from ai_ecosystem.interface import ApiClient

        client = ApiClient(server.url)
        created = client.submit("status probe")
        status = client.get(f"/tasks/{created['task_id']}/status")
        assert status["task_id"] == created["task_id"]
        assert "next" in status
    finally:
        server.stop()
        stack.runtime.shutdown()


def test_models_endpoint_empty_without_provider(tmp_path):
    config = AppConfig(db_path=str(tmp_path / "serve.db"), api_port=0)
    stack = build_stack(config, workspace=str(tmp_path / "ws"))
    try:
        assert stack.api.get_models() == []
    finally:
        stack.runtime.shutdown()


def test_high_risk_search_creates_visible_approval(tmp_path):
    from ai_ecosystem.core.models.enums import PermissionDecision

    stack = build_stack(AppConfig(db_path=str(tmp_path / "serve.db"), api_port=0), workspace=str(tmp_path / "ws"))
    try:
        tool = stack.agent._registry.get("web.search")
        call = stack.agent._registry.build_call("approval-probe", "web.search", {"query": "public topic", "max_results": 3})
        permission = stack.agent._runner._authorizer.authorize(call.task_id, tool, call)
        assert permission.decision is PermissionDecision.PENDING
        assert any(item["tool"] == "web.search" for item in stack.api.list_approvals())
    finally:
        stack.runtime.shutdown()


def test_result_endpoint_serves_persisted_summary(tmp_path):
    config = AppConfig(db_path=str(tmp_path / "serve.db"), api_port=0)
    stack = build_stack(config, workspace=str(tmp_path / "ws"))
    try:
        created = stack.api.create_task("do things")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if stack.api.get_task(created["task_id"])["state"] == "FAILED":
                break
            time.sleep(0.05)
        result = stack.api.get_task_result(created["task_id"])
        assert result["task_id"] == created["task_id"]
        assert result["status"] == "FAILED"
        assert "Ollama" in result["error"]
        assert result["reply"] == ""
    finally:
        stack.runtime.shutdown()


def test_result_unavailable_while_running(tmp_path):
    from ai_ecosystem.interface import ApiError

    config = AppConfig(db_path=str(tmp_path / "serve.db"), api_port=0)
    stack = build_stack(config, workspace=str(tmp_path / "ws"))
    try:
        created = stack.api.create_task("slow job")
        # Immediately: dispatch may not have finished; either a result
        # exists or the API says unavailable -- never a crash.
        try:
            result = stack.api.get_task_result(created["task_id"])
            assert result["task_id"] == created["task_id"]
        except ApiError as exc:
            assert exc.code == "unavailable"
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            state = stack.api.get_task(created["task_id"])["state"]
            if state in ("COMPLETED", "FAILED", "CANCELLED"):
                break
            time.sleep(0.05)
    finally:
        stack.runtime.shutdown()


def test_cancel_stops_dispatch_and_marks_task(tmp_path, monkeypatch):
    import ai_ecosystem.interface.serve as serve_module
    from ai_ecosystem.core.errors import ModelUnavailableError
    from ai_ecosystem.intelligence import MockModelProvider

    def slow_provider(_request):
        time.sleep(5)
        raise ModelUnavailableError("slow model down")

    provider = MockModelProvider("slow-mock", handler=slow_provider)
    router = serve_module.ModelRouter()
    router.register(provider, serve_module.ProviderProfile(provider_id="slow-mock", local=True))
    monkeypatch.setattr(serve_module, "build_router", lambda: (router, [provider], True))
    config = AppConfig(db_path=str(tmp_path / "serve.db"), api_port=0)
    stack = build_stack(config, workspace=str(tmp_path / "ws"))
    assert stack.model_configured is True
    server = stack.server.start()
    try:
        from ai_ecosystem.interface import ApiClient

        client = ApiClient(server.url)
        created = client.submit("cancel me")
        time.sleep(0.5)  # worker is blocked inside the model call
        cancelled = client.post(f"/tasks/{created['task_id']}/cancel")
        assert cancelled["cancellation_requested"] is True
        # Worker settles without resurrecting the task.
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            state = client.get(f"/tasks/{created['task_id']}")["state"]
            assert state != "COMPLETED", f"cancelled task claimed completion: {state}"
            try:
                result = client.get(f"/tasks/{created['task_id']}/result")
            except Exception:
                time.sleep(0.2)  # worker still inside the slow model call
                continue
            assert "cancel" in result["error"].lower()
            return
        raise AssertionError("no cancelled result persisted")
    finally:
        server.stop()
        stack.runtime.shutdown()


@pytest.mark.parametrize(("setting", "accepted", "rejected"), [
    ("auto_save_personal_preferences", "I prefer concise answers.", "I prefer detailed answers."),
    ("auto_save_long_term_facts", "I use Windows 11.", "I use Ubuntu."),
])
def test_queue_overflow_rejected_with_429(tmp_path, monkeypatch, setting, accepted, rejected):
    from threading import Event

    import ai_ecosystem.interface.serve as serve_module
    from ai_ecosystem.interface import ApiClient, ApiError
    from ai_ecosystem.intelligence import MockModelProvider

    started, release = Event(), Event()
    run_task = serve_module.ConversationAgent.run_task

    def hold_turn(agent, task_id, *args, **kwargs):
        started.set()
        release.wait(10)
        return run_task(agent, task_id, *args, **kwargs)

    monkeypatch.setattr(serve_module.ConversationAgent, "run_task", hold_turn)
    provider = MockModelProvider("queue-mock")
    router = serve_module.ModelRouter()
    router.register(provider, serve_module.ProviderProfile(provider_id="queue-mock", local=True))
    monkeypatch.setattr(serve_module, "build_router", lambda: (router, [provider], True))
    config = AppConfig(
        db_path=str(tmp_path / "queue.db"), api_port=0, max_workers=1, max_queued_tasks=1
    )
    stack = build_stack(config, workspace=str(tmp_path / "ws"))
    server = stack.server.start()
    try:
        client = ApiClient(server.url)
        stack.api.memory_action("settings", {setting: True})
        client.submit(accepted)  # running
        assert started.wait(3)
        client.submit("job two")  # queued
        with pytest.raises(ApiError) as excinfo:
            client.submit(rejected)  # overflow
        assert excinfo.value.code == "queue_full"
        saved = stack.api.memory_action("list")["long_term"]
        assert [record["content"] for record in saved] == [accepted]
    finally:
        release.set()
        stack.dispatcher.shutdown(timeout_s=5)
        server.stop()
        stack.runtime.shutdown()


def test_restart_settles_stranded_tasks(tmp_path):
    """Tasks left non-terminal by a dead process fail honestly on boot."""
    from ai_ecosystem.core.runtime import AgentRuntime

    db_path = str(tmp_path / "restart.db")
    first = AgentRuntime(db_path)
    try:
        stranded, _ = first.manager.create_task("half done", "half done")
        done, _ = first.manager.create_task("finished", "finished")
        from ai_ecosystem.core.models.enums import TaskState

        first.manager.transition(done.id, TaskState.CANCELLED)
    finally:
        first.shutdown()
    config = AppConfig(db_path=db_path, api_port=0)
    stack = build_stack(config, workspace=str(tmp_path / "ws"))
    try:
        from ai_ecosystem.core.models.enums import TaskState

        assert stack.api.get_task(stranded.id)["state"] == "FAILED"
        assert stack.api.get_task(done.id)["state"] == "CANCELLED"
        failures = [e for e in stack.api.get_task_events(stranded.id) if e["type"] == "TaskFailed"]
        assert failures and "interrupted" in str(failures[-1]["payload"])
    finally:
        stack.runtime.shutdown()
