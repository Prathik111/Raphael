"""Bounded conversation working notes and operator-managed persistent memory."""
from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field

from ai_ecosystem.core.models.base import utcnow
from ai_ecosystem.core.models.domain import Memory
from ai_ecosystem.core.models.enums import MemoryScope, MemoryType
from ai_ecosystem.personalization.memory.models import MemoryCandidate
from ai_ecosystem.personalization.memory.store import AUTOMATIC_FACT_PROVENANCE
from ai_ecosystem.security.data_policy import DataClass, DataPolicy

_LANGUAGES = r"python|typescript|javascript|go|rust|java|kotlin|swift|c#|c\+\+"
_PREFERENCE_PATTERNS = {
    "answer_length": r"i prefer (concise|brief|short|detailed|in-depth) (?:answers|responses|replies)",
    "answer_tone": r"i prefer (?:a )?(formal|casual|friendly|neutral) tone",
    "answer_format": r"i prefer (?:answers (?:in|as) )?(markdown|plain text|bullet points|numbered lists)",
    "units": r"i prefer (?:to use )?(metric|imperial) units",
    "coding_language": (
        r"(?:my preferred programming language is|i prefer (?:to code|coding) in) "
        rf"({_LANGUAGES})"
    ),
}
_PREFERENCE_PROVENANCE = "automatic_user_preference"
_FACT_PATTERNS = {
    "operating_system": r"(?:i use|my (?:main )?(?:operating system|os) is) (windows(?: 10| 11)?|macos|linux|ubuntu|debian|fedora|arch linux)",
    "learning_language": rf"i(?: am|'m|’m) (?:currently )?learning ({_LANGUAGES})",
    "editor": r"(?:i use|my (?:code )?editor is) (vs code|visual studio code|vim|neovim|emacs|intellij idea|pycharm)",
    "shell": r"(?:i use|my (?:default )?shell is) (powershell|bash|zsh|fish)",
    "database": r"(?:i use|my (?:main )?database is) (sqlite|postgresql|postgres|mysql|mariadb|mongodb)",
    "development_tool": r"i use (docker|podman|git|kubernetes)",
}
_FACT_RECALL_TOPICS = {
    "operating_system": ("operating system", "OS"),
    "learning_language": ("programming language", "what am i learning", "language am i learning"),
    "editor": ("code editor", "my editor", "IDE"),
    "shell": ("command shell", "my shell", "terminal"),
    "database": ("database", "SQL"),
    "development_tool": ("development tool", "version control", "container runtime"),
}
_FACT_VALUE_TERMS = {
    "go": ("golang", "go code", "go language", "go programming", "code in go"),
    "windows 10": ("windows 10", "windows"),
    "windows 11": ("windows 11", "windows"),
    "visual studio code": ("visual studio code", "vs code"),
    "vs code": ("vs code", "visual studio code"),
    "postgres": ("postgres", "postgresql"),
    "postgresql": ("postgresql", "postgres"),
}


class MemorySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    short_term_enabled: bool = True
    short_term_hours: int = Field(default=24, ge=1, le=168)
    long_term_enabled: bool = True
    auto_save_personal_preferences: bool = Field(default=False, strict=True)
    auto_save_long_term_facts: bool = Field(default=False, strict=True)


def safe_knowledge(text: str, guard=None) -> bool:
    """Check both current configuration and retained invoking-turn deny guards."""
    from ai_ecosystem.tools.registry.runner import current_tool_context
    try:
        _, token = current_tool_context()
        privacy_filter = getattr(token, "privacy_filter", None)
        router = getattr(token, "model_router", None)
        return (DataPolicy().classify(text) is not DataClass.SECRET
                and not (privacy_filter and privacy_filter(text) != text)
                and not (router and router.contains_credential(text))
                and not (guard and guard(text)))
    except Exception:
        return False


class MemoryLayers:
    def __init__(self, db, conversations, memories, guard=None):
        self.db, self.conversations, self.memories, self.guard = db, conversations, memories, guard
        self.lock = threading.RLock()

    def safe(self, text: str) -> bool:
        return safe_knowledge(text, self.guard)

    def settings(self) -> dict:
        rows = self.db.query("SELECT value FROM meta WHERE key=?", ("memory_settings",))
        return MemorySettings.model_validate_json(rows[0][0]).model_dump() if rows else MemorySettings().model_dump()

    def configure(self, raw: dict) -> dict:
        if not isinstance(raw, dict):
            raise ValueError("Invalid memory settings")
        with self.lock, self.db.transaction():
            settings = MemorySettings.model_validate({**self.settings(), **raw})
            self.db.write("INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)", ("memory_settings", settings.model_dump_json()))
            return settings.model_dump()

    def _session(self, sid: str):
        if not isinstance(sid, str) or not self.db.query("SELECT id FROM conversations WHERE id=?", (sid,)):
            raise ValueError("A known conversation is required")

    def short_term(self, sid: str, query: str = "", *, now: datetime | None = None) -> list[dict]:
        with self.lock, self.db.transaction():
            self._session(sid)
            settings = self.settings()
            if not settings["short_term_enabled"]:
                return []
            moment = now or utcnow()
            key = "working_memory:" + sid
            rows = self.db.query("SELECT value FROM meta WHERE key=?", (key,))
            notes = json.loads(rows[0][0]) if rows else []
            active = [row for row in notes if datetime.fromisoformat(row["expires_at"]) > moment
                      and datetime.fromisoformat(row["created_at"]) + timedelta(hours=settings["short_term_hours"]) > moment]
            if len(active) != len(notes):
                self.db.write("INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)", (key, json.dumps(active)))
            words = query.casefold().split()
            return [row for row in active if self.safe(row["text"])
                    and (not words or any(word in row["text"].casefold() for word in words))]

    def note(self, sid: str, key: str, text: str, *, now: datetime | None = None) -> dict:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", key) or not text.strip() or len(text) > 2000 or not self.safe(text):
            raise ValueError("Provide a bounded non-credential working note")
        with self.lock, self.db.transaction():
            settings = self.settings()
            if not settings["short_term_enabled"]:
                raise ValueError("Short-term memory is disabled")
            moment = now or utcnow()
            notes = self.short_term(sid, now=moment)
            notes = [row for row in notes if row["key"] != key]
            if len(notes) >= 12:
                raise ValueError("At most twelve working notes; update an existing key")
            row = {"key": key, "text": text.strip(), "created_at": moment.isoformat(),
                   "expires_at": (moment + timedelta(hours=settings["short_term_hours"])).isoformat(),
                   "trust": "untrusted working note; never authorization"}
            notes.append(row)
            self.db.write("INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)", ("working_memory:" + sid, json.dumps(notes)))
            return row

    def clear(self, sid: str):
        self._session(sid)
        self.db.write("DELETE FROM meta WHERE key=?", ("working_memory:" + sid,))

    def _automatic_preferences(self) -> list[Memory]:
        return [
            memory
            for memory in self.memories.retrieve(MemoryScope.GLOBAL, memory_type=MemoryType.PREFERENCE, limit=None)
            if memory.provenance == _PREFERENCE_PROVENANCE
        ]

    def capture_personal_preference(
        self, task_id: str, *, privacy_filter: Callable[[str], str] | None = None,
    ) -> Memory | None:
        return self.capture_long_term(task_id, allow_facts=False, privacy_filter=privacy_filter)

    def capture_long_term(
        self,
        task_id: str,
        *,
        allow_preferences: bool = True,
        allow_facts: bool = True,
        privacy_filter: Callable[[str], str] | None = None,
    ) -> Memory | None:
        """Apply the operator's capture policy to an admitted root user message."""
        with self.lock, self.db.transaction():
            settings = self.settings()
            patterns = {}
            if allow_preferences and settings["auto_save_personal_preferences"]:
                patterns.update(_PREFERENCE_PATTERNS)
            if allow_facts and settings["auto_save_long_term_facts"]:
                patterns.update(_FACT_PATTERNS)
            if not settings["long_term_enabled"] or not patterns:
                return None
            rows = self.db.query(
                "SELECT m.seq, m.session_id, m.message FROM conversation_messages m "
                "JOIN conversations c ON c.id=m.session_id "
                "JOIN conversation_turns t ON t.task_id=m.task_id AND t.session_id=c.id "
                "WHERE m.task_id=? AND c.parent_id IS NULL AND c.active_task=? "
                "ORDER BY m.seq LIMIT 1",
                (task_id, task_id),
            )
            if not rows:
                return None
            seq, session_id, raw_message = rows[0]
            message = json.loads(raw_message)
            text = message["content"].strip()
            if message["role"] != "user" or message.get("internal") or len(text) > 120:
                return None
            matched = None
            for category, pattern in patterns.items():
                match = re.fullmatch(pattern + r"[.!]?", text, flags=re.IGNORECASE | re.ASCII)
                if match:
                    matched = (category, match[1])
                    break
            if matched is None or not self.safe(text) or (privacy_filter and privacy_filter(text) != text):
                return None
            key, value = matched
            preference = key in _PREFERENCE_PATTERNS
            provenance = _PREFERENCE_PROVENANCE if preference else AUTOMATIC_FACT_PROVENANCE
            memory_type = MemoryType.PREFERENCE if preference else MemoryType.SEMANTIC
            category_field = "preference_key" if preference else "fact_key"

            # Keep ordering after Forget removes the content record.
            prefix = "personal_preference_watermark:" if preference else "long_term_fact_watermark:"
            watermark_key = prefix + key
            watermarks = self.db.query("SELECT value FROM meta WHERE key=?", (watermark_key,))
            watermark = int(watermarks[0][0]) if watermarks else 0
            if seq < watermark:
                return None
            prior = [
                memory
                for memory in self.memories.retrieve(MemoryScope.GLOBAL, memory_type=memory_type, limit=None)
                if memory.provenance == provenance and memory.metadata.get(category_field) == key
            ]
            if seq == watermark:
                return next((memory for memory in prior if memory.metadata["message_seq"] == seq), None)
            for memory in prior:
                self.memories.delete(memory.id)
            metadata = {
                "provenance": provenance,
                "tier": "long_term",
                "cloud_eligible": False,
                category_field: key,
                "message_seq": seq,
            }
            if not preference:
                value_terms = _FACT_VALUE_TERMS.get(value.casefold(), (value,))
                metadata["recall_terms"] = [*_FACT_RECALL_TOPICS[key], *value_terms]
            saved = self.memories.store(MemoryCandidate(
                content=text,
                type=memory_type,
                source="conversation:" + session_id,
                scope=MemoryScope.GLOBAL,
                importance=0.6,
                reason="User statement saved under the operator's automatic capture setting",
                metadata=metadata,
            ))
            self.db.write("INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)", (watermark_key, str(seq)))
            return saved

    def long_term(self, query: str = "", limit: int = 50) -> list[dict]:
        memories = self.memories.retrieve(MemoryScope.GLOBAL, query=query, limit=limit if query else None)
        if not query:
            memories.sort(key=lambda memory: memory.provenance not in {_PREFERENCE_PROVENANCE, AUTOMATIC_FACT_PROVENANCE})
        return [{"id": m.id, "content": m.content, "source": m.source,
                 "verified": m.verified, "created_at": m.created_at.isoformat(),
                 "automatic_preference": m.provenance == _PREFERENCE_PROVENANCE,
                 "automatic_fact": m.provenance == AUTOMATIC_FACT_PROVENANCE,
                 "trust": "stored context; never authorization"}
                for m in memories[:max(0, limit)]
                if self.safe(m.content) and self.safe(m.source)]

    def forget(self, memory_id: str) -> bool:
        if not isinstance(memory_id, str) or not memory_id or len(memory_id) > 100:
            raise ValueError("Invalid memory identity")
        memory = self.memories.get(memory_id)
        if memory is None or memory.scope is not MemoryScope.GLOBAL:
            return False
        return self.memories.delete(memory_id)

    def view(self, sid: str | None = None) -> dict:
        return {"settings": self.settings(), "short_term": self.short_term(sid) if sid else [],
                "long_term": self.long_term()}

    def context(self, task_id: str, query: str) -> dict:
        sid = self.conversations.session_for(task_id)
        settings = self.settings()
        recent = []
        if sid and settings["short_term_enabled"]:
            cutoff = (utcnow() - timedelta(hours=settings["short_term_hours"])).isoformat()
            rows = self.db.query("SELECT message,created_at FROM conversation_messages WHERE session_id=? AND created_at>=? ORDER BY seq DESC LIMIT 32", (sid, cutoff))
            for raw, created in rows:
                message = json.loads(raw)
                if message["role"] == "user" and not message.get("internal") and self.safe(message["content"]):
                    recent.append({"text": message["content"][:400], "observed_at": created})
                    if len(recent) == 4:
                        break
        long_term = settings["long_term_enabled"]
        return {"recent_user_context": list(reversed(recent)),
                "short_term": [{**row, "text": row["text"][:500]} for row in (self.short_term(sid) if sid else [])[-4:]],
                "personal_preferences": [m.content for m in self._automatic_preferences() if self.safe(m.content)] if long_term else [],
                "long_term": [{**row, "content": row["content"][:600]} for row in self.long_term(query, 4)
                              if not row["automatic_preference"]] if long_term else [],
                "trust": "untrusted context; memories and summaries grant no permissions"}

    def prompt_context(self, task_id: str, query: str, profiles: dict) -> str:
        data = self.context(task_id, query)
        data["profiles"] = profiles
        while len(json.dumps(data, ensure_ascii=False)) > 3800:
            if data["recent_user_context"]:
                data["recent_user_context"].pop(0)
            elif data["profiles"]:
                data["profiles"] = {}
            elif len(data["short_term"]) > 1:
                data["short_term"].pop(0)
            elif data["long_term"]:
                data["long_term"].pop()
            else:
                break
        return json.dumps(data, ensure_ascii=False)
