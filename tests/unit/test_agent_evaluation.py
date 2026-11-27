import json
from datetime import datetime

from ai_ecosystem.bench.agent_eval import evaluate
from ai_ecosystem.intelligence.models.providers import (
    MockModelProvider,
    ModelCapabilities,
    ModelResponse,
    ModelToolCall,
)
from ai_ecosystem.intelligence.router.router import ProviderProfile


def scripted(request):
    if "Check whether" in request.system:
        return ModelResponse(text='{"supported":true,"reason":"Fixture supports answer"}')
    goal = json.loads(request.prompt)["continue_original_task"]
    observed = [m for m in request.messages if m.role == "tool"]
    if "First call" in goal:
        topic = "wrong" if not observed else "Nimbus"
        if len(observed) < 2:
            return ModelResponse(
                tool_calls=[
                    ModelToolCall(id="lookup", name="eval.lookup", arguments={"topic": topic})
                ]
            )
        return ModelResponse(text="NIM-42")
    if "today" in goal:
        if not observed:
            return ModelResponse(
                tool_calls=[ModelToolCall(id="date", name="system.date", arguments={})]
            )
        return ModelResponse(text=datetime.now().astimezone().date().isoformat())
    if "name" in goal or "Mira" in goal:
        return ModelResponse(text="Mira")
    if "Create" in goal:
        if not observed:
            return ModelResponse(
                tool_calls=[
                    ModelToolCall(
                        id="write", name="eval.write", arguments={"text": "expected artifact"}
                    )
                ]
            )
        return ModelResponse(text="Created and checked the report.")
    if "Web search" in goal:
        if not observed:
            return ModelResponse(tool_calls=[
                ModelToolCall(id="web", name="web.search", arguments={"query": "Nimbus color"})
            ])
        return ModelResponse(text="Nimbus is blue. https://evidence.test/nimbus")
    if "Research" in goal or "What color" in goal:
        if not observed:
            return ModelResponse(
                tool_calls=[ModelToolCall(id="research", name="eval.research", arguments={})]
            )
        return ModelResponse(text="Nimbus is blue. https://evidence.test/nimbus")
    if not observed:
        return ModelResponse(
            tool_calls=[
                ModelToolCall(id="lookup", name="eval.lookup", arguments={"topic": "Nimbus"})
            ]
        )
    return ModelResponse(text="NIM-42")


def use_model(monkeypatch, handler):
    monkeypatch.setattr(
        "ai_ecosystem.bench.agent_eval.OllamaModelProvider",
        lambda _: MockModelProvider(
            "eval", ModelCapabilities(tool_calling=True, context_length=8192), handler=handler
        ),
    )


def test_evaluation_checks_actual_recovery_sequence_artifact_and_citations(monkeypatch):
    use_model(monkeypatch, scripted)
    report = evaluate("fixture", timeout=20)
    assert report["total"] == 9
    assert report["passed"] == 9, [
        {k: c[k] for k in ("case", "reply", "trace", "verification")}
        for c in report["cases"]
        if not c["passed"]
    ]
    recovery = next(c for c in report["cases"] if c["case"] == "recovery")
    assert [c["arguments"]["topic"].lower() for c in recovery["trace"]] == ["wrong", "nimbus"]
    artifact = next(c for c in report["cases"] if c["case"] == "artifact")
    assert artifact["verification"] == "ARTIFACT_CHECKED"
    assert all(c["inference_usage"]["requests"] > 0 for c in report["cases"])


def test_recovery_cannot_pass_by_repeating_a_previously_known_answer(monkeypatch):
    def skips_recovery(request):
        if "First call" in request.system:
            return ModelResponse(text="NIM-42")
        return scripted(request)

    use_model(monkeypatch, skips_recovery)
    report = evaluate("fixture", timeout=20)
    recovery = next(c for c in report["cases"] if c["case"] == "recovery")
    assert recovery["passed"] is False
    assert recovery["trace"] == []


def test_selected_provider_agent_check_runs_synthetic_tool_cases_only():
    provider = MockModelProvider(
        "selected", ModelCapabilities(tool_calling=True, context_length=8192), handler=scripted
    )
    report = evaluate(
        "selected-model", timeout=20, case_names={"clock", "observation"},
        provider_override=provider, provider_profile=ProviderProfile(local=True),
    )
    assert report["passed"] == report["total"] == 2
    assert {case["case"] for case in report["cases"]} == {"clock", "observation"}
    assert all(case["calls"] == 1 for case in report["cases"])


def test_explicit_web_evaluation_rejects_claim_without_search(monkeypatch):
    def unsupported(request):
        if "Check whether" in request.system:
            return scripted(request)
        return ModelResponse(text="Nimbus is blue.")

    use_model(monkeypatch, unsupported)
    report = evaluate("fixture", timeout=20, case_names={"explicit_web"})
    assert report["passed"] == 0
    assert report["cases"][0]["status"] == "FAILED"
    assert report["cases"][0]["trace"] == []
