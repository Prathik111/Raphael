import json

from ai_ecosystem.core.runtime import AgentRuntime
from ai_ecosystem.core.events.bus import Event
from ai_ecosystem.core.models.enums import EventType
from ai_ecosystem.learning.runtime import RuntimeFeedback


def test_feedback_is_disabled_by_default_and_never_captures_tool_arguments(tmp_path):
    runtime = AgentRuntime(str(tmp_path / "feedback.db"))
    feedback = RuntimeFeedback(runtime)
    runtime.bus.publish(
        Event(
            event_type=EventType.TOOL_COMPLETED,
            task_id="t",
            payload={"tool": "read", "arguments": {"private": "do-not-store"}},
        )
    )
    assert feedback.status()["mode"] == "DISABLED"
    assert feedback.status()["event_count"] == 0
    assert runtime.db.query("SELECT COUNT(*) FROM usage_events")[0][0] == 0
    runtime.shutdown()


def test_opted_in_feedback_generates_reviewable_hints_without_adoption(tmp_path):
    runtime = AgentRuntime(str(tmp_path / "feedback.db"))
    feedback = RuntimeFeedback(runtime, "LEARNING_ENABLED")
    for _ in range(3):
        runtime.bus.publish(
            Event(
                event_type=EventType.TOOL_FAILED,
                task_id="t",
                payload={
                    "tool": "lookup",
                    "error": "private-content",
                    "arguments": {"text": "private-content"},
                },
            )
        )
    runtime.bus.publish(Event(event_type=EventType.TASK_FAILED, task_id="t"))
    status = feedback.status()
    assert status["proposals"]
    assert all(p["status"] == "PROPOSED" for p in status["proposals"])
    assert "private-content" not in json.dumps(status)
    assert runtime.db.query("SELECT COUNT(*) FROM memories")[0][0] == 0
    assert runtime.db.query("SELECT COUNT(*) FROM preferences")[0][0] == 0
    runtime.shutdown()
