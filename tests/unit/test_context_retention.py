from ai_ecosystem.agent.executor.cancellation import CancellationToken
from ai_ecosystem.agent.orchestrator.context import ContextEngine
from ai_ecosystem.agent.orchestrator.inference import InferenceRuntime, InferenceLimits, InferenceJournal
from ai_ecosystem.core.runtime import AgentRuntime
from ai_ecosystem.core.persistence.conversations import ConversationStore
from ai_ecosystem.intelligence.models.providers import MockModelProvider, ModelCapabilities, ModelMessage, ModelRequest, ModelResponse
from ai_ecosystem.intelligence.router.router import ModelRouter, ProviderProfile


def test_compaction_includes_middle_user_decisions_not_only_first_and_last_records():
    runtime = AgentRuntime(":memory:")
    store, router, summaries = ConversationStore(runtime.db), ModelRouter(), []
    def model(request):
        summaries.append(request.prompt)
        return ModelResponse(text="Retain user's SQLite decision; original records remain available.")
    router.register(MockModelProvider("local", ModelCapabilities(context_length=8192), model), ProviderProfile(local=True))
    sid = store.create("Long task")
    for index in range(24):
        store.append(sid, "task", ModelMessage(role="user" if index == 5 else "assistant",
            content="Critical user decision: use SQLite, never PostgreSQL." if index == 5 else "fixture " * 180))
    token = CancellationToken().child(30)
    inference = InferenceRuntime(router, InferenceJournal(runtime.db), "task", sid, token, InferenceLimits())
    try:
        ContextEngine(store, inference, lambda text: text).render(sid, "task", True,
            ModelRequest(system="Fixture", max_tokens=512), token)
        assert summaries and "Critical user decision: use SQLite" in summaries[0]
    finally:
        runtime.shutdown()


def test_old_memory_projection_is_not_replayed_or_consolidated_but_current_memory_survives_compaction():
    runtime = AgentRuntime(":memory:")
    store, router, summaries = ConversationStore(runtime.db), ModelRouter(), []
    def model(request):
        summaries.append(request.prompt)
        return ModelResponse(text="Conversation chatter summarized")
    router.register(MockModelProvider("local", ModelCapabilities(context_length=8192), model), ProviderProfile(local=True))
    sid = store.create("Memory lifecycle")
    store.append(sid, "old-task", ModelMessage(role="user", internal=True, name="runtime.memory_context", content="EXPIRED_WORKING_NOTE"))
    store.append(sid, "current-task", ModelMessage(role="user", internal=True, name="runtime.memory_context", content="CURRENT_WORKING_NOTE"))
    for _ in range(24):
        store.append(sid, "current-task", ModelMessage(role="assistant", content="fixture " * 180))
    token = CancellationToken().child(30)
    inference = InferenceRuntime(router, InferenceJournal(runtime.db), "current-task", sid, token, InferenceLimits())
    try:
        messages = ContextEngine(store, inference, lambda text: text).render(sid, "current-task", True,
            ModelRequest(system="Fixture", max_tokens=512), token)
        projected = " ".join(message.content for message in messages)
        assert "EXPIRED_WORKING_NOTE" not in projected
        assert "CURRENT_WORKING_NOTE" in projected
        assert summaries and all("WORKING_NOTE" not in prompt for prompt in summaries)
    finally:
        runtime.shutdown()
