import pytest

from ai_ecosystem.core.runtime import AgentRuntime
from ai_ecosystem.interface.api import ApiError, RuntimeAPI


def test_agent_check_is_explicit_and_strips_status_fields(tmp_path):
    runtime = AgentRuntime(str(tmp_path / "agent-check.db"))
    received = []
    api = RuntimeAPI(runtime, model_agent_checker=lambda settings: received.append(settings) or {
        "passed": 1, "total": 2, "cases": [], "scope": "synthetic"
    })
    try:
        assert api.check_model_agent({"provider": "ollama", "model": "fixture",
                                      "startup_error": "stale"})["passed"] == 1
        assert received == [{"provider": "ollama", "model": "fixture"}]
        with pytest.raises(ApiError, match="malformed_request"):
            api.check_model_agent("fixture")
    finally:
        runtime.shutdown()
