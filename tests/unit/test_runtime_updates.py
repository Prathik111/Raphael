from threading import Event, Thread

import pytest

from ai_ecosystem.core.runtime import AgentRuntime
from ai_ecosystem.intelligence.models.providers import MockModelProvider
from ai_ecosystem.intelligence.router.router import ModelRouter, ProviderProfile, RoutingRequirements
from ai_ecosystem.skills.catalog import SkillCatalog


def test_provider_selection_survives_concurrent_settings_replacement():
    router = ModelRouter()
    provider = MockModelProvider("old")
    router.register(provider, ProviderProfile(local=True))
    entered, release = Event(), Event()
    original = router._privacy_allowed
    results = []

    def pause(profile, requirements):
        entered.set()
        assert release.wait(3)
        return original(profile, requirements)

    router._privacy_allowed = pause
    def select():
        try:
            results.append(router.select(RoutingRequirements()))
        except Exception as exc:
            results.append(exc)

    thread = Thread(target=select)
    thread.start()
    try:
        assert entered.wait(3)
        router.clear()
    finally:
        release.set()
        thread.join(3)
    assert results == [provider]


def test_router_snapshot_retains_original_providers_and_profiles():
    router = ModelRouter()
    old, new = MockModelProvider("old"), MockModelProvider("new")
    router.register(old, ProviderProfile(local=True))
    snapshot = router.snapshot()
    router.replace([(new, ProviderProfile(local=True))])
    assert snapshot.select(RoutingRequirements()) is old
    assert router.select(RoutingRequirements()) is new


@pytest.mark.parametrize("operation", ["load", "search"])
def test_skill_growth_between_discovery_and_read_fails_closed(tmp_path, operation):
    runtime = AgentRuntime(":memory:")
    path = tmp_path / ".agents/skills/sample/SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text("description: fixture")
    catalog = SkillCatalog(runtime.db, str(tmp_path))
    original = catalog._files
    def growing_files():
        files = original()
        path.write_text("x" * 70000)
        return files
    catalog._files = growing_files
    try:
        with pytest.raises(ValueError):
            catalog.load("sample", "task") if operation == "load" else catalog.search("", "task")
    finally:
        runtime.shutdown()


def test_configured_fallback_handles_provider_failure_with_shared_budget(tmp_path):
    from ai_ecosystem.agent.orchestrator.conversation import ConversationAgent, LoopOptions
    from ai_ecosystem.core.persistence.conversations import ConversationStore
    from ai_ecosystem.intelligence.models.providers import ModelCapabilities, ModelResponse
    from ai_ecosystem.core.errors.exceptions import ModelUnavailableError
    from ai_ecosystem.tools import ToolRegistry, ToolRunner, GrantAllAuthorizer
    runtime = AgentRuntime(":memory:")
    router = ModelRouter()
    def fail(_):
        raise ModelUnavailableError("synthetic primary failure")
    for name, handler in (("primary", fail), ("fallback", lambda _: ModelResponse(text="Recovered answer"))):
        router.register(MockModelProvider(name, ModelCapabilities(tool_calling=True), handler), ProviderProfile(local=True))
    registry = ToolRegistry()
    store = ConversationStore(runtime.db)
    agent = ConversationAgent(runtime, router, registry, ToolRunner(registry, GrantAllAuthorizer()), store,
        LoopOptions(provider_id="primary", fallback_provider_id="fallback"))
    task, _ = runtime.manager.create_task("Test", "Say hello")
    try:
        result = agent.run_task(task.id)
        assert result.status == "COMPLETED" and result.reply == "Recovered answer"
        context = runtime.manager.get_context(task.id)
        assert context.metadata["agent_result"]["inference_usage"]["requests"] == 2
    finally:
        runtime.shutdown()


def test_configured_fallback_handles_exhausted_malformed_action_repairs(tmp_path):
    from ai_ecosystem.agent.orchestrator.conversation import ConversationAgent, LoopOptions
    from ai_ecosystem.core.persistence.conversations import ConversationStore
    from ai_ecosystem.intelligence.models.providers import ModelResponse
    from ai_ecosystem.tools import ToolRegistry, ToolRunner, GrantAllAuthorizer
    runtime = AgentRuntime(":memory:")
    router, registry, store = ModelRouter(), ToolRegistry(), ConversationStore(runtime.db)
    router.register(MockModelProvider("primary", handler=lambda _: ModelResponse(text="truncated action", finish_reason="length")), ProviderProfile(local=True))
    router.register(MockModelProvider("fallback", handler=lambda _: ModelResponse(text='{"kind":"answer","answer":"Recovered"}')), ProviderProfile(local=True))
    agent = ConversationAgent(runtime, router, registry, ToolRunner(registry, GrantAllAuthorizer()), store,
        LoopOptions(provider_id="primary", fallback_provider_id="fallback", tool_mode="json"))
    task, _ = runtime.manager.create_task("Test", "Say hello")
    try:
        result = agent.run_task(task.id)
        assert result.status == "COMPLETED" and result.reply == "Recovered"
    finally:
        runtime.shutdown()
