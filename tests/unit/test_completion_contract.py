import json

import pytest

from ai_ecosystem.agent.orchestrator.conversation import ConversationAgent
from ai_ecosystem.core.persistence.conversations import ConversationStore
from ai_ecosystem.core.runtime import AgentRuntime
from ai_ecosystem.interface.api import RuntimeAPI, ApiError
from ai_ecosystem.intelligence.models.providers import (
    MockModelProvider,
    ModelCapabilities,
    ModelResponse,
)
from ai_ecosystem.intelligence.router.router import ModelRouter, ProviderProfile
from ai_ecosystem.tools import ToolRegistry, ToolRunner, GrantAllAuthorizer


def test_declared_artifact_criteria_override_model_success_claim(tmp_path):
    runtime = AgentRuntime(str(tmp_path / "checks.db"))
    store, router, registry = ConversationStore(runtime.db), ModelRouter(), ToolRegistry()
    router.register(
        MockModelProvider(
            "local",
            ModelCapabilities(context_length=8192, tool_calling=True),
            handler=lambda _: ModelResponse(text="I completed it."),
        ),
        ProviderProfile(provider_id="local", local=True),
    )
    agent = ConversationAgent(
        runtime,
        router,
        registry,
        ToolRunner(registry, GrantAllAuthorizer()),
        store,
        workspace=str(tmp_path),
    )
    api = RuntimeAPI(runtime, conversations=store)
    criteria = [{"kind": "artifact", "path": "report.txt", "contains": "expected"}]
    task = api.create_task("Prepare report", success_criteria=criteria)
    result = agent.run_task(task["task_id"])
    assert result.status == "FAILED" and result.verification_status == "CRITERIA_FAILED"
    assert runtime.db.query("SELECT COUNT(*) FROM verifications")[0][0] == 1
    (tmp_path / "report.txt").write_text("expected contents")
    task = api.create_task("Check report", success_criteria=criteria)
    result = agent.run_task(task["task_id"])
    assert result.status == "COMPLETED" and result.verification_status == "ARTIFACT_CHECKED"
    runtime.shutdown()


def test_criteria_reject_commands_and_credentials_before_task_creation(tmp_path):
    runtime = AgentRuntime(str(tmp_path / "checks.db"))
    api = RuntimeAPI(runtime, context_guard=lambda text: "private-marker" in text)
    for criterion in (
        {"kind": "test_command", "command": ["run"]},
        {"kind": "artifact", "path": "../outside"},
        {"kind": "artifact", "path": "a", "contains": "private-marker"},
    ):
        with pytest.raises(ApiError):
            api.create_task("Check", success_criteria=[criterion])
    assert runtime.tasks_repo.list() == []
    runtime.shutdown()


def test_completion_reads_one_bounded_snapshot_instead_of_unbounded_read_text(tmp_path, monkeypatch):
    from pathlib import Path
    from ai_ecosystem.agent.orchestrator.completion import check_completion
    runtime = AgentRuntime(str(tmp_path / "snapshot.db"))
    (tmp_path / "report.txt").write_text("expected")
    from ai_ecosystem.security.file_snapshot import read_snapshot
    assert read_snapshot(str(tmp_path), "report.txt") == b"expected"
    monkeypatch.setattr(Path, "read_text", lambda *a, **k: pytest.fail("Unbounded read_text must not be used"))
    result = check_completion(runtime, "t", [{"path": "report.txt", "contains": "expected"}], str(tmp_path))
    assert result.status.value == "PASSED"
    runtime.shutdown()


def test_file_snapshot_detects_same_size_rewrite_with_restored_mtime(tmp_path, monkeypatch):
    import os
    from ai_ecosystem.security.file_snapshot import read_snapshot
    path = tmp_path / "raced.txt"
    path.write_bytes(b"before")
    stamp = path.stat()
    original = os.fdopen
    original_fstat = os.fstat
    descriptor_stamp = None
    rewritten = False

    def stable_fstat(fd):
        nonlocal descriptor_stamp
        if descriptor_stamp is None:
            descriptor_stamp = original_fstat(fd)
        return descriptor_stamp

    class RewriteDuringRead:
        def __init__(self, stream): self.stream = stream
        def __enter__(self): return self
        def __exit__(self, *args): self.stream.close()
        def read(self, limit):
            nonlocal rewritten
            data = self.stream.read(limit)
            if not rewritten:
                path.write_bytes(b"after!")
                os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                rewritten = True
            return data
    monkeypatch.setattr(os, "fdopen", lambda *a, **k: RewriteDuringRead(original(*a, **k)))
    monkeypatch.setattr(os, "fstat", stable_fstat)
    with pytest.raises(ValueError, match="changed"):
        read_snapshot(str(tmp_path), "raced.txt")


def test_inference_status_endpoint_returns_only_content_free_records(tmp_path):
    from ai_ecosystem.interface.server import LocalHttpServer
    from ai_ecosystem.interface import ApiClient
    from ai_ecosystem.agent.orchestrator.inference import InferenceJournal
    from ai_ecosystem.intelligence.models.providers import ModelRequest

    runtime = AgentRuntime(str(tmp_path / "checks.db"))
    api = RuntimeAPI(runtime)
    task = api.create_task("hello")
    journal = InferenceJournal(runtime.db)
    journal.begin(task["task_id"], "s", "action", ModelRequest(prompt="private text"))
    server = LocalHttpServer(api, auth_token="test-auth").start()
    try:
        client = ApiClient(server.url, auth_token="test-auth")
        response = client.get(f"/tasks/{task['task_id']}/inference")
        assert response["attempts"][0]["status"] == "QUEUED"
        assert "private text" not in json.dumps(response)
    finally:
        server.stop()
        runtime.shutdown()


def test_completion_checks_hash_and_json_structure_independently(tmp_path):
    import hashlib
    from ai_ecosystem.agent.orchestrator.completion import BoundedArtifactStrategy, criteria_data
    from ai_ecosystem.agent.verifier.strategies import VerificationTarget
    path = tmp_path / "report.json"
    data = b'{"count":3}'
    path.write_bytes(data)
    criterion = {"path": "report.json", "expected_sha256": hashlib.sha256(data).hexdigest(),
        "json_schema": {"type": "object", "required": ["count"], "properties": {"count": {"type": "integer", "minimum": 2}}}}
    params = criteria_data([criterion])[0]
    strategy, target = BoundedArtifactStrategy(), VerificationTarget(root=str(tmp_path))
    assert strategy.check(target, params).passed
    path.write_text('{"count":1}')
    assert not strategy.check(target, params).passed
    params["expected_sha256"] = ""
    assert not strategy.check(target, params).passed


def test_completion_schema_cannot_trigger_network_or_regex_validation():
    from ai_ecosystem.agent.orchestrator.completion import criteria_data
    for schema in ({"$ref": "https://example.invalid/schema"}, {"pattern": "(a+)+$"}):
        with pytest.raises(ValueError):
            criteria_data([{"path": "report.json", "json_schema": schema}])
