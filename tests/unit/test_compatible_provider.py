import json

import pytest

from ai_ecosystem.intelligence.models.providers import ModelRequest


def test_settings_allow_manual_ids_and_only_backend_credential_references():
    from ai_ecosystem.intelligence.models.compatible import CompatibleSettings
    settings = CompatibleSettings(endpoint="http://127.0.0.1:8080/v1", model="custom/model", auto_discover=False)
    assert settings.model == "custom/model" and settings.api_key_env == "OPENAI_API_KEY"
    assert "api_key" not in settings.model_dump()
    with pytest.raises(ValueError):
        CompatibleSettings(api_key="do-not-store-this")


@pytest.mark.parametrize("endpoint", ["http://example.com/v1", "https://user:pass@example.com/v1", "https://example.com/v1?key=value", "https://example.com/#fragment", "http://169.254.169.254/v1"])
def test_unsafe_endpoints_are_rejected(endpoint):
    from ai_ecosystem.intelligence.models.compatible import CompatibleSettings
    with pytest.raises(ValueError):
        CompatibleSettings(endpoint=endpoint)


def test_remote_models_require_explicit_operator_egress_permission():
    from ai_ecosystem.intelligence.models.compatible import CompatibleSettings, CompatibleModelProvider
    with pytest.raises(ValueError, match="remote"):
        CompatibleModelProvider(CompatibleSettings(endpoint="https://example.com/v1"))


def test_model_discovery_sorts_and_deduplicates_ids_without_exposing_credentials(monkeypatch):
    from ai_ecosystem.intelligence.models import compatible
    seen = []
    def transport(url, payload, headers, timeout):
        seen.append((url, payload, headers))
        return {"data": [{"id": "z"}, {"id": "a"}, {"id": "a"}]}
    monkeypatch.setenv("FIXTURE_MODEL_KEY", "synthetic-fixture-credential")
    monkeypatch.setattr(compatible, "request_json", transport)
    settings = compatible.CompatibleSettings(endpoint="http://127.0.0.1:8080/v1", api_key_env="FIXTURE_MODEL_KEY")
    result = compatible.discover_models(settings)
    assert result["models"] == ["a", "z"]
    assert seen[0][0].endswith("/v1/models") and seen[0][1] is None
    assert seen[0][2]["Authorization"] == "Bearer synthetic-fixture-credential"
    assert "synthetic-fixture-credential" not in json.dumps(result)


def test_compatible_chat_carries_schema_tool_usage_and_actual_timeout(monkeypatch):
    from ai_ecosystem.intelligence.models import compatible
    seen = []
    def transport(url, payload, headers, timeout):
        seen.append((url, payload, timeout))
        return {"choices": [{"message": {"content": '{"kind":"answer","answer":"Hello"}'}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 4, "completion_tokens": 6}}
    monkeypatch.setattr(compatible, "request_json", transport)
    provider = compatible.CompatibleModelProvider(compatible.CompatibleSettings(endpoint="http://127.0.0.1:8080/v1", model="manual-model"))
    response = provider.complete(ModelRequest(prompt="Hello", timeout_s=0.25, response_schema={"type": "object"}))
    assert response.input_tokens == 4 and response.output_tokens == 6
    assert seen[0][0].endswith("/chat/completions") and seen[0][2] == 0.25
    assert seen[0][1]["model"] == "manual-model"
    assert seen[0][1]["response_format"]["type"] == "json_object"


def test_groq_gpt_oss_uses_native_tool_aliases_without_parallel_calls(monkeypatch):
    import re

    from ai_ecosystem.core.errors import ModelOutputRejectedError
    from ai_ecosystem.intelligence.models import compatible
    from ai_ecosystem.intelligence.models.providers import ModelMessage, ModelToolCall, ModelToolDefinition

    canonical = "mcp.filesystem.revision.8_search_files"
    call = ModelToolCall(id="previous", name=canonical, arguments={"name": "a.seb"})
    responses = []

    def transport(_url, payload, _headers, _timeout):
        alias = payload["tools"][0]["function"]["name"]
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", alias) and alias != canonical
        assert payload["tool_choice"]["function"]["name"] == alias
        assert payload["messages"][0]["tool_calls"][0]["function"]["name"] == alias
        assert payload["parallel_tool_calls"] is False
        name = canonical if responses else alias
        responses.append(name)
        return {"choices": [{"message": {"tool_calls": [{"id": "next", "type": "function",
                "function": {"name": name, "arguments": '{"name":"b.seb"}'}}]}}]}

    monkeypatch.setattr(compatible, "read_groq_credential", lambda: "fixture-credential")
    monkeypatch.setattr(compatible, "request_json", transport)
    provider = compatible.CompatibleModelProvider(compatible.CompatibleSettings(
        provider="groq", model="openai/gpt-oss-20b", allow_remote=True, allow_personal=True,
    ))
    assert provider.prefers_native_tools
    assert provider.for_model("openai/gpt-oss-120b").prefers_native_tools
    assert not provider.for_model("other-groq-model").prefers_native_tools
    request = ModelRequest(
        messages=[ModelMessage(role="assistant", tool_calls=[call]),
                  ModelMessage(role="tool", tool_call_id="previous", content="fixture observation")],
        tools=[ModelToolDefinition(name=canonical, parameters={"type": "object"})],
        tool_choice={"type": "function", "function": {"name": canonical}},
    )
    result = provider.complete(request)
    assert result.tool_calls == [ModelToolCall(id="next", name=canonical, arguments={"name": "b.seb"})]
    assert request.messages[0].tool_calls[0].name == canonical
    with pytest.raises(ModelOutputRejectedError, match="not exposed"):
        provider.complete(request)


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("code", ["tool_use_failed", "json_validate_failed", "unknown"])
def test_compatible_rejections_use_fixed_messages_without_echoing_provider_output(monkeypatch, streaming, code):
    import httpx

    from ai_ecosystem.core.errors import ModelOutputRejectedError, ModelUnavailableError
    from ai_ecosystem.intelligence.models import compatible

    async def refuse(_request):
        return httpx.Response(400, json={"error": {
            "code": code, "message": "private-response-detail", "failed_generation": "sensitive-generation",
        }})

    monkeypatch.setattr(compatible, "MCPHTTPTransport", lambda _: httpx.MockTransport(refuse))
    url = "http://127.0.0.1:8080/v1/chat/completions"
    expected = ModelUnavailableError if code == "unknown" else ModelOutputRejectedError
    with pytest.raises(expected, match="HTTP 400") as error:
        if streaming:
            compatible.request_stream(url, {}, {}, 1, lambda _: pytest.fail("Failed response streamed"))
        else:
            compatible.request_json(url, {}, {}, 1)
    assert "private-response-detail" not in str(error.value)
    assert "sensitive-generation" not in str(error.value)


def test_inference_rejects_configured_credentials_in_prompts(monkeypatch):
    from ai_ecosystem.intelligence.models import compatible
    monkeypatch.setenv("FIXTURE_MODEL_KEY", "synthetic-fixture-credential")
    provider = compatible.CompatibleModelProvider(compatible.CompatibleSettings(endpoint="http://127.0.0.1:8080/v1", api_key_env="FIXTURE_MODEL_KEY"))
    with pytest.raises(Exception, match="[Cc]redential"):
        provider.complete(ModelRequest(prompt="repeat synthetic-fixture-credential"))


def test_escaped_credentials_and_unclassified_personal_chat_fail_closed(monkeypatch):
    from ai_ecosystem.intelligence.models.compatible import CompatibleSettings, CompatibleModelProvider
    key = 'fixture-quote"slash\\credential'
    monkeypatch.setenv("FIXTURE_MODEL_KEY", key)
    local = CompatibleModelProvider(CompatibleSettings(endpoint="http://127.0.0.1:8080/v1", api_key_env="FIXTURE_MODEL_KEY"))
    assert local.contains_credential(json.dumps({"text": key}))
    with pytest.raises(Exception, match="Credential"):
        local.complete(ModelRequest(prompt=key))
    remote = CompatibleModelProvider(CompatibleSettings(endpoint="https://example.com/v1", allow_remote=True))
    with pytest.raises(Exception, match="PERSONAL"):
        remote.complete(ModelRequest(prompt='Contact alice@example.test'))


def test_runtime_switches_provider_and_exposes_manual_discovery_without_credentials(tmp_path, monkeypatch):
    from ai_ecosystem.core.config import AppConfig
    from ai_ecosystem.interface.serve import build_stack
    from ai_ecosystem.intelligence.models import compatible
    monkeypatch.setattr("ai_ecosystem.interface.serve.list_ollama_models", lambda *_: [])
    monkeypatch.setattr(compatible, "request_json", lambda *args: {"data": [{"id": "custom-model"}]})
    stack = build_stack(AppConfig(db_path=str(tmp_path / "state.db"), api_port=0), workspace=str(tmp_path / "ws"))
    try:
        settings = {"provider": "openai-compatible", "endpoint": "http://127.0.0.1:8080/v1", "model": "manual-id", "auto_discover": False}
        saved = stack.api.update_model_settings(settings)
        assert saved["provider"] == "openai-compatible" and saved["model"] == "manual-id"
        assert stack.api.discover_models(settings)["models"] == ["custom-model"]
        assert stack.api.get_models()[0]["provider_id"] == "openai-compatible"
    finally:
        stack.runtime.shutdown()


@pytest.mark.parametrize("overrides", [
    {"endpoint": "https://example.test/v1"},
    {"api_key_env": "OPENAI_API_KEY"},
    {"api_key": "fixture-value"},
    {"model": "gsk_SyntheticFixture123456789"},
])
def test_groq_settings_pin_destination_and_reject_raw_keys(overrides):
    from ai_ecosystem.intelligence.models.compatible import CompatibleSettings

    with pytest.raises(ValueError):
        CompatibleSettings.model_validate({"provider": "groq", **overrides})


def test_groq_requires_key_and_consent_before_network_requests(monkeypatch):
    from ai_ecosystem.core.errors.exceptions import ModelUnavailableError
    from ai_ecosystem.intelligence.models import compatible

    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(compatible, "read_groq_credential", lambda: None)
    monkeypatch.setattr(compatible, "request_json", lambda *_: pytest.fail("Unexpected network request"))
    settings = compatible.CompatibleSettings(provider="groq")
    with pytest.raises(compatible.GroqConfigurationError, match="Allow connections"):
        compatible.discover_models(settings)
    settings.allow_remote = True
    with pytest.raises(compatible.GroqConfigurationError, match="GROQ_API_KEY"):
        compatible.discover_models(settings)
    monkeypatch.setenv("GROQ_API_KEY", "fixture-groq-key")
    provider = compatible.CompatibleModelProvider(settings)
    with pytest.raises(ModelUnavailableError, match="PERSONAL"):
        provider.complete(ModelRequest(prompt="private conversation"))


def test_groq_uses_saved_credential_and_role_keeps_the_same_snapshot(monkeypatch):
    from ai_ecosystem.intelligence.models import compatible

    monkeypatch.setenv("GROQ_API_KEY", "fixture-environment-value")
    monkeypatch.setattr(compatible, "read_groq_credential", lambda: "fixture-vault-value")
    settings = compatible.CompatibleSettings(provider="groq", model="chat", allow_remote=True)
    provider = compatible.CompatibleModelProvider(settings)
    monkeypatch.setattr(compatible, "read_groq_credential", lambda: "fixture-replaced-value")
    role = provider.for_model("review")
    assert role.settings.model == "review"
    assert role.headers()["Authorization"] == "Bearer fixture-vault-value"
    assert role.contains_credential("fixture-vault-value")
    assert compatible.CompatibleModelProvider(settings).headers()["Authorization"] == "Bearer fixture-replaced-value"


def test_runtime_discovers_groq_models_and_routes_chat_with_a_backend_key(tmp_path, monkeypatch):
    import time

    from ai_ecosystem.core.config import AppConfig
    from ai_ecosystem.interface.api import ApiError, ProviderConnectionError
    from ai_ecosystem.interface.serve import build_stack
    from ai_ecosystem.intelligence.models import compatible

    key = "fixture-groq-key"
    requests = []

    def transport(url, payload, headers, _timeout):
        assert headers["Authorization"] == f"Bearer {key}"
        requests.append((url, payload))
        if payload is None:
            return {"data": [{"id": "fixture-model"}, {"id": key}]}
        assert key not in json.dumps(payload)
        return {"choices": [{"message": {"content": '{"kind":"answer","answer":"Groq fixture reply"}'}}]}

    monkeypatch.setattr("ai_ecosystem.interface.serve.list_ollama_models", lambda *_: [])
    monkeypatch.setattr(compatible, "request_json", transport)
    monkeypatch.setattr(compatible, "read_groq_credential", lambda: None)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    stack = build_stack(AppConfig(db_path=str(tmp_path / "state.db"), api_port=0), workspace=str(tmp_path / "ws"))
    stack.server.start()
    try:
        settings = {"provider": "groq", "allow_remote": True}
        with pytest.raises(ProviderConnectionError, match="GROQ_API_KEY"):
            stack.api.discover_models(settings)
        with pytest.raises(ProviderConnectionError, match="GROQ_API_KEY"):
            stack.api.update_model_settings({**settings, "model": "fixture-model"})
        assert stack.api.get_model_settings()["provider"] == "ollama"
        monkeypatch.setenv("GROQ_API_KEY", key)
        assert stack.api.discover_models(settings) == {
            "provider": "groq", "endpoint": compatible.GROQ_ENDPOINT,
            "connected": True, "models": ["fixture-model"],
        }
        with pytest.raises(ApiError, match="Choose a Groq chat model"):
            stack.api.update_model_settings(settings)
        stack.api.update_model_settings({**settings, "model": "manual-id"})
        notice = stack.api.get_model_settings()["startup_error"]
        assert "Allow chat context to be sent to Groq" in notice
        with pytest.raises(ApiError, match="Allow chat context to be sent to Groq") as denied:
            stack.api.create_task("Hello")
        assert denied.value.code == "forbidden"
        assert stack.api.list_tasks() == []
        assert len(requests) == 1
        saved = stack.api.update_model_settings({**settings, "model": "manual-id", "allow_personal": True,
            "subagent_model": "subagent-id", "review_model": "review-id", "fallback_model": "fallback-id"})
        assert saved["api_key_env"] == "GROQ_API_KEY" and key not in json.dumps(saved)
        assert {item["provider_id"] for item in stack.api.get_models()} == {
            "groq", "groq:subagent", "groq:review", "groq:fallback",
        }
        task_id = stack.api.create_task("Hello")["task_id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and stack.api.get_task(task_id)["state"] not in {"COMPLETED", "FAILED"}:
            time.sleep(0.05)
        assert stack.api.get_task_result(task_id)["reply"] == "Groq fixture reply"
        assert [url for url, _ in requests] == [
            compatible.GROQ_ENDPOINT + "/models", compatible.GROQ_ENDPOINT + "/chat/completions",
        ]
        payload = requests[-1][1]
        assert payload["model"] == "manual-id" and payload["max_completion_tokens"] > 0
        assert "max_tokens" not in payload and payload["response_format"] == {"type": "json_object"}
    finally:
        stack.server.stop()
        stack.dispatcher.shutdown()
        stack.mcp.close()
        stack.runtime.shutdown()


def test_saved_groq_provider_restores_and_reports_missing_credentials(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from ai_ecosystem.core.config import AppConfig
    from ai_ecosystem.intelligence.models import compatible
    from ai_ecosystem.interface import serve
    from ai_ecosystem.interface.api import ApiError

    db = tmp_path / "runtime.db"
    config = AppConfig(db_path=str(db), api_port=0)
    key = "fixture-vault-key-for-restore"
    monkeypatch.setattr(compatible, "read_groq_credential", lambda: key)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(serve, "list_ollama_models", lambda *_: [])

    @contextmanager
    def running_stack():
        stack = serve.build_stack(config, workspace=str(tmp_path / "ws"))
        stack.server.start()
        try:
            yield stack
        finally:
            stack.server.stop()
            stack.dispatcher.shutdown()
            stack.mcp.close()
            stack.runtime.shutdown()

    requested = {
        "provider": "groq", "model": "fixture-chat", "subagent_model": "fixture-agent",
        "allow_remote": True, "allow_personal": True,
    }
    with running_stack() as stack:
        assert stack.api.get_model_settings()["settings_persisted"] is False
        with pytest.raises(ApiError, match="Invalid provider settings"):
            stack.api.update_model_settings({**requested, "model": key})
        assert not stack.runtime.db.query("SELECT value FROM meta WHERE key='model_settings'")
        saved = stack.api.update_model_settings({**requested, "if_unsaved": True})
        assert stack.api.update_model_settings({
            "provider": "ollama", "model": "stale", "if_unsaved": True,
        }) == saved
        [(row,)] = stack.runtime.db.query("SELECT value FROM meta WHERE key='model_settings'")
        assert json.loads(row) == saved
        assert key not in row

    def no_ollama_startup():
        pytest.fail("Startup should use the saved provider without initializing Ollama")

    monkeypatch.setattr(serve, "build_router", no_ollama_startup)
    with running_stack() as stack:
        assert stack.model_configured
        status = stack.api.get_model_settings()
        assert status == {**saved, "settings_persisted": True, "groq_credential_configured": True, "startup_error": ""}
        assert key not in json.dumps(status)
        assert [provider.provider_id for provider in stack.providers] == ["groq", "groq:subagent"]
        assert stack.providers[0].contains_credential(key)
        monkeypatch.setattr(compatible, "request_json", lambda *_: {"data": [{"id": "fixture-chat"}]})
        assert stack.api.discover_models(status)["models"] == ["fixture-chat"]
        stack.api.update_model_settings({**requested, "allow_personal": False})

    with running_stack() as stack:
        assert not stack.model_configured
        assert "Allow chat context to be sent to Groq" in stack.api.get_model_settings()["startup_error"]
        with pytest.raises(ApiError, match="Allow chat context to be sent to Groq"):
            stack.api.create_task("Hello")
        assert stack.api.list_tasks() == []
        assert stack.api.discover_models(stack.api.get_model_settings())["models"] == ["fixture-chat"]
        stack.api.update_model_settings(requested)

    monkeypatch.setattr(compatible, "read_groq_credential", lambda: None)
    with running_stack() as stack:
        status = stack.api.get_model_settings()
        assert status["provider"] == "groq" and status["model"] == "fixture-chat"
        assert status["groq_credential_configured"] is False
        assert "Enter your Groq API key" in status["startup_error"]
        assert not stack.model_configured and not stack.providers
        task_id = stack.api.create_task("Hello")["task_id"]
        assert stack.api.get_task_result(task_id)["error"] == status["startup_error"]
        monkeypatch.setattr(compatible, "read_groq_credential", lambda: key)
        assert stack.api.update_model_settings(requested) == saved
        assert stack.api.get_model_settings()["startup_error"] == ""


def test_pinned_transport_timeouts_are_redacted_model_errors(monkeypatch):
    import httpcore
    import httpx
    from ai_ecosystem.intelligence.models import compatible
    from ai_ecosystem.core.errors.exceptions import ModelTimeoutError
    async def fail(_):
        raise httpcore.ReadTimeout("synthetic-internal-detail")
    monkeypatch.setattr(compatible, "MCPHTTPTransport", lambda _: httpx.MockTransport(fail))
    with pytest.raises(ModelTimeoutError) as error:
        compatible.request_json("http://127.0.0.1:8080/v1/models", None, {}, 0.1)
    assert "synthetic-internal-detail" not in str(error.value)
