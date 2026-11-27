import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from ai_ecosystem.agent.executor.cancellation import CancellationToken
from ai_ecosystem.agent.orchestrator.inference import (
    InferenceBudget,
    InferenceJournal,
    InferenceLimits,
    InferenceRuntime,
    fit_request,
    prompt_tokens,
)
from ai_ecosystem.core.runtime import AgentRuntime
from ai_ecosystem.intelligence.models.providers import (
    MockModelProvider,
    ModelCapabilities,
    ModelMessage,
    ModelRequest,
    ModelResponse,
)
from ai_ecosystem.intelligence.router.router import ModelRouter, ProviderProfile


def configured(tmp_path, handler, **limits):
    runtime = AgentRuntime(str(tmp_path / "inference.db"))
    router = ModelRouter()
    provider = MockModelProvider("test", ModelCapabilities(context_length=8192), handler=handler)
    router.register(provider, ProviderProfile(provider_id="test", local=True))
    journal = InferenceJournal(runtime.db)
    inference = InferenceRuntime(
        router,
        journal,
        "task",
        "session",
        CancellationToken().child(10),
        InferenceLimits(**limits),
    )
    return runtime, provider, journal, inference


def test_complete_request_counts_system_schema_and_history():
    short = ModelRequest(prompt="hello", max_tokens=128)
    large = short.model_copy(
        update={
            "system": "system rules " * 1000,
            "response_schema": {"enum": ["schema value " * 1000]},
            "messages": [ModelMessage(role="user", content="history " * 1000)],
        }
    )
    assert prompt_tokens(large) > prompt_tokens(short) + 5000
    with pytest.raises(ValueError, match="context"):
        fit_request(large, 2048)


def test_output_is_reserved_from_the_actual_assembled_request():
    request = ModelRequest(system="s" * 2100, prompt="hi", max_tokens=2000)
    fitted = fit_request(request, 2048)
    assert fitted.max_tokens < request.max_tokens
    assert prompt_tokens(fitted) + fitted.max_tokens + 64 <= 2048


def test_journal_records_usage_and_hashes_without_prompt_or_response(tmp_path):
    secret = "never-persist-this-private-content"
    runtime, _, journal, inference = configured(
        tmp_path, lambda _: ModelResponse(text=secret, input_tokens=123, output_tokens=9)
    )
    assert inference.invoke(ModelRequest(prompt=secret), stage="action").text == secret
    rows = journal.attempts("task")
    assert rows[0]["status"] == "COMPLETED"
    assert rows[0]["input_tokens"] == 123 and rows[0]["output_tokens"] == 9
    assert rows[0]["usage_source"] == "provider"
    assert len(rows[0]["request_hash"]) == 64
    assert secret not in json.dumps(rows)
    assert inference.budget.snapshot()["total_tokens"] == 132
    runtime.shutdown()


def test_auxiliary_requests_obey_context_limit_before_dispatch(tmp_path):
    runtime, provider, journal, inference = configured(tmp_path, lambda _: pytest.fail("overflow"))
    with pytest.raises(ValueError, match="context"):
        inference.invoke(ModelRequest(prompt="x" * 40000), stage="review")
    assert not provider.calls
    assert journal.attempts("task")[0]["status"] == "REJECTED"
    runtime.shutdown()


def test_remote_inference_treats_schema_fields_as_metadata_but_checks_actual_values(tmp_path):
    from ai_ecosystem.core.errors import NoSuitableModelError
    from ai_ecosystem.intelligence.models.providers import ModelToolCall, ModelToolDefinition
    from ai_ecosystem.security.data_policy import DataClass

    runtime, provider, journal, inference = configured(tmp_path, lambda _: ModelResponse(text="ok"))
    inference.router.register(
        provider, ProviderProfile(provider_id=provider.provider_id, local=False, trusted=True,
                                  data_classes={DataClass.PERSONAL})
    )
    note = ModelToolDefinition(name="agent.note", parameters={
        "type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"],
    })
    try:
        assert inference.invoke(ModelRequest(prompt="Find a file", tools=[note])).text == "ok"
        exposed_credential = note.model_copy(update={"description": "gsk_SyntheticFixtureSecret123456"})
        with pytest.raises(NoSuitableModelError):
            inference.invoke(ModelRequest(prompt="Find a file", tools=[exposed_credential]))
        exposed_example = note.model_copy(update={"parameters": {
            "type": "object", "properties": {"key": {"type": "object",
            "examples": [{"password": "plain-value"}]}},
        }})
        with pytest.raises(NoSuitableModelError):
            inference.invoke(ModelRequest(prompt="Find a file", tools=[exposed_example]))
        call = ModelToolCall(id="fixture", name=note.name, arguments={"password": "plain-value"})
        with pytest.raises(NoSuitableModelError):
            inference.invoke(ModelRequest(messages=[ModelMessage(role="assistant", tool_calls=[call])]))
        assert len(provider.calls) == 1
        assert [row["status"] for row in journal.attempts("task")] == ["COMPLETED"] + ["REJECTED"] * 3
    finally:
        runtime.shutdown()


def test_request_limit_is_shared_with_child_inference(tmp_path):
    runtime, provider, journal, inference = configured(tmp_path, lambda _: ModelResponse(text="ok"))
    inference.budget = InferenceBudget(max_requests=1, max_tokens=10000)
    child = InferenceRuntime(
        inference.router,
        journal,
        "child",
        "child-session",
        inference.token,
        inference.limits,
        budget=inference.budget,
    )
    inference.invoke(ModelRequest(prompt="parent"), stage="action")
    with pytest.raises(RuntimeError, match="budget"):
        child.invoke(ModelRequest(prompt="child"), stage="action")
    assert len(provider.calls) == 1
    runtime.shutdown()


def test_timeout_is_durable_and_late_response_does_not_change_status(tmp_path):
    done = threading.Event()

    def slow(_):
        time.sleep(0.35)
        done.set()
        return ModelResponse(text="late", input_tokens=10, output_tokens=2)

    runtime, _, journal, inference = configured(tmp_path, slow, action_timeout_s=0.2)
    with pytest.raises(RuntimeError, match="deadline"):
        inference.invoke(ModelRequest(prompt="hello"), stage="action")
    assert journal.attempts("task")[0]["status"] == "TIMED_OUT"
    assert done.wait(2)
    time.sleep(0.03)
    assert journal.attempts("task")[0]["status"] == "TIMED_OUT"
    assert journal.attempts("task")[0]["late_completion"] is True
    runtime.shutdown()


def test_local_provider_capacity_is_shared_across_invokers(tmp_path):
    active, maximum = [0], [0]
    lock = threading.Lock()

    def model(_):
        with lock:
            active[0] += 1
            maximum[0] = max(maximum[0], active[0])
        time.sleep(0.025)
        with lock:
            active[0] -= 1
        return ModelResponse(text="ok")

    runtime, _, journal, inference = configured(tmp_path, model)
    other = InferenceRuntime(
        inference.router,
        journal,
        "child",
        "c",
        inference.token,
        inference.limits,
        budget=inference.budget,
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(
            pool.map(
                lambda inv: inv.invoke(ModelRequest(prompt="hello"), stage="action"),
                [inference, other],
            )
        )
    assert maximum[0] == 1
    runtime.shutdown()


def test_finish_time_is_reserved_and_auxiliary_calls_cannot_consume_it(tmp_path):
    runtime, _, _, inference = configured(tmp_path, lambda _: ModelResponse(text="ok"))
    inference.token = CancellationToken().child(0.5)
    inference.finish_reserve_s = 1
    assert inference.should_finish
    with pytest.raises(RuntimeError, match="reserved"):
        inference.invoke(ModelRequest(prompt="query"), stage="query")
    assert inference.invoke(ModelRequest(prompt="answer"), stage="synthesis").text == "ok"
    runtime.shutdown()


def test_child_cannot_spend_root_finishing_request_or_token_reserve(tmp_path):
    runtime, _, journal, inference = configured(tmp_path, lambda _: ModelResponse(text="ok"))
    inference.budget = InferenceBudget(max_requests=4, max_tokens=4000, root_task_id="task")
    child = InferenceRuntime(
        inference.router,
        journal,
        "child",
        "c",
        inference.token,
        inference.limits,
        budget=inference.budget,
    )
    child.invoke(ModelRequest(prompt="work", max_tokens=128), stage="action")
    child.invoke(ModelRequest(prompt="work", max_tokens=128), stage="action")
    with pytest.raises(RuntimeError, match="budget"):
        child.invoke(ModelRequest(prompt="child answer", max_tokens=128), stage="synthesis")
    assert (
        inference.invoke(ModelRequest(prompt="root answer", max_tokens=128), stage="synthesis").text
        == "ok"
    )
    assert (
        inference.invoke(ModelRequest(prompt="review", max_tokens=128), stage="review").text == "ok"
    )
    runtime.shutdown()


def test_missing_provider_usage_side_is_estimated_not_free(tmp_path):
    runtime, _, _, inference = configured(
        tmp_path, lambda _: ModelResponse(text="answer", input_tokens=0, output_tokens=2)
    )
    request = ModelRequest(prompt="context " * 100, max_tokens=128)
    inference.invoke(request, stage="action")
    usage = inference.budget.snapshot()
    assert usage["output_tokens"] == 2
    assert usage["estimated_tokens"] >= prompt_tokens(request)
    runtime.shutdown()


def test_restart_marks_inflight_inference_unknown_without_replaying(tmp_path):
    runtime, provider, journal, _ = configured(tmp_path, lambda _: pytest.fail("replay"))
    attempt = journal.begin("interrupted", "s", "action", ModelRequest(prompt="private"))
    journal.update(attempt, status="RUNNING")
    assert journal.recover_interrupted() == 1
    assert journal.attempts("interrupted")[0]["status"] == "INTERRUPTED_UNKNOWN"
    assert journal.attempts("interrupted")[0]["usage_source"] == "unknown"
    assert not provider.calls
    runtime.shutdown()


def test_synthesis_leaves_time_for_review(tmp_path):
    timeouts = []
    runtime, _, _, inference = configured(
        tmp_path,
        lambda request: timeouts.append(request.timeout_s) or ModelResponse(text="ok"),
        review_timeout_s=0.2,
    )
    inference.token = CancellationToken().child(0.5)
    inference.invoke(ModelRequest(prompt="answer"), stage="synthesis")
    assert timeouts[0] < 0.35
    inference.invoke(ModelRequest(prompt="review"), stage="review")
    runtime.shutdown()
