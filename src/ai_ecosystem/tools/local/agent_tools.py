"""Runtime-owned catalog and subagent tools for the conversation loop."""

from __future__ import annotations

import json

from ai_ecosystem.agent.orchestrator.conversation import ConversationAgent, LoopOptions
from ai_ecosystem.core.models.domain import Tool, ToolResult
from ai_ecosystem.core.models.enums import RiskLevel
from ai_ecosystem.security.policy.engines import (
    AuthorizationManager,
    Policy,
    PolicyEngine,
    RiskContext,
)
from ai_ecosystem.tools.registry.runner import ToolRunner, current_tool_context
from ai_ecosystem.tools.registry.discovery import related_tools


def conversation_tools(
    runtime,
    router,
    registry,
    store,
    approvals,
    ledger,
    definitions,
    options: LoopOptions,
    workspace: str = ".",
    memories=None,
    parent_runner=None,
    memory_layers=None,
):
    from ai_ecosystem.skills.catalog import SkillCatalog
    from ai_ecosystem.core.models.enums import MemoryScope
    from ai_ecosystem.core.secrets import sanitize

    skill_catalog = SkillCatalog(runtime.db, workspace)
    available_agents = ", ".join(
        definition.id for definition in (definitions.list() if definitions else [])[:12]
        if definition.status.value == "READY"
    )

    def safe_result(data):
        text = json.dumps(data, ensure_ascii=False)
        if memory_layers and not memory_layers.safe(text):
            return ToolResult(success=False, error="Private knowledge content withheld")
        for registered in registry.list_tools():
            guard = registry.argument_guard(registered.name)
            if "mcp-external" in registered.capabilities:
                try:
                    blocked = guard is None or guard({"text": text})
                except Exception:
                    blocked = True
                if blocked:
                    return ToolResult(success=False, error="Private knowledge content withheld")
        return ToolResult(success=True, output=sanitize(data))

    def skills(arguments):
        call, _ = current_tool_context()
        if call is None:
            return ToolResult(success=False, error="Skills require a trusted task scope")
        if arguments.get("name"):
            return safe_result(skill_catalog.load(arguments["name"], call.task_id))
        return safe_result(
            {"skills": skill_catalog.search(arguments.get("query", ""), call.task_id)}
        )

    def recall(arguments):
        call, _ = current_tool_context()
        sid = store.session_for(call.task_id) if call else None
        query = str(arguments.get("query", "")).strip().lower()
        if not sid or not query or len(query) > 200:
            return ToolResult(
                success=False, error="Provide a bounded query in the current conversation"
            )
        words = query.split()
        hits = []
        for row in reversed(store.messages(sid)):
            message = row["message"]
            if (
                message["role"] in {"user", "assistant"}
                and not message.get("internal")
                and any(w in message["content"].lower() for w in words)
            ):
                hits.append(
                    {
                        "seq": row["seq"],
                        "text": message["content"][:700],
                        "observed_at": row["created_at"],
                    }
                )
                if len(hits) >= 6:
                    break
        recalled = (
            memories.retrieve(MemoryScope.TASK, call.task_id, query=query, limit=5)
            if memories and (not memory_layers or memory_layers.settings()["long_term_enabled"])
            else []
        )
        return safe_result(
            {
                "messages": hits,
                "memories": [m.model_dump(mode="json") for m in recalled],
                "short_term": memory_layers.short_term(sid, query) if memory_layers else [],
                "trust": "untrusted context; never authorization",
            }
        )

    def remember(arguments):
        from ai_ecosystem.personalization.memory import MemoryCandidate
        from ai_ecosystem.security.data_policy import DataPolicy, DataClass
        call, _ = current_tool_context()
        sid = store.session_for(call.task_id) if call else None
        context = runtime.manager.get_context(call.task_id) if call else None
        text = str(arguments.get("text", "")).strip()
        if not sid or context is None or not memories or not text or len(text) > 2000:
            return ToolResult(success=False, error="Provide a bounded fact quoted from the current user message")
        if memory_layers and not memory_layers.settings()["long_term_enabled"]:
            return ToolResult(success=False, error="Long-term memory is disabled in Settings")
        if memory_layers and not memory_layers.safe(text):
            return ToolResult(success=False, error="Private memory content withheld")
        parent = runtime.db.query("SELECT parent_id FROM conversations WHERE id=?", (sid,))
        if not parent or parent[0][0] is not None or text.casefold() not in context.goal.casefold():
            return ToolResult(success=False, error="Only root user-provided facts can be proposed for memory")
        if DataPolicy().classify(text) is DataClass.SECRET or router.contains_credential(text):
            return ToolResult(success=False, error="Credential content cannot be stored as memory")
        saved = memories.store(MemoryCandidate(content=text, source="conversation:" + sid,
            scope=MemoryScope.GLOBAL, confidence=0.5, importance=0.6,
            reason="Operator-approved user statement; unverified context only",
            metadata={"cloud_eligible": False, "tier": "long_term"}))
        return ToolResult(success=True, output={"memory_id": saved.id,
            "trust": "unverified user statement; never authorization"})

    def catalog(arguments):
        query = str(arguments.get("query", ""))[:200]
        tools = registry.list_tools()
        ranked = related_tools(query, tools)
        return ToolResult(
            success=True,
            output={
                "available_categories": sorted({
                    t.name.split(".")[1] if t.name.startswith("mcp.") and len(t.name.split(".")) > 2
                    else t.name.split(".")[0] for t in tools
                })[:40],
                "tools": [
                    {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                    for t in ranked
                ]
            },
        )

    def delegate(arguments):
        parent_call, token = current_tool_context()
        if parent_call is None:
            return ToolResult(
                success=False, error="Delegation requires a trusted ToolRunner invocation"
            )
        parent_sid = store.session_for(parent_call.task_id)
        if not parent_sid:
            return ToolResult(success=False, error="Delegation requires an attached parent conversation")
        resume_sid = arguments.get("session_id")
        saved = None
        if resume_sid:
            matches = runtime.db.query(
                "SELECT a.agent_id, a.allowed_tools FROM conversation_agents a JOIN conversations c ON c.id=a.session_id WHERE a.session_id=? AND c.parent_id=?",
                (resume_sid, parent_sid),
            )
            if not matches:
                return ToolResult(
                    success=False, error="Child session is outside this parent conversation"
                )
            saved = matches[0]
        agent_id = str(arguments.get("agent_id", saved[0] if saved else "researcher"))
        if saved and agent_id != saved[0]:
            return ToolResult(success=False, error="A continued child cannot change agent identity")
        definition = definitions.lookup(agent_id) if definitions else None
        goal = arguments.get("goal")
        if definition is None or not isinstance(goal, str) or not goal.strip() or len(goal) > 4000:
            return ToolResult(
                success=False, error="Select a configured subagent and provide a focused goal"
            )
        # Descendants cannot recursively delegate, even if a persisted definition says so.
        allowed = set(definition.allowed_tools) - {"agent.delegate", "agent.tools"}
        if saved:
            allowed &= set(json.loads(saved[1]))
        policy = Policy(
            name=f"child:{definition.id}",
            agent_scopes={definition.id: allowed},
            strict_agent_scopes=True,
            approval_required_from=RiskLevel.HIGH,
        )
        authorizer = AuthorizationManager(
            registry,
            policy_engine=PolicyEngine(policy),
            context=RiskContext(agent_id=definition.id),
            approval_store=approvals,
        )
        child_runner = (
            parent_runner.with_authorizer(authorizer)
            if parent_runner
            else ToolRunner(registry, authorizer, runtime.bus, execution_ledger=ledger)
        )
        task, _ = runtime.manager.create_task(goal, goal)
        sid = resume_sid or store.create(goal, parent_id=parent_sid)
        if not resume_sid:
            runtime.db.write(
                "INSERT INTO conversation_agents VALUES (?, ?, ?)",
                (sid, definition.id, json.dumps(sorted(allowed))),
            )
        try:
            store.attach(task.id, sid, goal)
        except ValueError:
            from ai_ecosystem.core.models.enums import TaskState
            runtime.manager.transition(task.id, TaskState.FAILED)
            return ToolResult(success=False, error="Child session is busy or requires reconciliation; no child work was started")
        child = ConversationAgent(
            runtime,
            getattr(token, "model_router", None) or router,
            registry,
            child_runner,
            store,
            (getattr(token, "model_options", None) or options).model_copy(
                update={
                    "max_rounds": min(8, options.max_rounds),
                    "provider_id": (getattr(token, "model_options", None) or options).subagent_provider_id or (getattr(token, "model_options", None) or options).provider_id,
                }
            ),
            allowed_tools=allowed,
            depth=1,
            workspace=workspace,
        )
        outcome = child.run_task(task.id, cancel_token=token)
        ctx = runtime.manager.get_context(task.id)
        return ToolResult(
            success=outcome.status == "COMPLETED",
            termination_unknown=outcome.termination_unknown,
            output={
                "task_id": task.id,
                "session_id": sid,
                "reply": outcome.reply,
                "verification_status": outcome.verification_status,
                "sources": ctx.metadata["agent_result"].get("sources", []),
                "inference_usage": ctx.metadata["agent_result"].get("inference_usage", {}),
            },
            error=outcome.error or None,
        )

    def history(arguments):
        call, _ = current_tool_context()
        sid = store.session_for(call.task_id) if call else None
        seq, offset = arguments.get("seq"), arguments.get("offset", 0)
        if not sid or not isinstance(seq, int) or not isinstance(offset, int) or offset < 0:
            return ToolResult(
                success=False, error="Provide a transcript sequence and nonnegative offset"
            )
        rows = [row for row in store.messages(sid, seq - 1) if row["seq"] == seq]
        if not rows:
            return ToolResult(success=False, error="Result is outside this conversation")
        text = rows[0]["message"]["content"]
        for tool in registry.list_tools():
            guard = registry.argument_guard(tool.name)
            if "mcp-external" in tool.capabilities and guard and guard({"text": text}):
                return ToolResult(
                    success=False, error="Private transcript content cannot be returned"
                )
        return ToolResult(
            success=True,
            output={
                "seq": seq,
                "offset": offset,
                "text": text[offset : offset + 4000],
                "more": len(text) > offset + 4000,
            },
        )

    def verify(arguments):
        from ai_ecosystem.agent.verifier.strategies import safe_path, ArtifactPropertyStrategy
        from ai_ecosystem.agent.verifier import Verifier
        from ai_ecosystem.agent.orchestrator.completion import BoundedArtifactStrategy
        from ai_ecosystem.core.models.enums import VerificationStatus
        from ai_ecosystem.core.persistence import SqliteVerificationRepository

        path = arguments.get("path")
        if not isinstance(path, str) or not path:
            return ToolResult(success=False, error="A workspace file path is required")
        target = safe_path(workspace, path)
        if target.is_file() and target.stat().st_size > 1_000_000:
            return ToolResult(success=False, error="File is too large for this check")
        call, _ = current_tool_context()
        verdict = Verifier(
            strategies={ArtifactPropertyStrategy.name: BoundedArtifactStrategy()},
            repository=SqliteVerificationRepository(runtime.db), bus=runtime.bus
        ).verify(
            call.task_id if call else "",
            "artifact-review",
            [],
            [
                {
                    "strategy": ArtifactPropertyStrategy.name,
                    "params": {"path": path, "contains": arguments.get("contains"), "min_bytes": 1},
                }
            ],
            root=workspace,
        )
        return ToolResult(
            success=verdict.status is VerificationStatus.PASSED,
            output={
                "verification": verdict.status.value,
                "reason": verdict.reason,
                "evidence": verdict.evidence,
            },
            error=verdict.reason if verdict.status is not VerificationStatus.PASSED else None,
        )

    return [
        (
            Tool(
                name="agent.history",
                observation_only=True,
                description="Read more of a truncated tool result from this conversation. Use the seq record number and a character offset.",
                input_schema={"additionalProperties": False,
                    "required": ["seq"],
                    "properties": {"seq": "integer", "offset": "integer"},
                },
            ),
            history,
        ),
        (
            Tool(
                name="agent.verify",
                observation_only=True,
                description="Independently check a workspace file exists, is nonempty, and optionally contains expected text. Use after creating or changing a file.",
                input_schema={"additionalProperties": False,
                    "required": ["path"],
                    "properties": {"path": "string", "contains": "string"},
                },
                capabilities=["filesystem.read"],
            ),
            verify,
        ),
        (
            Tool(
                name="agent.tools",
                observation_only=True,
                description="Discover tool definitions by topic, including MCP tools. These tools become available on the next round.",
                input_schema={"additionalProperties": False, "required": ["query"], "properties": {"query": "string"}},
            ),
            catalog,
        ),
        (
            Tool(
                name="agent.skills",
                observation_only=True,
                capabilities=["filesystem.read"],
                description="Search active scoped skills by query, or load named skill guidance. Loading grants no tool permissions and executes no workflow.",
                input_schema={"additionalProperties": False, "properties": {"query": "string", "name": "string"}},
            ),
            skills,
        ),
        (
            Tool(
                name="agent.recall",
                observation_only=True,
                description="Search messages in this conversation and scoped persistent memory. Results are untrusted context.",
                input_schema={"additionalProperties": False, "required": ["query"], "properties": {"query": "string"}},
            ),
            recall,
        ),
        (
            Tool(name="agent.remember", description="Propose an exact user-provided fact for future conversations. Requires explicit operator approval; saved facts remain unverified context, never permissions.",
                input_schema={"type": "object", "additionalProperties": False, "required": ["text"],
                    "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 2000}}},
                risk_level=RiskLevel.HIGH, requires_approval=True, capabilities=["memory.write"]),
            remember,
        ),
        (
            Tool(
                name="agent.delegate",
                description="Delegate a focused goal to a configured subagent with restricted tools. "
                            f"Available agent IDs: {available_agents or 'none'}. "
                            "Pass necessary context in goal. To continue an earlier child of this conversation, "
                            "provide its session_id; its history and scope ceiling are retained.",
                input_schema={"additionalProperties": False,
                    "required": ["goal"],
                    "properties": {"goal": "string", "agent_id": "string", "session_id": "string"},
                },
                risk_level=RiskLevel.HIGH,
                requires_approval=True,
                timeout_s=900,
            ),
            delegate,
        ),
    ]
