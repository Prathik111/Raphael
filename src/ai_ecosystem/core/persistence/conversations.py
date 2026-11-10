"""Durable ordered transcript shared by the model, desktop, and recovery."""

from __future__ import annotations

import json
import uuid
import builtins
import threading

from ai_ecosystem.core.models.base import utcnow
from ai_ecosystem.core.persistence.sqlite import Database
from ai_ecosystem.core.secrets import sanitize
from ai_ecosystem.intelligence.models.providers import ModelMessage


class ConversationStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._draft_lock = threading.Lock()
        self._drafts: dict[str, str] = {}

    def set_draft(self, task_id: str, text: str) -> None:
        with self._draft_lock:
            if text:
                self._drafts[task_id] = text[-16000:]
            else:
                self._drafts.pop(task_id, None)

    def draft(self, task_id: str) -> dict:
        with self._draft_lock:
            return {"text": self._drafts.get(task_id, ""), "verified": False, "ephemeral": True}

    def create(self, title: str, parent_id: str | None = None) -> str:
        sid = uuid.uuid4().hex
        self.db.execute(
            "INSERT INTO conversations VALUES (?, ?, ?, NULL, ?)",
            (sid, str(sanitize(title))[:120], parent_id, utcnow().isoformat()),
        )
        return sid

    def import_legacy(self, runtime) -> None:
        """Preserve old task prompts/replies as separate conversations once."""
        from ai_ecosystem.core.models.enums import TaskState

        if self.db.query("SELECT value FROM meta WHERE key='conversations_imported'"):
            return
        for task in runtime.manager._tasks.list():
            if self.session_for(task.id):
                continue
            ctx = runtime.manager.get_context(task.id)
            if ctx is None:
                continue
            sid = self.create(task.title)
            self.attach(task.id, sid, ctx.goal or task.title)
            result = ctx.metadata.get("agent_result", {})
            reply = result.get("reply") or result.get("error") or result.get("summary")
            if reply:
                self.append(sid, task.id, ModelMessage(role="assistant", content=reply))
            if task.state in {TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED}:
                self.release(sid, task.id)
        self.db.execute("INSERT OR REPLACE INTO meta VALUES ('conversations_imported', '1')")

    def list(self) -> list[dict]:
        return [
            dict(
                zip(
                    ("session_id", "title", "parent_id", "active_task", "created_at"),
                    row,
                    strict=True,
                )
            )
            for row in self.db.query(
                "SELECT * FROM conversations WHERE parent_id IS NULL ORDER BY created_at DESC"
            )
        ]

    def attach(self, task_id: str, session_id: str, goal: str) -> None:
        with self.db.transaction():
            changed, _ = self.db.write(
                "UPDATE conversations SET active_task=? WHERE id=? AND active_task IS NULL",
                (task_id, session_id),
            )
            if not changed:
                raise ValueError(
                    "Conversation is unknown or already has a running turn; inspect or reconcile it before continuing"
                )
            self.db.execute("INSERT INTO conversation_turns VALUES (?, ?)", (task_id, session_id))
            self.append(session_id, task_id, ModelMessage(role="user", content=goal))

    def release(self, sid: str, task_id: str) -> None:
        self.db.execute(
            "UPDATE conversations SET active_task=NULL WHERE id=? AND active_task=?", (sid, task_id)
        )

    def session_for(self, task_id: str) -> str | None:
        rows = self.db.query(
            "SELECT session_id FROM conversation_turns WHERE task_id=?", (task_id,)
        )
        return rows[0][0] if rows else None

    def append(self, sid: str, task_id: str, message: ModelMessage) -> int:
        _, seq = self.db.write(
            "INSERT INTO conversation_messages(session_id, task_id, message, created_at) VALUES (?, ?, ?, ?)",
            (
                sid,
                task_id,
                json.dumps(sanitize(message.model_dump()), ensure_ascii=False),
                utcnow().isoformat(),
            ),
        )
        return seq

    def messages(self, sid: str, after: int = 0) -> builtins.list[dict]:
        return [
            {"seq": seq, "task_id": task, "message": json.loads(message), "created_at": created}
            for seq, task, message, created in self.db.query(
                "SELECT seq, task_id, message, created_at FROM conversation_messages WHERE session_id=? AND seq>? ORDER BY seq",
                (sid, after),
            )
        ]

    def summary(self, sid: str) -> tuple[int, str]:
        rows = self.db.query(
            "SELECT upto_seq, content FROM conversation_summaries WHERE session_id=?", (sid,)
        )
        return rows[0] if rows else (0, "")

    def settle_pending(self, sid: str, task_id: str) -> None:
        pending = {}
        for row in self.messages(sid):
            if row["task_id"] != task_id:
                continue
            message = row["message"]
            for call in message.get("tool_calls", []):
                pending[call["id"]] = call["name"]
            pending.pop(message.get("tool_call_id"), None)
        for call_id, name in pending.items():
            self.append(
                sid,
                task_id,
                ModelMessage(
                    role="tool",
                    name=name,
                    tool_call_id=call_id,
                    content='{"status":"error","summary":"Interrupted tool call has unknown outcome. Reconcile external state before retrying."}',
                ),
            )

    def summarize(self, sid: str, upto: int, content: str) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO conversation_summaries VALUES (?, ?, ?)",
            (sid, upto, str(sanitize(content))),
        )
