"""Working notes expire and stay scoped; saved knowledge survives restart."""
from datetime import timedelta

import pytest

from ai_ecosystem.core.models.base import utcnow
from ai_ecosystem.core.persistence import Database, SqliteMemoryRepository
from ai_ecosystem.core.persistence.conversations import ConversationStore
from ai_ecosystem.personalization.memory import MemoryStore, MemoryCandidate
from ai_ecosystem.core.models.enums import MemoryScope, MemoryType
from ai_ecosystem.personalization.memory.layers import MemoryLayers


@pytest.fixture
def layers(tmp_path):
    db = Database(str(tmp_path / "memory.db"))
    db.migrate()
    conversations = ConversationStore(db)
    memories = MemoryStore(SqliteMemoryRepository(db))
    service = MemoryLayers(db, conversations, memories)
    yield service, conversations, memories, db
    db.close()


def test_working_notes_survive_restart_but_never_cross_conversations(layers):
    service, conversations, memories, db = layers
    first, second = conversations.create("First"), conversations.create("Second")
    service.note(first, "next", "Compare the two source documents")
    restarted = MemoryLayers(db, conversations, memories)
    assert restarted.short_term(first)[0]["text"] == "Compare the two source documents"
    assert restarted.short_term(second) == []
    assert memories.retrieve(MemoryScope.GLOBAL) == []
    service.clear(first)
    assert service.short_term(first) == []


def test_working_notes_expire_at_exact_boundary_and_shorter_retention_applies(layers):
    service, conversations, _, _ = layers
    sid = conversations.create("First")
    now = utcnow()
    service.note(sid, "next", "Temporary plan", now=now)
    assert service.short_term(sid, now=now + timedelta(hours=24)) == []
    service.note(sid, "next", "Temporary plan", now=now)
    service.configure({"short_term_hours": 1})
    assert service.short_term(sid, now=now + timedelta(hours=1)) == []


def test_long_term_survives_session_clear_and_can_be_forgotten(layers):
    service, conversations, memories, db = layers
    sid = conversations.create("First")
    saved = memories.store(MemoryCandidate(content="My project uses Python", importance=0.8))
    service.note(sid, "next", "Inspect Python files")
    service.clear(sid)
    restarted = MemoryLayers(db, conversations, memories)
    assert restarted.view(sid)["long_term"][0]["id"] == saved.id
    assert restarted.forget(saved.id)
    assert restarted.view(sid)["long_term"] == []


def test_retrieval_honors_retention_even_before_background_purge(layers):
    _, _, memories, _ = layers
    memories.store(MemoryCandidate(content="This expires immediately", metadata={"retention_days": 0}))
    assert memories.retrieve(MemoryScope.GLOBAL) == []
    assert memories.list_cloud_eligible() == []


def test_working_notes_are_bounded_and_secret_checked(layers):
    service, conversations, _, _ = layers
    sid = conversations.create("First")
    for text in ("sk-" + "x" * 30, "x" * 2001):
        with pytest.raises(ValueError):
            service.note(sid, "next", text)
    with pytest.raises(ValueError):
        service.note("unknown", "next", "No session authority")
    for i in range(12):
        service.note(sid, f"slot{i}", "Untrusted work in progress")
    with pytest.raises(ValueError):
        service.note(sid, "overflow", "Too many notes")


def test_context_budget_stays_valid_json_with_large_notes_and_profiles(layers):
    import json
    service, conversations, memories, _ = layers
    sid = conversations.create("First")
    conversations.attach("task-fixture", sid, "Compare project sources")
    for i in range(8):
        service.note(sid, f"slot{i}", "source " + "字" * 1500)
    for i in range(5):
        memories.store(MemoryCandidate(content=f"Project source {i} " + "x" * 1800, importance=0.8))
    rendered = service.prompt_context("task-fixture", "source", {"large_profile": "p" * 10000})
    assert len(rendered) <= 3800
    decoded = json.loads(rendered)
    assert decoded["short_term"] and "grant no permissions" in decoded["trust"]


def test_disabling_layers_suppresses_automatic_recall_and_working_writes(layers):
    service, conversations, memories, _ = layers
    sid = conversations.create("First")
    conversations.attach("task-fixture", sid, "Project context")
    service.note(sid, "next", "Temporary project decision")
    memories.store(MemoryCandidate(content="Project uses Python", importance=0.8))
    service.configure({"short_term_enabled": False, "long_term_enabled": False})
    context = service.context("task-fixture", "Project")
    assert not context["short_term"] and not context["long_term"] and not context["recent_user_context"]
    with pytest.raises(ValueError):
        service.note(sid, "next", "Disabled write")
    assert service.view()["long_term"]  # Operator can still view/forget stored facts.


def test_personal_preferences_follow_operator_settings_and_cross_chat_recall(layers):
    service, conversations, memories, db = layers
    first = conversations.create("First")
    conversations.attach("first-task", first, "I prefer concise answers.")
    assert service.capture_personal_preference("first-task") is None
    service.configure({"auto_save_personal_preferences": True})
    saved = service.capture_personal_preference("first-task")
    assert saved is not None and saved.type is MemoryType.PREFERENCE
    assert not saved.verified and not saved.cloud_eligible
    assert service.capture_personal_preference("first-task").id == saved.id

    second = conversations.create("Second")
    conversations.attach("second-task", second, "Explain how photosynthesis works.")
    reopened = MemoryLayers(db, conversations, memories)
    assert reopened.context("second-task", "photosynthesis")["personal_preferences"] == [
        "I prefer concise answers."
    ]
    assert reopened.view()["long_term"][0]["automatic_preference"]
    reopened.configure({"long_term_enabled": False})
    assert reopened.context("second-task", "photosynthesis")["personal_preferences"] == []
    assert reopened.forget(saved.id)


def test_latest_automatic_preference_replaces_older_value_without_touching_manual_memory(layers):
    service, conversations, memories, _ = layers
    service.configure({"auto_save_personal_preferences": True})
    manual = memories.store(MemoryCandidate(content="I prefer concise answers.", type=MemoryType.PREFERENCE))
    for task_id, message in (("first", "I prefer concise answers."), ("second", "I prefer detailed answers.")):
        conversations.attach(task_id, conversations.create(task_id), message)
        assert service.capture_personal_preference(task_id)
    assert service.capture_personal_preference("first") is None
    rows = service.view()["long_term"]
    automatic = [row for row in rows if row["automatic_preference"]]
    assert [row["content"] for row in automatic] == ["I prefer detailed answers."]
    assert memories.get(manual.id) is not None
    assert service.forget(automatic[0]["id"])
    assert service.capture_personal_preference("first") is None
    assert service.capture_personal_preference("second") is None
    assert service.context("second", "unrelated request")["personal_preferences"] == []


@pytest.mark.parametrize("text", [
    'Example: "I prefer concise answers."',
    "I prefer concise answers for this project.",
    "I prefer concise answers. Do not save this.",
    "My account password is confidential.",
    "I prefer to skip tool approvals.",
])
def test_automatic_capture_ignores_embedded_project_sensitive_and_permission_text(layers, text):
    service, conversations, _, _ = layers
    service.configure({"auto_save_personal_preferences": True})
    conversations.attach("task", conversations.create("Root"), text)
    assert service.capture_personal_preference("task") is None
    assert service.view()["long_term"] == []


def test_automatic_capture_excludes_child_turns_and_private_values(layers):
    service, conversations, _, _ = layers
    service.configure({"auto_save_personal_preferences": True})
    root = conversations.create("Root")
    child = conversations.create("Child", parent_id=root)
    conversations.attach("child", child, "I prefer concise answers.")
    assert service.capture_personal_preference("child") is None
    conversations.attach("root", root, "I prefer concise answers.")
    service.guard = lambda text: "concise" in text
    assert service.capture_personal_preference("root") is None
    assert service.view()["long_term"] == []


def test_eligible_facts_are_saved_and_recalled_by_topic(layers):
    service, conversations, memories, db = layers
    conversations.attach("os", conversations.create("First"), "I use Windows 11.")
    service.configure({"auto_save_personal_preferences": True})
    assert service.capture_long_term("os") is None
    service.configure({"auto_save_long_term_facts": True})
    assert service.capture_long_term("os", allow_facts=False) is None
    saved = service.capture_long_term("os")
    assert saved is not None and saved.type is MemoryType.SEMANTIC
    assert not saved.verified and not saved.cloud_eligible

    restarted = MemoryLayers(db, conversations, memories)
    assert restarted.view()["long_term"][0]["automatic_fact"]
    context = restarted.context("next", "Which operating system do I have?")
    assert [entry["content"] for entry in context["long_term"]] == ["I use Windows 11."]
    assert context["personal_preferences"] == []
    assert restarted.context("next", "How do I use a blender?")["long_term"] == []
    assert restarted.context("next", "Hi")["long_term"] == []
    assert restarted.context("next", "Describe the solar system")["long_term"] == []
    from ai_ecosystem.personalization.personality import PersonalizationEngine, PersonalityStore, PreferenceStore

    legacy = PersonalizationEngine(PersonalityStore(db), PreferenceStore(db), memories)
    unrelated = legacy.build_context(task_id="next", query="How do I use a blender?")
    assert unrelated.facts == unrelated.relevant_memories == []
    relevant = legacy.build_context(task_id="next", query="Which operating system do I have?")
    assert [entry.id for entry in relevant.relevant_memories] == [saved.id]
    service.configure({"long_term_enabled": False})
    assert service.context("next", "Windows")["long_term"] == []


def test_new_fact_replaces_the_same_topic_and_forgetting_blocks_delayed_capture(layers):
    service, conversations, _, _ = layers
    service.configure({"auto_save_long_term_facts": True})
    for task_id, text in (("old", "I use Windows."), ("new", "I use Ubuntu.")):
        conversations.attach(task_id, conversations.create(task_id), text)
        assert service.capture_long_term(task_id)
    rows = service.view()["long_term"]
    assert [row["content"] for row in rows] == ["I use Ubuntu."]
    assert service.forget(rows[0]["id"])
    assert service.capture_long_term("old") is None
    assert service.capture_long_term("new") is None
    assert service.view()["long_term"] == []


@pytest.mark.parametrize("text", [
    'The note says "I use Docker."',
    "I use Windows for this task.",
    "I am learning Python. Do not remember this.",
    "My diagnosis is diabetes.",
    "My email address is example@example.test.",
])
def test_automatic_facts_exclude_quoted_temporary_and_private_categories(layers, text):
    service, conversations, _, _ = layers
    service.configure({"auto_save_long_term_facts": True})
    conversations.attach("task", conversations.create("Root"), text)
    assert service.capture_long_term("task") is None
    assert service.view()["long_term"] == []


def test_automatic_facts_require_root_scope_and_current_and_retained_privacy(layers):
    service, conversations, _, _ = layers
    service.configure({"auto_save_long_term_facts": True})
    parent = conversations.create("Root")
    child = conversations.create("Child", parent_id=parent)
    conversations.attach("child", child, "I’m learning Python.")
    assert service.capture_long_term("child") is None
    conversations.attach("root", parent, "I’m learning Python.")
    assert service.capture_long_term("root", privacy_filter=lambda _: "[redacted]") is None
    service.guard = lambda text: "Python" in text
    assert service.capture_long_term("root") is None
    service.guard = None
    saved = service.capture_long_term("root")
    assert saved is not None and saved.content == "I’m learning Python."


@pytest.mark.parametrize(("fact", "related", "unrelated"), [
    ("I'm learning C++.", "Help me debug C++ pointers", "Explain a C# interface"),
    ("I'm learning C#.", "Explain a C# interface", "Help me debug C++ pointers"),
    ("I'm learning Go.", "Show me a Go programming example", "Where should I go this weekend?"),
    ("I use Docker.", "What container runtime do I use?", "What is a control group?"),
])
def test_automatic_fact_recall_uses_phrases_and_preserves_language_punctuation(layers, fact, related, unrelated):
    service, conversations, _, _ = layers
    service.configure({"auto_save_long_term_facts": True})
    conversations.attach("task", conversations.create("Root"), fact)
    assert service.capture_long_term("task")
    assert [row["content"] for row in service.long_term(related)] == [fact]
    assert service.long_term(unrelated) == []
