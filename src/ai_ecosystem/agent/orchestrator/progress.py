"""Turn-local observations and progress accounting; never an execution authority."""

from __future__ import annotations

import hashlib
import json

from ai_ecosystem.core.models.domain import ToolResult
from ai_ecosystem.intelligence.models.providers import ModelToolCall
from ai_ecosystem.tools.registry.execution_ledger import action_hash
from ai_ecosystem.tools.registry.registry import ToolRegistry

READ_TOOLS = frozenset(
    {
        "web.search",
        "web.fetch",
        "filesystem.read",
        "filesystem.list",
        "filesystem.exists",
        "system.date",
        "agent.history",
        "agent.tools",
        "agent.verify",
        "agent.skills",
        "agent.recall",
    }
)
LOCAL_PREFIXES = ("filesystem.", "terminal.", "git.", "obsidian.")
LOCAL_READS = frozenset({"filesystem.read", "filesystem.list", "filesystem.exists", "filesystem.search", "agent.verify", "git.status", "git.diff", "agent.recall", "obsidian.read", "obsidian.search", "obsidian.status"})


class TurnProgress:
    def __init__(self, task_id: str, registry: ToolRegistry):
        self.task_id, self.registry = task_id, registry
        self.attempts: dict[str, ToolResult] = {}
        self.evidence: set[str] = set()
        self.stalled = 0
        self.local_reads: set[str] = set()
        self.invalidated: set[str] = set()

    def key(self, call: ModelToolCall) -> str:
        tool = self.registry.get(call.name)
        identity = tool.action_identity if tool and tool.action_identity else call.name
        return action_hash(self.task_id, identity, call.arguments)

    def previous(self, call: ModelToolCall) -> ToolResult | None:
        tool = self.registry.get(call.name)
        if (
            self.key(call) in self.invalidated
            and tool
            and tool.observation_only
            and "mcp-external" not in tool.capabilities
        ):
            return None
        return self.attempts.get(self.key(call))

    def is_read(self, call: ModelToolCall) -> bool:
        tool = self.registry.get(call.name)
        return call.name in READ_TOOLS or bool(
            tool and tool.observation_only and "mcp-external" not in tool.capabilities
        )

    def repeated(self, call: ModelToolCall) -> tuple[ToolResult, bool]:
        previous = self.attempts[self.key(call)]
        self.stalled += 1
        if self.key(call) in self.invalidated:
            return ToolResult(
                success=False,
                error="The earlier local observation was invalidated by later work and cannot establish current state. Use an independent artifact check with the expected new property or start a new turn; this exact action is not re-executed automatically.",
            ), False
        if self.is_read(call) and previous.success and not previous.termination_unknown:
            return previous.model_copy(deep=True), True
        return ToolResult(
            success=False,
            termination_unknown=previous.termination_unknown,
            error="This exact action was already attempted and will not be executed again. Inspect its prior observation; change the approach or explain the limitation.",
        ), False

    def record(self, call: ModelToolCall, result: ToolResult) -> None:
        self.invalidated.discard(self.key(call))
        self.attempts[self.key(call)] = result.model_copy(deep=True)
        if call.name in LOCAL_READS:
            self.local_reads.add(self.key(call))
        if not result.success:
            self.stalled += 1
            return
        if not self.is_read(call):
            self.invalidated.update(self.local_reads)
        payload = result.output
        if (
            call.name in {"web.search", "web.fetch"}
            and isinstance(payload, dict)
            and isinstance(payload.get("sources"), list)
        ):
            facts = {
                hashlib.sha256(
                    json.dumps(
                        {
                            "url": s.get("url"),
                            "content": s.get("content"),
                            "type": s.get("evidence_type"),
                        },
                        sort_keys=True,
                        default=str,
                    ).encode()
                ).hexdigest()
                for s in payload["sources"]
                if isinstance(s, dict)
            }
            self.stalled = 0 if facts - self.evidence else self.stalled + 1
            self.evidence.update(facts)
            return
        digest = hashlib.sha256(
            json.dumps(
                {
                    "tool": call.name,
                    "target": self.key(call)
                    if call.name in LOCAL_READS or call.name == "agent.history"
                    else None,
                    "data": payload,
                },
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest()
        if self.is_read(call) and digest in self.evidence:
            self.stalled += 1
        else:
            self.stalled = 0
        self.evidence.add(digest)
