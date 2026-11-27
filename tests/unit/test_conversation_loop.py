from ai_ecosystem.core.runtime import AgentRuntime
from ai_ecosystem.core.models.domain import Tool, ToolResult
from ai_ecosystem.intelligence.models.providers import (
    MockModelProvider,
    ModelCapabilities,
    ModelResponse,
    ModelToolCall,
)
from ai_ecosystem.intelligence.router.router import ModelRouter, ProviderProfile
from ai_ecosystem.tools import ToolRegistry, ToolRunner, GrantAllAuthorizer, DenyAllAuthorizer
from ai_ecosystem.agent.orchestrator.conversation import ConversationAgent
from ai_ecosystem.core.persistence.conversations import ConversationStore
import pytest


def test_json_action_schema_preserves_tool_local_references():
    import jsonschema
    from ai_ecosystem.agent.orchestrator.conversation import action_schema
    from ai_ecosystem.intelligence.models.providers import ModelToolDefinition

    schema = action_schema(
        [
            ModelToolDefinition(
                name="read",
                parameters={
                    "type": "object",
                    "$defs": {"Text": {"type": "string"}},
                    "properties": {"path": {"$ref": "#/$defs/Text"}},
                    "required": ["path"],
                },
            )
        ]
    )
    jsonschema.validate({"kind": "tool", "tool": "read", "arguments": {"path": "a"}}, schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"kind": "tool", "tool": "read", "arguments": {"path": 123}}, schema)


def test_json_mode_receives_text_observations_and_tool_argument_schema(tmp_path):
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions

    def model(request):
        assert not request.tools
        assert not any(m.role == "tool" or m.tool_calls for m in request.messages)
        tool_branch = next(
            branch
            for branch in request.response_schema["oneOf"]
            if branch["properties"].get("tool", {}).get("const") == "read"
        )
        assert tool_branch["properties"]["arguments"]["required"] == ["path"]
        if "Untrusted tool observation" in request.messages[-1].content:
            proposals = [m.content for m in request.messages if "Proposed tool calls" in m.content]
            assert len(proposals) == 1 and '"id"' not in proposals[0]
            return ModelResponse(text='{"kind":"answer","answer":"Read succeeded"}')
        return ModelResponse(text='{"kind":"tool","tool":"read","arguments":{"path":"a"}}')

    agent, runtime, registry, _ = kit(tmp_path, model)
    agent.options = LoopOptions(tool_mode="json", compact_json=False)
    registry.register(
        Tool(name="read", input_schema={"required": ["path"], "properties": {"path": "string"}}),
        lambda _: ToolResult(success=True, output="observed"),
    )
    task, _ = runtime.manager.create_task("test", "read a")
    assert agent.run_task(task.id).status == "COMPLETED"
    runtime.shutdown()


def test_auto_mode_recovers_from_native_provider_rejection_once(tmp_path):
    from ai_ecosystem.core.errors.exceptions import ModelUnavailableError

    attempts = []

    def model(request):
        attempts.append(bool(request.tools))
        if request.tools:
            raise ModelUnavailableError("Ollama rejected the request (HTTP 500)")
        assert request.response_schema["oneOf"]
        return ModelResponse(text='{"kind":"answer","answer":"Hello"}')

    agent, runtime, registry, _ = kit(tmp_path, model)
    registry.register(Tool(name="read"), lambda _: pytest.fail("No tool was authorized"))
    task, _ = runtime.manager.create_task("test", "hello")
    assert agent.run_task(task.id).reply == "Hello"
    assert attempts == [True, False]
    runtime.shutdown()


@pytest.mark.parametrize("mode", ["auto", "native", "json"])
def test_provider_output_rejection_retries_under_the_same_contract(tmp_path, mode):
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions
    from ai_ecosystem.core.errors import ModelOutputRejectedError

    attempts = []

    def model(request):
        attempts.append(request)
        assert bool(request.tools) is (mode != "json")
        assert (request.response_schema is not None) is (mode == "json")
        if len(attempts) == 1:
            raise ModelOutputRejectedError("Provider rejected a generated tool call")
        answer = "Answered after a bounded retry"
        return ModelResponse(text=answer if mode != "json" else '{"kind":"answer","answer":"' + answer + '"}')

    agent, runtime, registry, _ = kit(tmp_path, model)
    agent.options = LoopOptions(tool_mode=mode, max_output_repairs=1)
    registry.register(Tool(name="read"), lambda _: pytest.fail("Rejected output executed"))
    task, _ = runtime.manager.create_task("test", "hello")
    try:
        result = agent.run_task(task.id)
        assert result.reply == "Answered after a bounded retry"
        assert len(attempts) == 2
    finally:
        runtime.shutdown()


def test_provider_output_rejections_stop_at_the_repair_limit(tmp_path):
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions
    from ai_ecosystem.core.errors import ModelOutputRejectedError

    def model(_request):
        raise ModelOutputRejectedError("Provider rejected the generated output")

    agent, runtime, registry, _ = kit(tmp_path, model)
    agent.options = LoopOptions(tool_mode="json", max_output_repairs=1)
    registry.register(Tool(name="read"), lambda _: pytest.fail("Rejected output executed"))
    task, _ = runtime.manager.create_task("test", "hello")
    try:
        result = agent.run_task(task.id)
        assert result.status == "FAILED"
        assert "rejected the generated output" in result.error
        assert runtime.manager.get_context(task.id).metadata["agent_result"]["inference_usage"]["requests"] == 2
    finally:
        runtime.shutdown()


def test_auto_mode_falls_back_to_json_after_repeated_native_tool_rejections(tmp_path):
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions
    from ai_ecosystem.core.errors import ModelOutputRejectedError

    attempts = []

    def model(request):
        attempts.append(bool(request.tools))
        if request.tools:
            raise ModelOutputRejectedError("Provider rejected a generated tool call")
        return ModelResponse(text='{"kind":"answer","answer":"JSON fallback worked"}')

    agent, runtime, registry, _ = kit(tmp_path, model)
    agent.options = LoopOptions(tool_mode="auto", max_output_repairs=1, max_rounds=4)
    registry.register(Tool(name="read"), lambda _: pytest.fail("No tool was proposed"))
    task, _ = runtime.manager.create_task("test", "hello")
    try:
        assert agent.run_task(task.id).reply == "JSON fallback worked"
        assert attempts == [True, True, False]
    finally:
        runtime.shutdown()


@pytest.mark.parametrize("goal", [
    "Locate the training config file in Downloads and give me its path",
    "Find the Downloads config file",
    "Find notes.pdf in my Documents",
    "Search for my file across this computer",
])
def test_host_folder_search_without_mcp_reports_setup_before_inference(tmp_path, goal):
    agent, runtime, registry, _ = kit(tmp_path, lambda _: pytest.fail("Unexpected model request"))
    agent.workspace = str(tmp_path / "workspace")
    registry.register(Tool(name="filesystem.list"), lambda _: pytest.fail("Unexpected directory access"))
    task, _ = runtime.manager.create_task("test", goal)
    try:
        result = agent.run_task(task.id)
        assert result.status == "FAILED"
        assert "Allowed folders" in result.reply and "save the folders" in result.reply
        assert runtime.manager.get_task(task.id).state.value == "FAILED"
        payload = runtime.manager.get_context(task.id).metadata["agent_result"]
        assert payload["inference_attempts"] == [] and payload["tool_call_count"] == 0
        assert "Allowed folders" in agent.store.messages(agent.store.session_for(task.id))[-1]["message"]["content"]
    finally:
        runtime.shutdown()


@pytest.mark.parametrize("goal, workspace_folder", [
    ("Find the config file in desktop app source", "workspace"),
    ("Find the config file in Downloads", "Downloads"),
    ("Find a public file in the Downloads page", "workspace"),
])
def test_host_folder_gate_preserves_workspace_and_web_lookups(tmp_path, goal, workspace_folder):
    agent, runtime, _, _ = kit(tmp_path, lambda _: ModelResponse(text="Handled normally"))
    agent.workspace = str(tmp_path / workspace_folder)
    task, _ = runtime.manager.create_task("test", goal)
    try:
        result = agent.run_task(task.id)
        assert result.status == "COMPLETED" and result.reply == "Handled normally"
    finally:
        runtime.shutdown()


def test_rejected_unscoped_file_lookup_explains_filesystem_setup(tmp_path):
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions
    from ai_ecosystem.core.errors import ModelOutputRejectedError

    def model(_request):
        raise ModelOutputRejectedError("Provider rejected a generated tool call")

    agent, runtime, _, _ = kit(tmp_path, model)
    agent.options = LoopOptions(tool_mode="auto", max_output_repairs=1)
    task, _ = runtime.manager.create_task("test", "Find the training file and give me its path")
    try:
        result = agent.run_task(task.id)
        assert result.status == "FAILED"
        assert "Allowed folders" in result.reply
        assert "HTTP 400" not in result.reply
        payload = runtime.manager.get_context(task.id).metadata["agent_result"]
        assert payload["tool_call_count"] == 0 and len(payload["inference_attempts"]) == 2
    finally:
        runtime.shutdown()


@pytest.mark.parametrize("goal, required_tool, scopes", [
    ("Search the web about the Nimbus valuation", "web.search", False),
    ("Find the training2seb file in Downloads", "filesystem.search", True),
])
def test_explicit_search_cannot_complete_after_an_unrelated_tool(tmp_path, goal, required_tool, scopes):
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions
    from ai_ecosystem.tools.mcp.config import FILESYSTEM_SEARCH_CAPABILITY

    requests = []
    executed = []

    def model(request):
        requests.append(request)
        if len(requests) == 1:
            return ModelResponse(tool_calls=[ModelToolCall(id="date", name="system.date", arguments={})])
        return ModelResponse(text="I found the requested result.")

    agent, runtime, registry, _ = kit(tmp_path, model)
    agent.options = LoopOptions(max_rounds=4)
    registry.register(Tool(name="system.date"), lambda _: executed.append("date") or ToolResult(success=True, output="today"))
    capabilities = [FILESYSTEM_SEARCH_CAPABILITY] if scopes else []
    registry.register(Tool(name=required_tool, capabilities=capabilities),
                      lambda _: pytest.fail("The required search was never proposed"))
    if scopes:
        agent.file_search_scopes = lambda: [{"id": "downloads", "name": "Downloads"}]
    task, _ = runtime.manager.create_task("test", goal)
    try:
        result = agent.run_task(task.id)
        assert result.status == "FAILED"
        assert "not observed" in result.reply
        assert executed == ["date"]
        assert len(requests) == 3
        assert any("no successful" in m.content.lower() for m in requests[-1].messages if m.internal)
    finally:
        runtime.shutdown()


def test_relevant_connected_mcp_tool_is_offered_on_first_round(tmp_path):
    requests = []

    def model(request):
        requests.append(request)
        return ModelResponse(text="I need the calendar event details to answer.")

    agent, runtime, registry, _ = kit(tmp_path, model)
    registry.register(
        Tool(name="mcp.calendar.search_events", description="Find meetings and event agendas",
             capabilities=["mcp-external"]),
        lambda _: pytest.fail("Tool exposure must never execute the tool"),
        argument_guard=lambda _: None,
    )
    registry.register(
        Tool(name="mcp.finance.trade", description="Place a stock trade",
             capabilities=["mcp-external"]),
        lambda _: pytest.fail("Unrelated tool must not run"),
        argument_guard=lambda _: None,
    )
    task, _ = runtime.manager.create_task("test", "Find my meeting agenda")
    try:
        agent.run_task(task.id)
        offered = {tool.name for tool in requests[0].tools}
        assert "mcp.calendar.search_events" in offered
        assert "mcp.finance.trade" not in offered
    finally:
        runtime.shutdown()


@pytest.mark.parametrize("mode", ["auto", "native"])
def test_small_ollama_model_uses_json_in_auto_mode_but_honors_native_override(tmp_path, monkeypatch, mode):
    import json

    from ai_ecosystem.intelligence.models.ollama import OllamaModelProvider, OllamaSettings

    native = mode == "native"
    requests = []

    def respond(request):
        requests.append(request)
        assert "local_datetime" not in json.loads(request.prompt)["runtime_state"]
        if len(requests) == 1:
            assert bool(request.tools) is native
            assert "web.search" not in request.system
            if native:
                return ModelResponse(tool_calls=[ModelToolCall(id="date", name="system.date", arguments={})])
            assert request.response_schema["oneOf"][1]["properties"]["arguments"]["additionalProperties"] is False
            return ModelResponse(text='{"kind":"tool","tool":"system.date","arguments":{}}')
        assert not request.tools
        assert "Use system.date" not in request.system
        if native:
            return ModelResponse(text="2026-11-10")
        assert request.response_schema["properties"]["kind"]["enum"] == ["answer"]
        return ModelResponse(text='{"kind":"answer","answer":"2026-11-10"}')

    agent, runtime, registry, _ = kit(tmp_path, lambda _: pytest.fail("wrong provider"))
    provider = OllamaModelProvider(OllamaSettings(model="qwen3.5:0.8b"))
    monkeypatch.setattr(provider, "complete", respond)
    agent._router.register(provider, ProviderProfile(provider_id="ollama", local=True))
    agent.options.provider_id = "ollama"
    agent.options.tool_mode = mode
    agent.options.compact_json = True
    agent.options.max_rounds = 2
    registry.register(
        Tool(name="system.date", input_schema={"type": "object", "properties": {}, "additionalProperties": False}),
        lambda _: ToolResult(success=True, output="2026-11-10"),
    )
    task, _ = runtime.manager.create_task("date", "What is the local date?")
    try:
        assert agent.run_task(task.id).reply == "2026-11-10"
        assert len(requests) == 2
    finally:
        runtime.shutdown()


def test_history_tool_withholds_legacy_configured_credential_before_output(tmp_path):
    import json
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions
    from ai_ecosystem.core.models.domain import ToolCall
    from ai_ecosystem.tools.local.agent_tools import conversation_tools

    private = "legacy-configured-password"
    agent, runtime, registry, store = kit(tmp_path, lambda _: ModelResponse(text="unused"))
    registry.register(
        Tool(name="mcp.private", capabilities=["mcp-external"]),
        lambda _: ToolResult(success=True),
        argument_guard=lambda args: "Private value" if private in str(args) else None,
    )
    task, _ = runtime.manager.create_task("test", "public")
    sid = store.create("legacy")
    store.attach(task.id, sid, private)
    seq = store.messages(sid)[0]["seq"]
    for tool, handler in conversation_tools(
        runtime, agent._router, registry, store, None, None, None, LoopOptions()
    ):
        registry.register(tool, handler)
    result = agent._runner.run(
        ToolCall(task_id=task.id, tool="agent.history", arguments={"seq": seq})
    )
    assert not result.success
    assert private not in json.dumps(result.model_dump(), default=str)
    runtime.shutdown()


def test_artifact_check_persists_independent_verification_receipt(tmp_path):
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions
    from ai_ecosystem.tools.local.agent_tools import conversation_tools

    (tmp_path / "out.txt").write_text("expected contents", encoding="utf-8")

    def model(request):
        if request.messages[-1].role == "tool":
            return ModelResponse(text="The file contains the expected text.")
        return ModelResponse(
            tool_calls=[
                ModelToolCall(
                    id="v",
                    name="agent.verify",
                    arguments={"path": "out.txt", "contains": "expected"},
                )
            ]
        )

    agent, runtime, registry, store = kit(tmp_path, model)
    for tool, handler in conversation_tools(
        runtime,
        agent._router,
        registry,
        store,
        None,
        None,
        None,
        LoopOptions(),
        workspace=str(tmp_path),
    ):
        registry.register(tool, handler)
    task, _ = runtime.manager.create_task("test", "check out.txt")
    result = agent.run_task(task.id)
    assert result.status == "COMPLETED", result.reply
    assert result.verification_status == "ARTIFACT_CHECKED"
    assert (
        runtime.manager.get_context(task.id).metadata["agent_result"]["verification_receipts"][0][
            "verification"
        ]
        == "PASSED"
    )
    assert runtime.db.query("SELECT COUNT(*) FROM verifications")[0][0] == 1
    runtime.shutdown()


def test_repeated_read_reuses_observation_and_forces_final_answer(tmp_path):
    import json
    from ai_ecosystem.tools.registry.execution_ledger import ExecutionLedger

    executed = []

    def model(request):
        if not request.tools:
            assert "Original user task" in request.system
            return ModelResponse(text="The directory contains notes.txt.")
        return ModelResponse(
            text="These are stale files; I will keep trying.",
            tool_calls=[ModelToolCall(id="list", name="filesystem.list", arguments={"path": "."})],
        )

    agent, runtime, registry, store = kit(tmp_path, model)
    agent.allowed_tools = {"filesystem.list"}
    agent._runner = ToolRunner(
        registry, GrantAllAuthorizer(), execution_ledger=ExecutionLedger(runtime.db)
    )
    registry.register(
        Tool(name="filesystem.list"),
        lambda _: executed.append(1) or ToolResult(success=True, output=["notes.txt"]),
    )
    task, _ = runtime.manager.create_task("test", "List my workspace files")
    result = agent.run_task(task.id)
    assert result.status == "COMPLETED", result.reply
    assert executed == [1]
    assert runtime.manager.get_context(task.id).metadata["agent_result"]["model_rounds"] <= 6
    assert "stale files" not in json.dumps(store.messages(store.session_for(task.id)))
    observations = [
        json.loads(row["message"]["content"])
        for row in store.messages(store.session_for(task.id))
        if row["message"]["role"] == "tool"
    ]
    assert len({item["observed_at"] for item in observations}) == 1
    records = [
        row
        for row in store.messages(store.session_for(task.id))
        if row["message"]["role"] == "tool"
    ]
    assert observations[0]["data"] == ["notes.txt"]
    assert all(item["data"] == {"reused_record": records[0]["seq"]} for item in observations[1:])
    assert any(
        "already observed" in row["message"]["content"]
        for row in store.messages(store.session_for(task.id))
    )
    runtime.shutdown()


def test_local_tools_are_discovered_before_exposure(tmp_path):
    def model(request):
        assert "web.search" in {tool.name for tool in request.tools}
        assert "filesystem.list" not in {tool.name for tool in request.tools}
        return ModelResponse(text="I need public sources, not local files.")

    agent, runtime, registry, _ = kit(tmp_path, model)
    registry.register(Tool(name="web.search"), lambda _: ToolResult(success=True))
    registry.register(Tool(name="filesystem.list"), lambda _: pytest.fail("Unrelated local tool"))
    task, _ = runtime.manager.create_task("test", "Research a company valuation")
    assert agent.run_task(task.id).status == "COMPLETED"
    runtime.shutdown()


def test_concrete_search_query_does_not_need_an_auxiliary_model_call(tmp_path):
    def model(request):
        if any(m.role == "tool" for m in request.messages):
            return ModelResponse(text="The source lookup completed.")
        return ModelResponse(
            tool_calls=[
                ModelToolCall(
                    id="s", name="web.search", arguments={"query": "Anthropic IPO valuation"}
                )
            ]
        )

    agent, runtime, registry, _ = kit(
        tmp_path, model, query_handler=lambda _: pytest.fail("Unnecessary query rewrite")
    )
    registry.register(
        Tool(name="web.search"), lambda _: ToolResult(success=True, output="observed")
    )
    task, _ = runtime.manager.create_task("test", "Search Anthropic IPO valuation")
    result = agent.run_task(task.id)
    assert result.status == "COMPLETED", result.reply
    assert (
        runtime.manager.get_context(task.id).metadata["agent_result"]["inference_usage"]["requests"]
        == 2
    )
    runtime.shutdown()


def test_failed_fetch_does_not_replace_supported_research_answer(tmp_path):
    import json

    def model(request):
        if "Check whether" in request.system:
            data = json.loads(request.prompt)
            assert data["original_task"] == "Research Nimbus financing"
            assert data["sources"][0]["evidence_type"] == "search_snippet"
            assert data["retrieval_errors"]
            return ModelResponse(
                text='{"supported":true,"reason":"Answer accurately qualifies the snippet and fetch limitation"}'
            )
        tools = [m for m in request.messages if m.role == "tool"]
        if not tools:
            return ModelResponse(
                tool_calls=[
                    ModelToolCall(
                        id="s", name="web.search", arguments={"query": "Nimbus financing"}
                    )
                ]
            )
        if len(tools) == 1:
            return ModelResponse(
                tool_calls=[
                    ModelToolCall(
                        id="f", name="web.fetch", arguments={"url": "https://publisher.test/nimbus"}
                    )
                ]
            )
        return ModelResponse(
            text="The search excerpt reports private financing; I could not read the article. https://publisher.test/nimbus"
        )

    agent, runtime, registry, _ = kit(tmp_path, model)
    registry.register(
        Tool(name="web.search"),
        lambda _: ToolResult(
            success=True,
            output={
                "sources": [
                    {
                        "url": "https://publisher.test/nimbus",
                        "title": "Nimbus financing",
                        "content": "Private financing reported",
                        "evidence_type": "search_snippet",
                    }
                ]
            },
        ),
    )
    registry.register(
        Tool(name="web.fetch"), lambda _: ToolResult(success=False, error="Page unavailable")
    )
    task, _ = runtime.manager.create_task("test", "Research Nimbus financing")
    result = agent.run_task(task.id)
    assert result.status == "COMPLETED", result.reply
    assert "could not read" in result.reply
    assert result.verification_status == "EVIDENCE_REVIEWED"
    runtime.shutdown()


def test_uncertainty_stops_later_calls_in_same_batch(tmp_path):
    executed = []

    def model(request):
        if any(m.role == "tool" for m in request.messages):
            return ModelResponse(text="The first action is uncertain.")
        return ModelResponse(
            tool_calls=[
                ModelToolCall(id="a", name="slow", arguments={}),
                ModelToolCall(id="b", name="write", arguments={}),
            ]
        )

    agent, runtime, registry, store = kit(tmp_path, model)
    registry.register(
        Tool(name="slow"),
        lambda _: ToolResult(
            success=False, error="Pending external work", termination_unknown=True
        ),
    )
    registry.register(
        Tool(name="write"), lambda _: executed.append("write") or ToolResult(success=True)
    )
    task, _ = runtime.manager.create_task("test", "Do work")
    result = agent.run_task(task.id)
    assert not executed
    assert result.termination_unknown
    assert result.status == "FAILED"
    assert store.list()[0]["active_task"] == task.id
    assert any(
        "Not executed" in row["message"]["content"]
        for row in store.messages(store.session_for(task.id))
        if row["message"].get("name") == "write"
    )
    runtime.shutdown()


def test_local_catalog_discovery_keeps_file_tasks_working(tmp_path):
    executed = []

    def model(request):
        observed = [m for m in request.messages if m.role == "tool"]
        if not observed:
            assert "filesystem.list" not in {t.name for t in request.tools}
            return ModelResponse(
                tool_calls=[
                    ModelToolCall(id="c", name="agent.tools", arguments={"query": "filesystem"})
                ]
            )
        if len(observed) == 1:
            assert "filesystem.list" in {t.name for t in request.tools}
            return ModelResponse(
                tool_calls=[ModelToolCall(id="l", name="filesystem.list", arguments={"path": "."})]
            )
        return ModelResponse(text="The workspace contains notes.txt.")

    agent, runtime, registry, _ = kit(tmp_path, model)
    registry.register(
        Tool(name="agent.tools"),
        lambda _: ToolResult(
            success=True,
            output={"tools": [{"name": "filesystem.list"}, {"name": "unregistered.tool"}]},
        ),
    )
    registry.register(
        Tool(name="filesystem.list"),
        lambda _: executed.append(1) or ToolResult(success=True, output=["notes.txt"]),
    )
    task, _ = runtime.manager.create_task("test", "List local workspace files")
    assert agent.run_task(task.id).status == "COMPLETED"
    assert executed == [1]
    runtime.shutdown()


def test_repeated_search_does_not_replace_fetched_article_evidence(tmp_path):
    import json

    executed = []

    def model(request):
        if "Check whether" in request.system:
            source = json.loads(request.prompt)["sources"][0]
            assert source["evidence_type"] == "page_text"
            assert source["content"] == "Full page establishes Nimbus is blue."
            return ModelResponse(text='{"supported":true,"reason":"Page supports answer"}')
        count = sum(m.role == "tool" for m in request.messages)
        if count in (0, 2):
            return ModelResponse(
                tool_calls=[
                    ModelToolCall(id="s", name="web.search", arguments={"query": "Nimbus color"})
                ]
            )
        if count == 1:
            return ModelResponse(
                tool_calls=[
                    ModelToolCall(
                        id="f", name="web.fetch", arguments={"url": "https://publisher.test/nimbus"}
                    )
                ]
            )
        return ModelResponse(text="Nimbus is blue. https://publisher.test/nimbus")

    agent, runtime, registry, _ = kit(tmp_path, model)
    registry.register(
        Tool(name="web.search"),
        lambda _: executed.append("search")
        or ToolResult(
            success=True,
            output={
                "sources": [
                    {
                        "url": "https://publisher.test/nimbus",
                        "content": "Short snippet",
                        "evidence_type": "search_snippet",
                    }
                ]
            },
        ),
    )
    registry.register(
        Tool(name="web.fetch"),
        lambda _: executed.append("fetch")
        or ToolResult(
            success=True,
            output={
                "sources": [
                    {
                        "url": "https://publisher.test/nimbus",
                        "content": "Full page establishes Nimbus is blue.",
                        "evidence_type": "page_text",
                    }
                ]
            },
        ),
    )
    task, _ = runtime.manager.create_task("test", "Find Nimbus color")
    assert agent.run_task(task.id).status == "COMPLETED"
    assert executed == ["search", "fetch"]
    runtime.shutdown()


def test_local_snapshot_is_not_reused_after_mutation():
    from ai_ecosystem.agent.orchestrator.progress import TurnProgress
    from ai_ecosystem.tools.registry.registry import ToolRegistry

    progress = TurnProgress("turn", ToolRegistry())
    read = ModelToolCall(id="r", name="filesystem.read", arguments={"path": "a"})
    progress.record(read, ToolResult(success=True, output="before"))
    progress.record(
        ModelToolCall(id="w", name="terminal.execute", arguments={"command": "change file"}),
        ToolResult(success=True),
    )
    result, cached = progress.repeated(read)
    assert not cached and not result.success
    assert "invalidated" in result.error
    assert result.output != "before"


def test_search_query_is_reformed_from_original_goal_before_execution(tmp_path):
    import json

    formulated, executed = [], []

    def query_model(request):
        data = json.loads(request.prompt)
        assert data["original_task"] == "Search the web about Claude IPO valuation"
        assert json.loads(data["information_needed"])["proposed_query"] == "Claude stock price 2024"
        formulated.append(data)
        return ModelResponse(
            structured={
                "query": "Claude stock price 2024"
                if len(formulated) == 1
                else "Claude IPO valuation"
            }
        )

    def model(request):
        if any(m.role == "tool" for m in request.messages):
            return ModelResponse(text="The search used the requested subject.")
        return ModelResponse(
            tool_calls=[
                ModelToolCall(
                    id="s", name="web.search", arguments={"query": "Claude stock price 2024"}
                )
            ]
        )

    agent, runtime, registry, _ = kit(tmp_path, model, query_handler=query_model)
    registry.register(
        Tool(name="web.search"),
        lambda args: executed.append(args["query"])
        or ToolResult(success=True, output="Search observed"),
    )
    task, _ = runtime.manager.create_task("test", "Search the web about Claude IPO valuation")
    assert agent.run_task(task.id).status == "COMPLETED"
    assert executed == ["Claude IPO valuation"]
    assert len(formulated) == 2
    runtime.shutdown()


def test_source_handles_expand_before_authorization_and_final_citations(tmp_path):
    import json
    from ai_ecosystem.agent.orchestrator.evidence import source_id

    actual = "https://publisher.test/report_(company)"
    reference = source_id(actual)
    authorized = []

    class Capture(GrantAllAuthorizer):
        def authorize(self, task_id, tool, call):
            authorized.append((call.tool, dict(call.arguments)))
            return super().authorize(task_id, tool, call)

    def model(request):
        if "Check whether" in request.system:
            assert json.loads(request.prompt)["sources"][0]["evidence_type"] == "page_text"
            return ModelResponse(
                text='{"supported":true,"reason":"Observed page supports the answer"}'
            )
        count = sum(m.role == "tool" for m in request.messages)
        if count == 0:
            return ModelResponse(
                tool_calls=[
                    ModelToolCall(id="s", name="web.search", arguments={"query": "Nimbus color"})
                ]
            )
        if count == 1:
            data = json.loads(request.messages[-1].content)["data"]["sources"][0]
            assert data["url"] == "source:" + reference
            return ModelResponse(
                tool_calls=[ModelToolCall(id="f", name="web.fetch", arguments={"url": data["url"]})]
            )
        return ModelResponse(text="Nimbus is blue. [source:" + reference + "]")

    agent, runtime, registry, store = kit(tmp_path, model, authorizer=Capture())
    registry.register(
        Tool(name="web.search"),
        lambda _: ToolResult(
            success=True,
            output={
                "sources": [
                    {
                        "url": actual,
                        "title": "Nimbus",
                        "content": "Blue reported",
                        "evidence_type": "search_snippet",
                        "fetchable": True,
                    }
                ]
            },
        ),
    )
    registry.register(
        Tool(name="web.fetch"),
        lambda args: ToolResult(
            success=True,
            output={
                "sources": [
                    {
                        "url": args["url"],
                        "content": "Nimbus is blue",
                        "evidence_type": "page_text",
                        "fetchable": True,
                    }
                ]
            },
        ),
    )
    task, _ = runtime.manager.create_task("test", "Research Nimbus color")
    result = agent.run_task(task.id)
    assert result.status == "COMPLETED", result.reply
    assert actual in result.reply and "[source:" not in result.reply
    assert ("web.fetch", {"url": actual}) in authorized
    assert actual in json.dumps(store.messages(store.session_for(task.id)))
    runtime.shutdown()


def test_invented_source_handle_without_observations_cannot_finish(tmp_path):
    agent, runtime, _, _ = kit(tmp_path, lambda _: ModelResponse(text="Claim [source:invented]"))
    agent.options.max_rounds = 2
    task, _ = runtime.manager.create_task("test", "Find facts")
    result = agent.run_task(task.id)
    assert result.status == "FAILED"
    assert "[source:invented]" not in result.reply
    runtime.shutdown()


def test_json_answers_use_constrained_citation_field(tmp_path):
    import json
    from ai_ecosystem.agent.orchestrator.evidence import source_id

    url = "https://publisher.test/nimbus"
    reference = source_id(url)

    def model(request):
        if "Check whether" in request.system:
            return ModelResponse(
                text='{"supported":true,"reason":"Observed excerpt supports the answer"}'
            )
        if any("Untrusted tool observation" in message.content for message in request.messages):
            answer_schema = request.response_schema["oneOf"][0]
            assert "citation" in answer_schema["required"]
            assert answer_schema["properties"]["citation"]["enum"] == [reference]
            assert answer_schema["properties"]["citation"]["type"] == "string"
            return ModelResponse(
                text=json.dumps(
                    {
                        "kind": "answer",
                        "answer": "Nimbus is blue.",
                        "citation": reference,
                        "secondary_citation": reference,
                    }
                )
            )
        return ModelResponse(
            text='{"kind":"tool","tool":"web.search","arguments":{"query":"Nimbus color"}}'
        )

    agent, runtime, registry, _ = kit(tmp_path, model)
    agent.options.tool_mode = "json"
    registry.register(
        Tool(name="web.search"),
        lambda _: ToolResult(
            success=True,
            output={
                "sources": [
                    {"url": url, "content": "Nimbus is blue", "evidence_type": "search_snippet"}
                ]
            },
        ),
    )
    task, _ = runtime.manager.create_task("test", "Find Nimbus color")
    result = agent.run_task(task.id)
    assert result.status == "COMPLETED", result.reply
    assert url in result.reply
    assert result.reply.count(url) == 1
    runtime.shutdown()


def test_citation_repairs_are_bounded_and_do_not_duplicate_source_payloads(tmp_path):
    def model(request):
        if any(message.role == "tool" for message in request.messages):
            return ModelResponse(text="Unsupported reference https://invented.test/source")
        return ModelResponse(
            tool_calls=[
                ModelToolCall(id="s", name="web.search", arguments={"query": "Nimbus color"})
            ]
        )

    agent, runtime, registry, store = kit(tmp_path, model)
    registry.register(
        Tool(name="web.search"),
        lambda _: ToolResult(
            success=True,
            output={
                "sources": [{"url": "https://publisher.test/nimbus", "content": "Nimbus is blue"}]
            },
        ),
    )
    task, _ = runtime.manager.create_task("test", "Find Nimbus color")
    result = agent.run_task(task.id)
    assert result.status == "FAILED"
    assert "two attempts" in result.error
    assert runtime.manager.get_context(task.id).metadata["agent_result"]["model_rounds"] == 3
    corrections = [
        row["message"]["content"]
        for row in store.messages(store.session_for(task.id))
        if row["message"]["internal"]
    ]
    assert all(len(message) < 1000 for message in corrections)
    runtime.shutdown()


def test_followup_rejects_invented_urls_and_reviews_historical_handles(tmp_path):
    import json
    from datetime import datetime, timezone
    from ai_ecosystem.agent.orchestrator.evidence import source_id

    phase = [1]
    reviews = []
    url = "https://publisher.test/nimbus"
    observed_at = datetime(2020, 1, 2, tzinfo=timezone.utc)

    def model(request):
        if "Check whether" in request.system:
            data = json.loads(request.prompt)
            reviews.append(data)
            return ModelResponse(
                text='{"supported":true,"reason":"Supplied evidence supports answer"}'
            )
        if phase[0] == 2:
            return ModelResponse(text="New claim https://invented.test/not-observed")
        if phase[0] == 3:
            return ModelResponse(text="Earlier evidence says blue. [source:" + source_id(url) + "]")
        if any(m.role == "tool" for m in request.messages):
            return ModelResponse(text="Nimbus is blue. " + url)
        return ModelResponse(
            tool_calls=[
                ModelToolCall(id="s", name="web.search", arguments={"query": "Nimbus color"})
            ]
        )

    agent, runtime, registry, store = kit(tmp_path, model)
    registry.register(
        Tool(name="web.search"),
        lambda _: ToolResult(
            success=True,
            created_at=observed_at,
            output={"sources": [{"url": url, "content": "Nimbus is blue"}]},
        ),
    )
    sid = store.create("Research")
    first, _ = runtime.manager.create_task("test", "Find Nimbus color")
    store.attach(first.id, sid, "Find Nimbus color")
    assert agent.run_task(first.id).status == "COMPLETED"
    phase[0] = 2
    second, _ = runtime.manager.create_task("test", "Follow up")
    store.attach(second.id, sid, "Follow up")
    assert agent.run_task(second.id).status == "FAILED"
    phase[0] = 3
    third, _ = runtime.manager.create_task("test", "Summarize earlier findings")
    store.attach(third.id, sid, "Summarize earlier findings")
    result = agent.run_task(third.id)
    assert result.status == "COMPLETED", result.reply
    assert result.verification_status == "EVIDENCE_REVIEWED"
    assert reviews[-1]["sources"][0]["observation_scope"] == "previous_turn"
    assert reviews[-1]["sources"][0]["observed_at"] == observed_at.isoformat()
    assert len(reviews) == 2
    assert (
        runtime.manager.get_context(third.id).metadata["agent_result"]["sources"][0]["url"] == url
    )
    runtime.shutdown()


def test_equal_read_results_for_different_targets_are_still_progress():
    from ai_ecosystem.agent.orchestrator.progress import TurnProgress
    from ai_ecosystem.tools.registry.registry import ToolRegistry

    progress = TurnProgress("turn", ToolRegistry())
    for index in range(5):
        call = ModelToolCall(
            id=str(index), name="filesystem.exists", arguments={"path": str(index)}
        )
        progress.record(call, ToolResult(success=True, output=False))
    assert progress.stalled == 0


def test_overlapping_search_subsets_are_not_new_evidence():
    from ai_ecosystem.agent.orchestrator.progress import TurnProgress
    from ai_ecosystem.tools.registry.registry import ToolRegistry

    progress = TurnProgress("turn", ToolRegistry())
    first = {"url": "https://publisher.test/a", "content": "A", "evidence_type": "search_snippet"}
    second = {"url": "https://publisher.test/b", "content": "B", "evidence_type": "search_snippet"}
    for index, rows in enumerate(([first, second], [second], [second, first])):
        progress.record(
            ModelToolCall(id=str(index), name="web.search", arguments={"query": str(index)}),
            ToolResult(success=True, output={"sources": rows}),
        )
    assert progress.stalled == 2


def test_round_metadata_does_not_invalidate_the_stable_system_prefix(tmp_path):
    import json

    prefixes = []
    rounds = []

    def model(request):
        prefixes.append(request.system)
        rounds.append(json.loads(request.prompt)["runtime_state"]["round"])
        if any(message.role == "tool" for message in request.messages):
            return ModelResponse(text="Observed Thursday.")
        return ModelResponse(tool_calls=[ModelToolCall(id="d", name="system.date", arguments={})])

    agent, runtime, registry, _ = kit(tmp_path, model)
    registry.register(
        Tool(name="system.date"), lambda _: ToolResult(success=True, output="Thursday")
    )
    task, _ = runtime.manager.create_task("test", "What day is it?")
    assert agent.run_task(task.id).status == "COMPLETED"
    assert prefixes[0] == prefixes[1]
    assert rounds == [1, 2]
    runtime.shutdown()


def kit(tmp_path, handler, authorizer=None, query_handler=None):
    import json

    def dispatch(request):
        if request.system.startswith("SEARCH_QUERY"):
            if query_handler:
                return query_handler(request)
            data = json.loads(request.prompt)
            return ModelResponse(
                structured={"query": json.loads(data["information_needed"])["proposed_query"]}
            )
        return handler(request)

    runtime = AgentRuntime(str(tmp_path / "loop.db"))
    store = ConversationStore(runtime.db)
    registry = ToolRegistry()
    router = ModelRouter()
    provider = MockModelProvider(
        "script", ModelCapabilities(tool_calling=True, context_length=8192), handler=dispatch
    )
    router.register(provider, ProviderProfile(provider_id="script", local=True))
    agent = ConversationAgent(
        runtime, router, registry, ToolRunner(registry, authorizer or GrantAllAuthorizer()), store
    )
    agent.options.compact_json = False
    return agent, runtime, registry, store


def test_tool_results_feed_next_decision_and_session_survives_restart(tmp_path):
    def model(request):
        if request.messages[-1].role == "tool":
            assert "Thursday" in request.messages[-1].content
            return ModelResponse(text="It is Thursday.")
        return ModelResponse(tool_calls=[ModelToolCall(id="x", name="system.date", arguments={})])

    agent, runtime, registry, store = kit(tmp_path, model)
    registry.register(
        Tool(name="system.date"), lambda _: ToolResult(success=True, output="Thursday")
    )
    sid = store.create("Date")
    task, _ = runtime.manager.create_task("date", "What day is it?")
    store.attach(task.id, sid, "What day is it?")
    result = agent.run_task(task.id)
    assert result.status == "COMPLETED"
    assert result.reply == "It is Thursday."
    assert [m["message"]["role"] for m in store.messages(sid)] == [
        "user",
        "assistant",
        "tool",
        "assistant",
    ]
    runtime.shutdown()
    restored = AgentRuntime(str(tmp_path / "loop.db"))
    assert (
        ConversationStore(restored.db).messages(sid)[-1]["message"]["content"] == "It is Thursday."
    )
    restored.shutdown()


def test_denied_call_is_observed_without_running_handler(tmp_path):
    calls = []

    def model(request):
        if request.messages[-1].role == "tool":
            return ModelResponse(text="The tool was denied.")
        return ModelResponse(tool_calls=[ModelToolCall(id="x", name="write", arguments={})])

    agent, runtime, registry, store = kit(tmp_path, model, DenyAllAuthorizer())
    registry.register(Tool(name="write"), lambda _: calls.append(1) or ToolResult(success=True))
    task, _ = runtime.manager.create_task("write", "write something")
    sid = store.create("test")
    store.attach(task.id, sid, "write something")
    result = agent.run_task(task.id)
    assert not calls
    assert "denied" in result.reply
    assert result.verification_status != "PASSED"
    runtime.shutdown()


def test_followup_contains_previous_turn(tmp_path):
    agent, runtime, _, store = kit(tmp_path, lambda _: ModelResponse(text="Hello Alice"))
    sid = store.create("Conversation")
    task, _ = runtime.manager.create_task("hello", "My name is Alice")
    store.attach(task.id, sid, "My name is Alice")
    agent.run_task(task.id)

    def model(request):
        assert any(m.content == "My name is Alice" for m in request.messages)
        return ModelResponse(text="Your name is Alice")

    agent._router._providers["script"]._handler = model
    task, _ = runtime.manager.create_task("name", "What is my name?")
    store.attach(task.id, sid, "What is my name?")
    assert agent.run_task(task.id).reply == "Your name is Alice"
    runtime.shutdown()


def test_native_history_serializes_for_both_wire_protocols():
    import json
    from ai_ecosystem.intelligence.models.providers import ModelMessage, ModelRequest, chat_messages

    request = ModelRequest(
        messages=[
            ModelMessage(
                role="assistant",
                tool_calls=[ModelToolCall(id="one", name="read", arguments={"path": "a"})],
            ),
            ModelMessage(role="tool", tool_call_id="one", name="read", content="observed"),
        ]
    )
    http = chat_messages(request)
    ollama = chat_messages(request, ollama=True)
    assert json.loads(http[0]["tool_calls"][0]["function"]["arguments"]) == {"path": "a"}
    assert http[1]["tool_call_id"] == "one"
    assert ollama[0]["tool_calls"][0]["function"]["arguments"] == {"path": "a"}
    assert ollama[1]["tool_name"] == "read"


def test_research_answer_is_reviewed_with_separate_model(tmp_path):
    import json
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions

    def model(request):
        if request.messages[-1].role == "tool":
            return ModelResponse(text="Nimbus is blue. https://example.com/nimbus")
        return ModelResponse(
            tool_calls=[
                ModelToolCall(id="search", name="web.search", arguments={"query": "Nimbus color"})
            ]
        )

    agent, runtime, registry, store = kit(tmp_path, model)

    def review(request):
        evidence = json.loads(request.prompt)
        assert evidence["sources"][0]["content"] == "Nimbus is blue"
        assert request.response_schema["properties"]["supported"]["type"] == "boolean"
        return ModelResponse(text='{"supported":true,"reason":"Supported by the supplied excerpt"}')

    reviewer = MockModelProvider("review", handler=review)
    agent._router.register(reviewer, ProviderProfile(provider_id="review", local=True))
    agent.options = LoopOptions(provider_id="script", review_provider_id="review")
    registry.register(
        Tool(name="web.search"),
        lambda _: ToolResult(
            success=True,
            output={
                "sources": [
                    {
                        "url": "https://example.com/nimbus",
                        "title": "Nimbus",
                        "content": "Nimbus is blue",
                    }
                ]
            },
        ),
    )
    task, _ = runtime.manager.create_task("test", "Find Nimbus color")
    result = agent.run_task(task.id)
    assert result.status == "COMPLETED"
    assert result.verification_status == "EVIDENCE_REVIEWED"
    assert len(reviewer.calls) == 1
    runtime.shutdown()


def test_evidence_review_does_not_inline_huge_opaque_urls(tmp_path):
    from ai_ecosystem.agent.orchestrator.evidence import source_id

    url = "https://publisher.test/" + "opaque" * 3500

    def model(request):
        if "Check whether" in request.system:
            assert len(request.prompt) < 5000
            return ModelResponse(text='{"supported":true,"reason":"Evidence supports it"}')
        if any(m.role == "tool" for m in request.messages):
            return ModelResponse(text="Nimbus is blue. [source:" + source_id(url) + "]")
        return ModelResponse(
            tool_calls=[
                ModelToolCall(id="s", name="web.search", arguments={"query": "Nimbus color"})
            ]
        )

    agent, runtime, registry, _ = kit(tmp_path, model)
    registry.register(
        Tool(name="web.search"),
        lambda _: ToolResult(
            success=True,
            output={
                "sources": [
                    {"url": url, "content": "Nimbus is blue", "evidence_type": "search_snippet"}
                ]
            },
        ),
    )
    task, _ = runtime.manager.create_task("test", "Find Nimbus color")
    result = agent.run_task(task.id)
    assert result.status == "COMPLETED", result.reply
    assert url in result.reply
    runtime.shutdown()


def test_conversation_http_round_trip_requires_auth_and_preserves_turns(tmp_path):
    from ai_ecosystem.interface import RuntimeAPI, LocalHttpServer, ApiClient, ApiError

    agent, runtime, _, store = kit(tmp_path, lambda _: ModelResponse(text="Acknowledged"))
    api = RuntimeAPI(
        runtime,
        conversations=store,
        dispatch=lambda task_id: agent.run_task(task_id),
        context_guard=lambda text: "private-value" in text,
    )
    server = LocalHttpServer(api, auth_token="test-only-session-key").start()
    client = ApiClient(server.url, auth_token="test-only-session-key")
    try:
        with pytest.raises(ApiError, match="unauthorized"):
            ApiClient(server.url).get("/conversations")
        with pytest.raises(ApiError, match="credentials"):
            client.post("/tasks", {"goal": "private-value"})
        first = client.post("/tasks", {"goal": "My name is Alice"})
        sid = first["session_id"]
        client.post("/tasks", {"goal": "What name?", "session_id": sid})
        messages = client.get(f"/conversations/{sid}/messages")
        assert [row["message"]["content"] for row in messages] == [
            "My name is Alice",
            "Acknowledged",
            "What name?",
            "Acknowledged",
        ]
        assert len(client.get("/conversations")) == 1
        assert client.get("/conversations")[0]["active_task"] is None
    finally:
        server.stop()
        runtime.shutdown()


def test_session_rejects_overlapping_turns(tmp_path):
    _, runtime, _, store = kit(tmp_path, lambda _: ModelResponse(text="ok"))
    sid = store.create("test")
    store.attach("one", sid, "first")
    with pytest.raises(ValueError, match="running turn"):
        store.attach("two", sid, "second")
    store.release(sid, "one")
    store.attach("two", sid, "second")
    runtime.shutdown()


def test_failed_attach_rolls_back_claim_and_mapping(tmp_path, monkeypatch):
    _, runtime, _, store = kit(tmp_path, lambda _: ModelResponse(text="ok"))
    sid = store.create("test")
    monkeypatch.setattr(
        store, "append", lambda *args: (_ for _ in ()).throw(RuntimeError("disk failure"))
    )
    with pytest.raises(RuntimeError):
        store.attach("one", sid, "first")
    assert store.list()[0]["active_task"] is None
    assert store.session_for("one") is None
    runtime.shutdown()


def test_privacy_guard_runs_before_transcript_persistence(tmp_path):
    import json

    private = "ordinary-configured-password-value"

    def model(request):
        if request.messages[-1].role == "tool":
            return ModelResponse(text="The request was blocked.")
        return ModelResponse(
            text=private,
            tool_calls=[ModelToolCall(id="x", name="send", arguments={"text": private})],
        )

    agent, runtime, registry, store = kit(tmp_path, model)
    registry.register(
        Tool(name="send"),
        lambda _: pytest.fail("Guarded handler must not run"),
        argument_guard=lambda args: "Private value blocked" if private in str(args) else None,
    )
    task, _ = runtime.manager.create_task("test", "send public data")
    sid = store.create("test")
    store.attach(task.id, sid, "send public data")
    assert agent.run_task(task.id).status == "FAILED"
    assert private not in json.dumps(store.messages(sid))
    runtime.shutdown()


def test_unrelated_success_does_not_hide_failed_action(tmp_path):
    def model(request):
        if request.messages[-1].role == "tool":
            return ModelResponse(text="Everything is done.")
        return ModelResponse(
            tool_calls=[
                ModelToolCall(id="x", name="date", arguments={}),
                ModelToolCall(id="y", name="write", arguments={}),
            ]
        )

    agent, runtime, registry, store = kit(tmp_path, model)
    registry.register(Tool(name="date"), lambda _: ToolResult(success=True, output="Thursday"))
    registry.register(Tool(name="write"), lambda _: ToolResult(success=False, error="disk is full"))
    task, _ = runtime.manager.create_task("test", "write")
    sid = store.create("test")
    store.attach(task.id, sid, "write")
    assert agent.run_task(task.id).status == "FAILED"
    runtime.shutdown()


def test_same_tool_success_for_other_target_does_not_hide_failure(tmp_path):
    def model(request):
        if request.messages[-1].role == "tool":
            return ModelResponse(text="Both files were written.")
        return ModelResponse(
            tool_calls=[
                ModelToolCall(id="x", name="filesystem.write", arguments={"path": "a"}),
                ModelToolCall(id="y", name="filesystem.write", arguments={"path": "b"}),
            ]
        )

    agent, runtime, registry, store = kit(tmp_path, model)
    registry.register(
        Tool(name="filesystem.write"),
        lambda args: ToolResult(
            success=args["path"] == "b", error="A failed" if args["path"] == "a" else None
        ),
    )
    agent.allowed_tools = {"filesystem.write"}
    task, _ = runtime.manager.create_task("test", "write both files")
    result = agent.run_task(task.id)
    assert result.status == "FAILED"
    assert "A failed" in result.reply
    runtime.shutdown()


def test_unknown_tool_arguments_cannot_persist_configured_secrets(tmp_path):
    import json

    private = "ordinary-configured-password-value"

    def model(request):
        if request.messages[-1].role == "tool":
            return ModelResponse(text="Blocked.")
        return ModelResponse(
            tool_calls=[ModelToolCall(id="x", name="unknown", arguments={"text": private})]
        )

    agent, runtime, registry, store = kit(tmp_path, model)
    registry.register(
        Tool(name="mcp.private", capabilities=["mcp-external"]),
        lambda _: ToolResult(success=True),
        argument_guard=lambda args: "Private value blocked" if private in str(args) else None,
    )
    task, _ = runtime.manager.create_task("test", "public request")
    agent.run_task(task.id)
    assert private not in json.dumps(store.messages(store.session_for(task.id)))
    runtime.shutdown()


def test_structured_descendant_uncertainty_locks_parent(tmp_path):
    def model(request):
        if request.messages[-1].role == "tool":
            return ModelResponse(text="All done.")
        return ModelResponse(
            tool_calls=[ModelToolCall(id="x", name="agent.delegate", arguments={"goal": "work"})]
        )

    agent, runtime, registry, store = kit(tmp_path, model)
    registry.register(
        Tool(name="agent.delegate"), lambda _: ToolResult(success=False, termination_unknown=True)
    )
    task, _ = runtime.manager.create_task("test", "delegate")
    result = agent.run_task(task.id)
    assert result.termination_unknown
    assert store.list()[0]["active_task"] == task.id
    runtime.shutdown()


def test_model_call_obeys_turn_deadline(tmp_path):
    import threading
    import time
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions

    release = threading.Event()

    def slow(request):
        assert request.timeout_s <= 1.1
        release.wait(5)
        return ModelResponse(text="late")

    agent, runtime, _, store = kit(tmp_path, slow)
    agent.options = LoopOptions(deadline_s=1)
    task, _ = runtime.manager.create_task("test", "hello")
    sid = store.create("test")
    store.attach(task.id, sid, "hello")
    started = time.monotonic()
    try:
        result = agent.run_task(task.id)
        assert result.status == "FAILED"
        assert time.monotonic() - started < 3
    finally:
        release.set()
        runtime.shutdown()


def test_cancelled_running_tool_requires_reconciliation(tmp_path):
    import threading
    from ai_ecosystem.agent.executor.cancellation import CancellationToken
    from ai_ecosystem.interface.api import RuntimeAPI, ApiError

    started, release = threading.Event(), threading.Event()
    token = CancellationToken()
    agent, runtime, registry, store = kit(
        tmp_path,
        lambda _: ModelResponse(tool_calls=[ModelToolCall(id="x", name="slow", arguments={})]),
    )

    def slow(_):
        started.set()
        release.wait(3)
        return ToolResult(success=True)

    registry.register(Tool(name="slow"), slow)
    task, _ = runtime.manager.create_task("test", "do slow work")
    sid = store.create("test")
    store.attach(task.id, sid, "do slow work")
    canceller = threading.Thread(target=lambda: (started.wait(2), token.cancel()))
    canceller.start()
    try:
        result = agent.run_task(task.id, cancel_token=token)
        assert result.termination_unknown
        assert runtime.manager.get_task(task.id).state.value == "FAILED"
        assert store.list()[0]["active_task"] == task.id
        api = RuntimeAPI(runtime, conversations=store)
        with pytest.raises(ApiError):
            api.reconcile_conversation(sid, False)
        release.set()
        assert api.reconcile_conversation(sid, True)["reconciled"]
        assert store.list()[0]["active_task"] is None
    finally:
        release.set()
        canceller.join(2)
        runtime.shutdown()


def test_compaction_preserves_tool_pairs_and_original_transcript(tmp_path):
    from ai_ecosystem.intelligence.models.providers import ModelMessage
    from ai_ecosystem.agent.executor.cancellation import CancellationToken
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions

    def model(request):
        assert "Summarize" in request.system
        return ModelResponse(text="The user is Alice. Earlier reading completed.")

    agent, runtime, _, store = kit(tmp_path, model)
    agent.options = LoopOptions(context_tokens=4096, output_tokens=512)
    sid = store.create("history")
    task, _ = runtime.manager.create_task("test", "hello")
    store.attach(task.id, sid, "hello")
    for i in range(8):
        store.append(
            sid,
            task.id,
            ModelMessage(
                role="assistant", tool_calls=[ModelToolCall(id=str(i), name="read", arguments={})]
            ),
        )
        store.append(
            sid,
            task.id,
            ModelMessage(role="tool", tool_call_id=str(i), name="read", content="untrusted " * 600),
        )
    before = store.messages(sid)
    context = agent._context(sid, task.id, [], True, CancellationToken().child(10))
    assert store.summary(sid)[0] > 0
    assert store.messages(sid)[: len(before)] == before
    pending = set()
    for message in context:
        pending.update(call.id for call in message.tool_calls)
        if message.role == "tool":
            assert message.tool_call_id in pending
            pending.remove(message.tool_call_id)
    assert not pending
    runtime.shutdown()


def test_summary_timeout_uses_bounded_reference_fallback(tmp_path):
    from ai_ecosystem.intelligence.models.providers import ModelMessage
    from ai_ecosystem.agent.executor.cancellation import CancellationToken
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions
    from ai_ecosystem.core.errors.exceptions import ModelTimeoutError

    def model(_):
        raise ModelTimeoutError("summary unavailable")

    agent, runtime, _, store = kit(tmp_path, model)
    agent.options = LoopOptions(context_tokens=4096, output_tokens=512)
    sid = store.create("history")
    task, _ = runtime.manager.create_task("test", "hello")
    store.attach(task.id, sid, "hello")
    for _index in range(8):
        store.append(sid, task.id, ModelMessage(role="user", content="old context " * 600))
    before = store.messages(sid)
    context = agent._context(sid, task.id, [], True, CancellationToken().child(10))
    assert context
    assert "fallback" in store.summary(sid)[1].lower()
    assert store.messages(sid)[: len(before)] == before
    assert len(agent._inference.journal.attempts(task.id)) <= 2
    runtime.shutdown()


def test_shared_request_budget_reserves_a_tool_free_answer(tmp_path):
    def model(request):
        if not request.tools:
            return ModelResponse(text="The observed value is blue.")
        return ModelResponse(tool_calls=[ModelToolCall(id="r", name="read", arguments={})])

    agent, runtime, registry, _ = kit(tmp_path, model)
    agent.options.max_requests = 3
    registry.register(Tool(name="read"), lambda _: ToolResult(success=True, output="blue"))
    task, _ = runtime.manager.create_task("test", "Look up the value")
    result = agent.run_task(task.id)
    assert result.status == "COMPLETED", result.reply
    assert result.reply == "The observed value is blue."
    assert (
        runtime.manager.get_context(task.id).metadata["agent_result"]["inference_usage"]["requests"]
        == 2
    )
    runtime.shutdown()


def test_json_action_mode_repairs_before_execution(tmp_path):
    replies = iter(
        [
            "broken {",
            '{"kind":"tool","tool":"read","arguments":{}}',
            '{"kind":"answer","answer":"read succeeded"}',
        ]
    )
    agent, runtime, registry, store = kit(tmp_path, lambda _: ModelResponse(text=next(replies)))
    agent._router._providers["script"].capabilities.tool_calling = False
    seen = []
    registry.register(
        Tool(name="read"), lambda _: seen.append(1) or ToolResult(success=True, output="observed")
    )
    sid = store.create("test")
    task, _ = runtime.manager.create_task("test", "read")
    store.attach(task.id, sid, "read")
    assert agent.run_task(task.id).reply == "read succeeded"
    assert seen == [1]
    runtime.shutdown()


def test_malformed_actions_stop_after_two_repairs_without_executing(tmp_path):
    agent, runtime, registry, _ = kit(tmp_path, lambda _: ModelResponse(text="broken {"))
    agent.options.tool_mode = "json"
    registry.register(Tool(name="read"), lambda _: pytest.fail("Malformed output executed"))
    task, _ = runtime.manager.create_task("test", "Read something")
    result = agent.run_task(task.id)
    assert result.status == "FAILED"
    usage = runtime.manager.get_context(task.id).metadata["agent_result"]["inference_usage"]
    assert usage["requests"] == 3
    assert "repair" in result.error.lower()
    runtime.shutdown()


def test_intermediate_model_timeout_uses_reserved_tool_free_finalization(tmp_path):
    from ai_ecosystem.core.errors.exceptions import ModelTimeoutError
    attempts = []
    def model(request):
        attempts.append(request)
        if len(attempts) == 1:
            raise ModelTimeoutError("inference timeout")
        assert not request.tools
        return ModelResponse(text="The earlier reasoning request timed out; no external action was taken.")
    agent, runtime, registry, _ = kit(tmp_path, model)
    registry.register(Tool(name="read"), lambda _: pytest.fail("No tool should start"))
    task, _ = runtime.manager.create_task("test", "Explain the result")
    result = agent.run_task(task.id)
    assert result.status == "COMPLETED", result.reply
    assert len(attempts) == 2
    runtime.shutdown()


def test_compact_json_grammar_keeps_full_tool_validation_at_execution(tmp_path):
    import json
    replies = iter([
        {"kind": "tool", "tool": "read", "arguments": {"path": 123}},
        {"kind": "tool", "tool": "read", "arguments": {"path": "a"}},
        {"kind": "answer", "answer": "The read returned actual data."},
    ])
    def model(request):
        assert request.response_schema["type"] == "object"
        assert "read" in request.response_schema["properties"]["tool"]["enum"]
        return ModelResponse(text=json.dumps(next(replies)))
    agent, runtime, registry, _ = kit(tmp_path, model)
    agent.options.tool_mode = "json"
    agent.options.compact_json = True
    executed = []
    registry.register(Tool(name="read", observation_only=True,
        input_schema={"required": ["path"], "properties": {"path": "string"}}),
        lambda args: executed.append(args["path"]) or ToolResult(success=True, output="actual data"))
    task, _ = runtime.manager.create_task("test", "Read file a")
    result = agent.run_task(task.id)
    assert executed == ["a"]
    assert result.status == "COMPLETED", result.reply
    runtime.shutdown()


def test_resume_settles_missing_tool_results_without_replay(tmp_path):
    from ai_ecosystem.intelligence.models.providers import ModelMessage

    agent, runtime, _, store = kit(
        tmp_path, lambda _: pytest.fail("Must not call model during reconciliation")
    )
    task, _ = runtime.manager.create_task("test", "do work")
    sid = store.create("test")
    store.attach(task.id, sid, "do work")
    store.append(
        sid,
        task.id,
        ModelMessage(
            role="assistant", tool_calls=[ModelToolCall(id="pending", name="write", arguments={})]
        ),
    )
    result = agent.resume(task.id)
    assert result.status == "FAILED"
    assert result.termination_unknown
    assert store.messages(sid)[-2]["message"]["tool_call_id"] == "pending"
    assert store.list()[0]["active_task"] == task.id
    runtime.shutdown()


def test_subagent_reasons_over_its_own_tool_result(tmp_path):
    from ai_ecosystem.agent.multi.manager import AgentRegistry
    from ai_ecosystem.agent.multi.definitions import AgentDefinition
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions
    from ai_ecosystem.tools.local.agent_tools import conversation_tools
    from ai_ecosystem.tools.registry.execution_ledger import ExecutionLedger
    from ai_ecosystem.core.models.domain import ToolCall

    def model(request):
        if request.messages[-1].role == "tool":
            return ModelResponse(text="Child observed the file.")
        assert request.messages[0].content == "Inspect the file"
        return ModelResponse(tool_calls=[ModelToolCall(id="child-read", name="read", arguments={})])

    agent, runtime, registry, store = kit(tmp_path, model)
    registry.register(Tool(name="read"), lambda _: ToolResult(success=True, output="file content"))
    definitions = AgentRegistry(runtime.db)
    definitions.register(
        AgentDefinition(id="researcher", name="Researcher", allowed_tools=["read"])
    )
    for tool, handler in conversation_tools(
        runtime,
        agent._router,
        registry,
        store,
        None,
        ExecutionLedger(runtime.db),
        definitions,
        LoopOptions(),
    ):
        registry.register(tool, handler)
    task, _ = runtime.manager.create_task("parent", "inspect")
    sid = store.create("Parent")
    store.attach(task.id, sid, "inspect")
    result = agent._runner.run(
        ToolCall(task_id=task.id, tool="agent.delegate", arguments={"goal": "Inspect the file"})
    )
    assert result.success
    assert result.output["reply"] == "Child observed the file."
    assert (
        store.messages(result.output["session_id"])[0]["message"]["content"] == "Inspect the file"
    )
    runtime.shutdown()


def test_subagent_continuation_is_scoped_to_parent_and_retains_child_history(tmp_path):
    from ai_ecosystem.agent.multi import AgentRegistry, AgentDefinition
    from ai_ecosystem.tools.local.agent_tools import conversation_tools
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions
    from ai_ecosystem.core.models.domain import ToolCall
    from ai_ecosystem.tools.registry.execution_ledger import ExecutionLedger

    def model(request):
        return ModelResponse(
            text="Remembered Mira"
            if any("Mira" in m.content for m in request.messages)
            else "No memory"
        )

    agent, runtime, registry, store = kit(tmp_path, model)
    definitions = AgentRegistry(runtime.db)
    definitions.register(AgentDefinition(id="researcher", name="Reader", allowed_tools=[]))
    for tool, handler in conversation_tools(
        runtime,
        agent._router,
        registry,
        store,
        None,
        ExecutionLedger(runtime.db),
        definitions,
        LoopOptions(),
    ):
        registry.register(tool, handler)
    parent, _ = runtime.manager.create_task("p", "parent")
    sid = store.create("Parent")
    store.attach(parent.id, sid, "parent")
    first = agent._runner.run(
        ToolCall(task_id=parent.id, tool="agent.delegate", arguments={"goal": "Remember Mira"})
    )
    assert first.success
    child_sid = first.output["session_id"]
    from ai_ecosystem.interface.api import RuntimeAPI, ApiError
    with pytest.raises(ApiError, match="parent"):
        RuntimeAPI(runtime, conversations=store).create_task("promote child", session_id=child_sid)
    second = agent._runner.run(
        ToolCall(
            task_id=parent.id,
            tool="agent.delegate",
            arguments={"goal": "What name?", "session_id": child_sid},
        )
    )
    assert second.success and second.output["reply"] == "Remembered Mira"
    assert second.output["session_id"] == child_sid
    promoted, _ = runtime.manager.create_task("promote", "promote")
    store.attach(promoted.id, child_sid, "promote")
    assert agent.run_task(promoted.id).status == "FAILED"
    assert runtime.manager.get_task(promoted.id).state.value == "FAILED"
    busy, _ = runtime.manager.create_task("busy", "busy")
    store.attach(busy.id, child_sid, "busy")
    before_ids = {task.id for task in runtime.tasks_repo.list()}
    busy_result = agent._runner.run(ToolCall(task_id=parent.id, tool="agent.delegate", arguments={"goal": "continue busy", "session_id": child_sid}))
    assert not busy_result.success
    new_tasks = [task for task in runtime.tasks_repo.list() if task.id not in before_ids]
    assert len(new_tasks) == 1 and new_tasks[0].state.value == "FAILED"
    assert store.list()[0]["active_task"] == parent.id
    other, _ = runtime.manager.create_task("other", "other")
    store.attach(other.id, store.create("Other"), "other")
    denied = agent._runner.run(
        ToolCall(
            task_id=other.id,
            tool="agent.delegate",
            arguments={"goal": "read", "session_id": child_sid},
        )
    )
    assert not denied.success and "parent" in denied.error.lower()
    runtime.shutdown()
