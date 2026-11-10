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
