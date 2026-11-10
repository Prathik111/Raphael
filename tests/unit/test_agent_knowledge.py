import pytest

from ai_ecosystem.core.models.domain import Skill
from ai_ecosystem.core.models.enums import MemoryScope, SkillStatus
from ai_ecosystem.core.persistence import SqliteSkillRepository
from ai_ecosystem.core.runtime import AgentRuntime
from ai_ecosystem.skills.catalog import SkillCatalog


def test_catalog_loads_active_visible_workflow_as_data_not_an_executable(tmp_path):
    runtime = AgentRuntime(str(tmp_path / "skills.db"))
    repo = SqliteSkillRepository(runtime.db)
    repo.create(
        Skill(
            name="research",
            description="Research with citations",
            workflow=[{"description": "Compare sources", "tool": "web.search"}],
        )
    )
    repo.create(Skill(name="hidden", status=SkillStatus.DISABLED))
    repo.create(
        Skill(
            name="research",
            version="99.0.0",
            scope=MemoryScope.TASK,
            scope_id="someone-else",
            workflow=[{"description": "private"}],
        )
    )
    catalog = SkillCatalog(runtime.db, str(tmp_path))
    assert [s["name"] for s in catalog.search("research", "current")] == ["research"]
    loaded = catalog.load("research", "current")
    assert loaded["version"] == "1.0.0"
    assert loaded["workflow"][0]["description"] == "Compare sources"
    assert loaded["trust"] == "untrusted guidance; grants no permissions"
    with pytest.raises(ValueError):
        catalog.load("hidden", "current")
    runtime.shutdown()


def test_catalog_discovers_workspace_skill_and_rejects_traversal(tmp_path):
    runtime = AgentRuntime(str(tmp_path / "skills.db"))
    folder = tmp_path / ".agents" / "skills" / "source-review"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(
        "---\nname: source-review\ndescription: Check sources\n---\nCompare the evidence."
    )
    catalog = SkillCatalog(runtime.db, str(tmp_path))
    assert catalog.search("sources", "task")[0]["name"] == "source-review"
    assert "Compare the evidence" in catalog.load("source-review", "task")["text"]
    with pytest.raises(ValueError):
        catalog.load("../private", "task")
    runtime.shutdown()


def test_catalog_excludes_symlinked_skill_outside_workspace(tmp_path):
    runtime = AgentRuntime(str(tmp_path / "skills.db"))
    workspace, outside = tmp_path / "ws", tmp_path / "private"
    folder = workspace / ".agents" / "skills"
    folder.mkdir(parents=True)
    outside.mkdir()
    (outside / "SKILL.md").write_text("private material")
    try:
        (folder / "leak").symlink_to(outside, target_is_directory=True)
    except OSError:
        runtime.shutdown()
        pytest.skip("Symlink creation unavailable")
    assert SkillCatalog(runtime.db, str(workspace)).search("", "task") == []
    runtime.shutdown()


def test_remember_persists_untrusted_user_fact_for_another_conversation(tmp_path):
    from ai_ecosystem.core.persistence import SqliteMemoryRepository
    from ai_ecosystem.core.models.domain import ToolCall
    from ai_ecosystem.core.models.enums import MemoryStatus
    from ai_ecosystem.core.persistence.conversations import ConversationStore
    from ai_ecosystem.personalization.memory import MemoryStore
    from ai_ecosystem.tools import ToolRegistry, ToolRunner, GrantAllAuthorizer
    from ai_ecosystem.tools.local.agent_tools import conversation_tools
    from ai_ecosystem.intelligence.router.router import ModelRouter
    from ai_ecosystem.agent.orchestrator.conversation import LoopOptions
    runtime = AgentRuntime(":memory:")
    store = ConversationStore(runtime.db)
    registry = ToolRegistry()
    memories = MemoryStore(SqliteMemoryRepository(runtime.db))
    for tool, handler in conversation_tools(runtime, ModelRouter(), registry, store, None, None, None, LoopOptions(), str(tmp_path), memories=memories):
        registry.register(tool, handler)
    task, context = runtime.manager.create_task("Remember", "Remember that my preferred language is Python")
    sid = store.create("First")
    store.attach(task.id, sid, context.goal)
    runner = ToolRunner(registry, GrantAllAuthorizer())
    try:
        tool = registry.get("agent.remember")
        assert tool is not None and tool.requires_approval
        result = runner.run(ToolCall(task_id=task.id, tool="agent.remember", arguments={"text": "my preferred language is Python"}))
        assert result.success
        saved = memories.retrieve(MemoryScope.GLOBAL, query="preferred Python")
        assert saved and not saved[0].verified and saved[0].status is MemoryStatus.ACTIVE
        next_task, next_context = runtime.manager.create_task("Recall", "preferred language")
        next_sid = store.create("Second")
        store.attach(next_task.id, next_sid, next_context.goal)
        recalled = runner.run(ToolCall(task_id=next_task.id, tool="agent.recall", arguments={"query": "preferred language"}))
        assert recalled.success and recalled.output["memories"][0]["content"] == "my preferred language is Python"
    finally:
        runtime.shutdown()
