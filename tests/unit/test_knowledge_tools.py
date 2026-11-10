"""Memory writes and vault imports retain approval and conversation boundaries."""
import json
import pytest

from ai_ecosystem.core.models.domain import ToolCall
from ai_ecosystem.core.models.enums import MemoryScope
from ai_ecosystem.core.persistence import SqliteMemoryRepository
from ai_ecosystem.core.persistence.conversations import ConversationStore
from ai_ecosystem.core.runtime import AgentRuntime
from ai_ecosystem.personalization.memory import MemoryStore
from ai_ecosystem.personalization.memory.layers import MemoryLayers
from ai_ecosystem.personalization.memory.obsidian import ObsidianVault
from ai_ecosystem.tools import ToolRegistry, ToolRunner, GrantAllAuthorizer, DenyAllAuthorizer
from ai_ecosystem.tools.local.knowledge import knowledge_tools
from ai_ecosystem.security import AuthorizationManager, Policy, PolicyEngine, ApprovalStore


def test_note_scoping_and_approved_note_import_across_conversations(tmp_path):
    runtime = AgentRuntime(":memory:")
    conversations = ConversationStore(runtime.db)
    memories = MemoryStore(SqliteMemoryRepository(runtime.db))
    layers = MemoryLayers(runtime.db, conversations, memories)
    vault = ObsidianVault(runtime.db)
    (tmp_path / "Project.md").write_text("# Project\nPython is our project language.", encoding="utf-8")
    identity = vault.configure({"enabled": True, "vault_path": str(tmp_path)})["vault_id"]
    registry = ToolRegistry()
    for tool, handler in knowledge_tools(runtime, conversations, layers, vault):
        registry.register(tool, handler)
    runner = ToolRunner(registry, GrantAllAuthorizer())
    first, context = runtime.manager.create_task("Notes", "Read my project notes")
    sid = conversations.create("First")
    conversations.attach(first.id, sid, context.goal)
    other, other_context = runtime.manager.create_task("Other", "Different conversation")
    other_sid = conversations.create("Other")
    conversations.attach(other.id, other_sid, other_context.goal)
    try:
        call = ToolCall(task_id=first.id, tool="agent.note", arguments={"key": "next", "text": "Compare sources next"})
        assert runner.run(call).success
        assert layers.context(first.id, "sources")["short_term"]
        assert layers.context(other.id, "sources")["short_term"] == []
        assert not registry.handler("agent.note")({"key": "next", "text": "No task scope"}).success
        args = {"vault_id": identity, "path": "Project.md", "excerpt": "Python is our project language."}
        tool = registry.get("obsidian.import")
        authorizer = AuthorizationManager(registry, policy_engine=PolicyEngine(Policy(deny_critical=False)), approval_store=ApprovalStore())
        pending = authorizer.authorize(first.id, tool, ToolCall(task_id=first.id, tool=tool.name, arguments=args))
        assert pending.decision.value == "PENDING" and tool.requires_approval
        assert not ToolRunner(registry, DenyAllAuthorizer()).run(ToolCall(task_id=first.id, tool=tool.name, arguments=args)).success
        assert not memories.retrieve(MemoryScope.GLOBAL)
        imported = runner.run(ToolCall(task_id=first.id, tool=tool.name, arguments=args))
        assert imported.success
        recalled = layers.context(other.id, "Python language")["long_term"]
        assert recalled[0]["content"] == args["excerpt"] and not recalled[0]["verified"]
        assert memories.get(imported.output["memory_id"]).metadata["note_sha256"]
        assert (tmp_path / "Project.md").read_text(encoding="utf-8") == "# Project\nPython is our project language."
        child, child_context = runtime.manager.create_task("Child", "Read notes")
        child_sid = conversations.create("Child", parent_id=sid)
        conversations.attach(child.id, child_sid, child_context.goal)
        assert not runner.run(ToolCall(task_id=child.id, tool=tool.name, arguments=args)).success
        assert not runner.run(ToolCall(task_id=other.id, tool=tool.name, arguments={**args, "excerpt": "Invented fact"})).success
        assert "never" in json.dumps(layers.context(other.id, "Python"))
    finally:
        runtime.shutdown()


def test_memory_controls_are_authenticated_and_do_not_offer_direct_vault_tool_execution(tmp_path):
    import urllib.request
    import urllib.error
    import pytest
    from ai_ecosystem.interface import RuntimeAPI, LocalHttpServer
    runtime = AgentRuntime(":memory:")
    conversations = ConversationStore(runtime.db)
    layers = MemoryLayers(runtime.db, conversations, MemoryStore(SqliteMemoryRepository(runtime.db)))
    vault = ObsidianVault(runtime.db)
    server = LocalHttpServer(RuntimeAPI(runtime, memory_layers=layers, obsidian=vault), auth_token="knowledge-fixture-auth").start()
    try:
        with pytest.raises(urllib.error.HTTPError) as denied:
            urllib.request.urlopen(server.url + "/memory")
        assert denied.value.code == 401
        def request(path, body=None):
            data = None if body is None else json.dumps(body).encode()
            req = urllib.request.Request(server.url + path, data=data, headers={"Authorization": "Bearer knowledge-fixture-auth", "Content-Type": "application/json"})
            with urllib.request.urlopen(req) as result:
                return json.load(result)
        assert request("/memory")["settings"]["short_term_hours"] == 24
        assert request("/settings/memory", {"short_term_hours": 72})["short_term_hours"] == 72
        assert request("/settings/obsidian", {"enabled": True, "vault_path": str(tmp_path)})["enabled"]
        with pytest.raises(urllib.error.HTTPError) as forbidden:
            request("/obsidian/read", {"path": "Project.md"})
        assert forbidden.value.code == 404
    finally:
        server.stop()
        runtime.shutdown()


@pytest.mark.parametrize("retired", ["provider", "mcp"])
def test_retained_turn_privacy_blocks_vault_and_working_note_secrets_before_events(tmp_path, monkeypatch, retired):
    from ai_ecosystem.agent.executor.cancellation import CancellationToken
    from ai_ecosystem.agent.orchestrator.conversation import ConversationAgent
    from ai_ecosystem.core.events import EventBus, InMemoryEventStore
    from ai_ecosystem.core.models.domain import Tool
    from ai_ecosystem.intelligence.models.compatible import CompatibleModelProvider, CompatibleSettings
    from ai_ecosystem.intelligence.router.router import ModelRouter, ProviderProfile
    secret = "ordinary-format-retired-service-fixture"
    runtime = AgentRuntime(":memory:")
    conversations, registry, router = ConversationStore(runtime.db), ToolRegistry(), ModelRouter()
    monkeypatch.setenv("RETIRED_FIXTURE_AUTH", secret)
    if retired == "provider":
        provider = CompatibleModelProvider(CompatibleSettings(endpoint="http://127.0.0.1:1234/v1", model="fixture", api_key_env="RETIRED_FIXTURE_AUTH"))
        router.register(provider, ProviderProfile(local=True))
    else:
        registry.register(Tool(name="mcp.fixture", capabilities=["mcp-external"]), lambda _: None,
                          argument_guard=lambda arguments: "retired private value" if secret in json.dumps(arguments) else None)
    agent = ConversationAgent(runtime, router, registry, ToolRunner(registry, GrantAllAuthorizer()), conversations)
    agent._known_privacy_guards()
    token = CancellationToken()
    token.privacy_filter = agent._safe_text
    router.clear()
    registry.unregister("mcp.fixture")
    bus, events = EventBus(), InMemoryEventStore()
    events.attach(bus)
    memories = MemoryStore(SqliteMemoryRepository(runtime.db))
    layers, vault = MemoryLayers(runtime.db, conversations, memories), ObsidianVault(runtime.db)
    (tmp_path / "Project.md").write_text(secret, encoding="utf-8")
    identity = vault.configure({"enabled": True, "vault_path": str(tmp_path)})["vault_id"]
    for tool, handler in knowledge_tools(runtime, conversations, layers, vault):
        registry.register(tool, handler, argument_guard=lambda arguments: None if layers.safe(json.dumps(arguments)) else "Private content withheld")
    task, context = runtime.manager.create_task("Read", "Read my note")
    sid = conversations.create("First")
    conversations.attach(task.id, sid, context.goal)
    runner = ToolRunner(registry, GrantAllAuthorizer(), bus)
    try:
        result = runner.run(ToolCall(task_id=task.id, tool="obsidian.read", arguments={"vault_id": identity, "path": "Project.md"}), cancel_token=token)
        assert not result.success
        note = runner.run(ToolCall(task_id=task.id, tool="agent.note", arguments={"key": "next", "text": secret}), cancel_token=token)
        assert not note.success
        assert not layers.short_term(sid)
        assert secret not in json.dumps([event.model_dump(mode="json") for event in events.list()])
    finally:
        runtime.shutdown()
