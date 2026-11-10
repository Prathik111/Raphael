import io
import json

from ai_ecosystem.intelligence.models.providers import ModelRequest


def test_ollama_streams_content_but_keeps_tools_until_complete(monkeypatch):
    from ai_ecosystem.intelligence.models import ollama
    chunks = [
        {"message": {"content": "Hello "}, "done": False},
        {"message": {"content": "world"}, "done": False},
        {"message": {"content": "", "tool_calls": [{"function": {"name": "read", "arguments": {"path": "a"}}}]}, "done": True, "eval_count": 2},
    ]
    body = "\n".join(json.dumps(c) for c in chunks).encode()
    monkeypatch.setattr(ollama, "_open_local", lambda *a, **kw: io.BytesIO(body))
    received = []
    request = ModelRequest(prompt="hello", on_text=received.append)
    assert "on_text" not in request.model_dump_json()
    result = ollama.OllamaModelProvider(ollama.OllamaSettings(model="fixture")).complete(request)
    assert received == ["Hello ", "world"]
    assert result.text == "Hello world" and result.tool_calls[0].name == "read"


def test_incomplete_ollama_stream_is_not_a_successful_response(monkeypatch):
    import pytest
    from ai_ecosystem.intelligence.models import ollama
    monkeypatch.setattr(ollama, "_open_local", lambda *a, **kw: io.BytesIO(b'{"message":{"content":"partial"},"done":false}\n'))
    with pytest.raises(Exception, match="stream"):
        ollama.OllamaModelProvider(ollama.OllamaSettings(model="fixture")).complete(ModelRequest(prompt="x", on_text=lambda _: None))


def test_ollama_does_not_read_past_protocol_completion(monkeypatch):
    from ai_ecosystem.intelligence.models import ollama
    class PersistentResponse:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def __iter__(self):
            yield b'{"message":{"content":"done"},"done":true}\n'
            raise AssertionError("Read past the done marker")
    monkeypatch.setattr(ollama, "_open_local", lambda *a, **k: PersistentResponse())
    result = ollama.OllamaModelProvider(ollama.OllamaSettings(model="fixture")).complete(ModelRequest(prompt="x", on_text=lambda _: None))
    assert result.text == "done"


def test_model_credential_window_covers_escaped_representations(monkeypatch):
    from ai_ecosystem.intelligence.models.compatible import CompatibleSettings, CompatibleModelProvider
    from ai_ecosystem.intelligence.router.router import ModelRouter, ProviderProfile
    key = 'quote"slash\\' * 140
    monkeypatch.setenv("STREAM_FIXTURE_KEY", key)
    router = ModelRouter()
    router.register(CompatibleModelProvider(CompatibleSettings(endpoint="http://127.0.0.1:8000/v1", api_key_env="STREAM_FIXTURE_KEY")), ProviderProfile(local=True))
    assert router.credential_window() >= len(json.dumps(key)[1:-1])


def test_sse_total_deadline_bounds_a_slow_active_stream(monkeypatch):
    import asyncio
    import httpx
    import pytest
    from ai_ecosystem.core.errors.exceptions import ModelTimeoutError
    from ai_ecosystem.intelligence.models import compatible
    class Drip(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(100):
                await asyncio.sleep(0.02)
                yield b'data: {"choices":[{"delta":{"content":"x"}}]}\n\n'
    async def handler(_):
        return httpx.Response(200, stream=Drip())
    monkeypatch.setattr(compatible, "MCPHTTPTransport", lambda _: httpx.MockTransport(handler))
    with pytest.raises(ModelTimeoutError):
        compatible.request_stream("http://127.0.0.1:8000/v1/chat/completions", {}, {}, 0.05, lambda _: None)


def test_long_mcp_credential_prefix_never_enters_live_drafts():
    from ai_ecosystem.core.runtime import AgentRuntime
    from ai_ecosystem.core.persistence.conversations import ConversationStore
    from ai_ecosystem.core.models.domain import Tool, ToolResult
    from ai_ecosystem.tools import ToolRegistry, ToolRunner, GrantAllAuthorizer
    from ai_ecosystem.intelligence.models.providers import MockModelProvider, ModelCapabilities, ModelResponse
    from ai_ecosystem.intelligence.router.router import ModelRouter, ProviderProfile
    from ai_ecosystem.agent.orchestrator.conversation import ConversationAgent
    runtime = AgentRuntime(":memory:")
    store, registry, router = ConversationStore(runtime.db), ToolRegistry(), ModelRouter()
    credential = "fake-mcp-private-value-" + "z" * 1400
    drafts = []
    task, _ = runtime.manager.create_task("Fixture", "Say hello")
    def model(request):
        for piece in (credential[:700], credential[700:]):
            request.on_text(piece)
            drafts.append(store.draft(task.id)["text"])
            registry.unregister("mcp.fixture")
        return ModelResponse(text="Safe final answer")
    router.register(MockModelProvider("fixture", ModelCapabilities(tool_calling=True), model), ProviderProfile(local=True))
    def guard(arguments):
        return "private" if credential in json.dumps(arguments) else None
    setattr(guard, "privacy_window", lambda: len(credential) + 10)  # noqa: B010 - fixture callable metadata
    registry.register(Tool(name="mcp.fixture", capabilities=["mcp-external"]), lambda _: ToolResult(success=True), argument_guard=guard)
    agent = ConversationAgent(runtime, router, registry, ToolRunner(registry, GrantAllAuthorizer()), store)
    try:
        assert agent.run_task(task.id).status == "COMPLETED"
        assert drafts == ["", ""]
        assert not store.draft(task.id)["text"]
    finally:
        runtime.shutdown()
