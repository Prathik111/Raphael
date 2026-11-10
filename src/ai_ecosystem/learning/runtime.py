"""Opt-in, content-free runtime feedback feeding reviewable learning proposals."""

from __future__ import annotations

import hashlib
import json
import re
import threading

from ai_ecosystem.core.models.enums import EventType
from ai_ecosystem.core.persistence import (
    SqliteUsageEventRepository,
    SqliteUsagePatternRepository,
    SqliteLearningProposalRepository,
)
from ai_ecosystem.core.errors.exceptions import DomainValidationError
from ai_ecosystem.core.secrets import sanitize
from ai_ecosystem.learning.models import ObservationMode, ObservationPolicy, UsageEvent
from ai_ecosystem.learning.observer import UsageObserver, PatternDetector, ProposalEngine


class RuntimeFeedback:
    def __init__(self, runtime, mode: str = "DISABLED", registry=None):
        self.runtime, self.registry = runtime, registry
        self.observer = UsageObserver(
            ObservationPolicy(mode=ObservationMode(mode)),
            SqliteUsageEventRepository(runtime.db),
            runtime.bus,
        )
        self.proposals = SqliteLearningProposalRepository(runtime.db)
        self.patterns = SqliteUsagePatternRepository(runtime.db)
        self._lock = threading.RLock()
        self._seen: set[str] = set()
        for kind in (
            EventType.TOOL_COMPLETED,
            EventType.TOOL_FAILED,
            EventType.TASK_COMPLETED,
            EventType.TASK_FAILED,
        ):
            runtime.bus.subscribe(kind, self._event)

    def _event(self, event):
        if self.observer.mode is ObservationMode.DISABLED:
            return
        with self._lock:
            if event.event_type in {EventType.TOOL_COMPLETED, EventType.TOOL_FAILED}:
                tool = self.registry.get(event.payload.get("tool", "")) if self.registry else None
                name = (tool.action_identity or tool.name) if tool else "unavailable_tool"
                self.observer.observe_tool(
                    str(sanitize(name)), event.event_type is EventType.TOOL_COMPLETED
                )
                return
            task_id = event.task_id or ""
            if task_id in self._seen:
                return
            if len(self._seen) >= 10000:
                self._seen.clear()
            self._seen.add(task_id)
            self.observer.observe_task(
                "runtime_completed"
                if event.event_type is EventType.TASK_COMPLETED
                else "runtime_failed",
                event.event_type is EventType.TASK_COMPLETED,
            )
            from ai_ecosystem.agent.orchestrator.inference import InferenceJournal

            for attempt in InferenceJournal(self.runtime.db).attempts(task_id):
                self.observer.record(
                    UsageEvent(
                        category="model",
                        action="local-inference",
                        success=attempt["status"] == "COMPLETED",
                        duration_ms=attempt["elapsed_s"] * 1000,
                        metadata={
                            "stage": attempt["stage"],
                            "usage_source": attempt["usage_source"],
                        },
                    )
                )
            if self.observer.mode is not ObservationMode.LEARNING_ENABLED:
                return
            recent = [
                UsageEvent.model_validate_json(row[0])
                for row in self.runtime.db.query(
                    "SELECT snapshot FROM usage_events ORDER BY updated_at DESC LIMIT 1000"
                )
            ][::-1]
            for pattern in PatternDetector().detect(recent):
                signature = re.sub(
                    r"x\d+\b", "", json.dumps([pattern.pattern_type, pattern.evidence[:1]])
                )
                key = "runtime_feedback:" + hashlib.sha256(signature.encode()).hexdigest()
                with self.runtime.db.transaction():
                    if self.runtime.db.query("SELECT value FROM meta WHERE key=?", (key,)):
                        continue
                    try:
                        proposal = ProposalEngine(self.runtime.bus).propose(pattern)
                    except DomainValidationError:
                        continue
                    proposal.provenance["limits"] = (
                        "Runtime completion/failure signals; not independent task correctness"
                    )
                    self.patterns.create(pattern)
                    self.proposals.create(proposal)
                    self.runtime.db.write("INSERT INTO meta VALUES (?, ?)", (key, proposal.id))

    def status(self) -> dict:
        count = len(self.observer.session_events())
        proposals = [
            json.loads(row[0])
            for row in self.runtime.db.query(
                "SELECT snapshot FROM learning_proposals ORDER BY updated_at DESC LIMIT 20"
            )
        ]
        return sanitize(
            {
                "mode": self.observer.mode.value,
                "event_count": count,
                "proposals": proposals,
                "automatic_adoption": False,
            }
        )
