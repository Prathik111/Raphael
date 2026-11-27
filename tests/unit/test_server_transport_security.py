import pytest
import json
import urllib.error
import urllib.request

from ai_ecosystem.core.errors.exceptions import ModelMalformedError, ModelUnavailableError
from ai_ecosystem.interface.api import RuntimeAPI
from ai_ecosystem.interface.server import LocalHttpServer


class _Api:
    pass


def test_remote_bind_requires_tls_and_authentication():
    with pytest.raises(Exception):
        LocalHttpServer(_Api(), host="0.0.0.0", allow_remote=True, auth_token="strong-token")


@pytest.mark.parametrize(("error", "message"), [
    (ModelUnavailableError, "Ollama is unreachable. Start Ollama and check its endpoint."),
    (ModelMalformedError, "Ollama returned an invalid model list. Check that the endpoint is an Ollama server."),
    (RuntimeError, "internal error"),
])
def test_ollama_probe_reports_only_safe_diagnostics(error, message, caplog):
    def probe(_):
        raise error("private failure details")

    api = RuntimeAPI(runtime=None, ollama_checker=probe)
    server = LocalHttpServer(api, auth_token="fixture-token").start()
    try:
        req = urllib.request.Request(
            server.url + "/settings/model/discover", data=b'{"provider":"ollama"}',
            headers={"Authorization": "Bearer fixture-token", "Content-Type": "application/json"},
        )
        with pytest.raises(urllib.error.HTTPError) as failure:
            urllib.request.urlopen(req, timeout=5)
        with failure.value as response:
            assert response.code == 503
            assert json.load(response) == {"code": "unavailable", "message": message}
        assert "private failure details" not in caplog.text
    finally:
        server.stop()
