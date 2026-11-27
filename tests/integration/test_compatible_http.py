"""Real loopback HTTP provider protocol; only synthetic credentials and responses."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ai_ecosystem.intelligence.models.compatible import CompatibleSettings, CompatibleModelProvider, discover_models
from ai_ecosystem.intelligence.models.providers import ModelRequest, ModelMessage, ModelToolDefinition


def test_discovery_native_calls_and_streaming_use_actual_http_without_credential_leak(monkeypatch):
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_GET(self):
            assert self.path == "/v1/models"
            assert self.headers.get("Authorization") == "Bearer fixture-only-credential"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"data":[{"id":"fixture-model"}]}')
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(body)
            self.send_response(200)
            self.end_headers()
            if body.get("stream"):
                for delta in ("Hello ", "fixture"):
                    self.wfile.write(('data: ' + json.dumps({"choices":[{"delta":{"content":delta}}]}) + '\n\n').encode())
                    self.wfile.flush()
                self.wfile.write(b'data: [DONE]\n\n')
            else:
                wire_name = body["tools"][0]["function"]["name"]
                assert "." not in wire_name
                self.wfile.write(json.dumps({"choices": [{"message": {"content": None, "tool_calls": [
                    {"id": "c", "function": {"name": wire_name, "arguments": "{}"}},
                ]}}]}).encode())
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("FIXTURE_HTTP_KEY", "fixture-only-credential")
    settings = CompatibleSettings(endpoint=f"http://127.0.0.1:{server.server_port}/v1", model="fixture-model", api_key_env="FIXTURE_HTTP_KEY")
    try:
        assert discover_models(settings)["models"] == ["fixture-model"]
        provider = CompatibleModelProvider(settings)
        native = provider.complete(ModelRequest(
            messages=[ModelMessage(role="user", content="Read the clock")],
            tools=[ModelToolDefinition(name="system.date", parameters={"type": "object"})],
        ))
        assert native.tool_calls[0].name == "system.date"
        chunks = []
        streamed = provider.complete(ModelRequest(prompt="Say hello", on_text=chunks.append))
        assert chunks == ["Hello ", "fixture"] and streamed.text == "Hello fixture"
        assert "fixture-only-credential" not in json.dumps(requests)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
