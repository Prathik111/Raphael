from ai_ecosystem.core.models.domain import Tool, ToolCall, ToolResult
from ai_ecosystem.core.runtime import AgentRuntime
from ai_ecosystem.tools import ToolRegistry, ToolRunner, GrantAllAuthorizer
from ai_ecosystem.tools.registry.execution_ledger import ExecutionLedger, ExecutionState
from ai_ecosystem.agent.orchestrator.progress import TurnProgress
from ai_ecosystem.intelligence.models.providers import ModelToolCall


def test_fresh_registered_read_reauthorizes_and_observes_new_state_after_restart(tmp_path):
    path = tmp_path / "value.txt"
    path.write_text("before")
    runtime = AgentRuntime(str(tmp_path / "state.db"))
    registry = ToolRegistry()
    registry.register(
        Tool(name="read", observation_only=True),
        lambda _: ToolResult(success=True, output=path.read_text()),
    )
    grants = []

    class Authorizer(GrantAllAuthorizer):
        def authorize(self, task_id, tool, call):
            grants.append(call.id)
            return super().authorize(task_id, tool, call)

    ledger = ExecutionLedger(runtime.db)
    first = ToolRunner(registry, Authorizer(), execution_ledger=ledger)
    assert first.run(ToolCall(task_id="task", tool="read")).output == "before"
    path.write_text("after")
    second = ToolRunner(registry, Authorizer(), execution_ledger=ExecutionLedger(runtime.db))
    assert second.run(ToolCall(task_id="task", tool="read")).output == "after"
    assert len(grants) == 2
    assert runtime.db.query("SELECT COUNT(*) FROM execution_observations")[0][0] == 2
    runtime.shutdown()


def test_unknown_prior_observation_blocks_automatic_refresh(tmp_path):
    runtime = AgentRuntime(str(tmp_path / "state.db"))
    registry, ledger = ToolRegistry(), ExecutionLedger(runtime.db)
    registry.register(Tool(name="read", observation_only=True), lambda _: ToolResult(success=True))
    runner = ToolRunner(registry, GrantAllAuthorizer(), execution_ledger=ledger)
    assert runner.run(ToolCall(task_id="t", tool="read")).success
    digest = runtime.db.query("SELECT action_hash FROM execution_observations")[0][0]
    ledger.transition(digest, ExecutionState.UNKNOWN)
    result = runner.run(ToolCall(task_id="t", tool="read"))
    assert not result.success and "reconcile" in result.error
    runtime.shutdown()


def test_external_tool_cannot_use_observation_metadata_to_bypass_replay(tmp_path):
    runtime = AgentRuntime(str(tmp_path / "state.db"))
    registry, ledger = ToolRegistry(), ExecutionLedger(runtime.db)
    calls = []
    registry.register(
        Tool(name="mcp.external", observation_only=True, capabilities=["mcp-external"]),
        lambda _: calls.append(1) or ToolResult(success=True),
        argument_guard=lambda _: None,
    )
    runner = ToolRunner(registry, GrantAllAuthorizer(), execution_ledger=ledger)
    assert runner.run(ToolCall(task_id="t", tool="mcp.external")).success
    assert not runner.run(ToolCall(task_id="t", tool="mcp.external")).success
    assert calls == [1]
    runtime.shutdown()


def test_progress_requests_new_registered_read_after_mutation():
    registry = ToolRegistry()
    registry.register(
        Tool(name="filesystem.read", observation_only=True), lambda _: ToolResult(success=True)
    )
    progress = TurnProgress("t", registry)
    read = ModelToolCall(id="read", name="filesystem.read", arguments={"path": "a"})
    progress.record(read, ToolResult(success=True, output="before"))
    progress.record(ModelToolCall(id="write", name="write", arguments={}), ToolResult(success=True))
    assert progress.previous(read) is None
    progress.record(read, ToolResult(success=True, output="after"))
    assert progress.previous(read).output == "after"
    assert progress.repeated(read)[1] is True


def test_mutating_actions_remain_reserved_across_runner_restart(tmp_path):
    runtime = AgentRuntime(str(tmp_path / "state.db"))
    registry = ToolRegistry()
    writes = []
    registry.register(Tool(name="write"), lambda _: writes.append(1) or ToolResult(success=True))
    for _ in range(2):
        runner = ToolRunner(
            registry, GrantAllAuthorizer(), execution_ledger=ExecutionLedger(runtime.db)
        )
        runner.run(ToolCall(task_id="t", tool="write"))
    assert writes == [1]
    runtime.shutdown()


def test_two_runners_cannot_claim_the_same_mutation(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from ai_ecosystem.core.persistence import Database
    import threading
    import time

    path = str(tmp_path / "race.db")
    runtime = AgentRuntime(path)
    other_db = Database(path)
    registry = ToolRegistry()
    barrier = threading.Barrier(2)
    writes = []
    registry.register(Tool(name="write"), lambda _: writes.append(1) or ToolResult(success=True))

    class ConcurrentAuthorizer(GrantAllAuthorizer):
        def authorize(self, task_id, tool, call):
            barrier.wait(timeout=2)
            return super().authorize(task_id, tool, call)

    ledgers = [ExecutionLedger(runtime.db), ExecutionLedger(other_db)]
    # Widen the pre-reservation race without replacing the atomic DB operation.
    for ledger in ledgers:
        get = ledger.get

        def delayed_get(digest, original=get):
            result = original(digest)
            if result is None:
                time.sleep(0.03)
            return result

        ledger.get = delayed_get
    runners = [ToolRunner(registry, ConcurrentAuthorizer(), execution_ledger=ledger) for ledger in ledgers]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda r: r.run(ToolCall(task_id="t", tool="write")), runners))
    assert writes == [1]
    assert sum(r.success for r in results) == 1
    other_db.close()
    runtime.shutdown()


def test_builtin_full_schema_rejects_extra_keys_and_nested_constraints_before_authorization():
    registry = ToolRegistry()
    registry.register(Tool(name="typed", input_schema={
        "type": "object", "additionalProperties": False,
        "required": ["payload"], "properties": {"payload": {
            "type": "object", "additionalProperties": False,
            "required": ["mode"], "properties": {"mode": {"enum": ["read"]}},
        }},
    }), lambda _: ToolResult(success=True))
    grants = []
    class Authorizer(GrantAllAuthorizer):
        def authorize(self, *args):
            grants.append(1)
            return super().authorize(*args)
    runner = ToolRunner(registry, Authorizer())
    for arguments in ({"payload": {"mode": "read"}, "nonce": 1},
                      {"payload": {"mode": "write"}}):
        result = runner.run(ToolCall(task_id="t", tool="typed", arguments=arguments))
        assert not result.success and "schema" in result.error
    assert not grants
    assert runner.run(ToolCall(task_id="t", tool="typed", arguments={"payload": {"mode": "read"}})).success


def test_canonical_validator_rejects_unsafe_schema_forms_before_authorization():
    from ai_ecosystem.tools.registry.validation import check_arguments

    schemas = [
        {"properties": {"text": "not-a-valid-json-type"}},
        {"properties": {"text": {"pattern": "a+"}}},
        {"patternProperties": {"a+": {"type": "string"}}},
        {"dependencies": {"text": {"$ref": "https://example.invalid/schema"}}},
        {"properties": {"text": {"$schema": "http://json-schema.org/draft-07/schema#"}}},
        {"$ref": "#/hidden", "hidden": {"$ref": "https://example.invalid/schema"}},
    ]
    for schema in schemas:
        for capabilities in ([], ["mcp-external"]):
            tool = Tool(name="typed", capabilities=capabilities, input_schema=schema)
            assert check_arguments(tool, {"text": "aaa"}), schema


def test_canonical_validator_distinguishes_property_names_from_schema_keywords():
    from ai_ecosystem.tools.registry.validation import check_arguments

    names = ["pattern", "dependencies", "$ref", "$schema"]
    tool = Tool(name="search", input_schema={
        "type": "object", "additionalProperties": False,
        "properties": {name: {"type": "string"} for name in names},
    })
    assert not check_arguments(tool, {name: "value" for name in names})
