"""Local runtime API: the ONLY desktop-to-runtime boundary (Gate 20).

The UI is a client: it submits goals, reads status/events, and cancels
tasks. It cannot execute tools, mutate the database, decide
permissions, or see credentials -- those stay behind this facade in
the Python runtime. All responses are JSON-serializable dicts.
"""

from __future__ import annotations

from typing import Any
from collections.abc import Callable

from ai_ecosystem.core.errors.exceptions import (
    AiEcosystemError,
    ModelError,
    ModelMalformedError,
    ModelUnavailableError,
    ResourceNotFoundError,
)
from ai_ecosystem.core.events.bus import Event
from ai_ecosystem.core.models.domain import Task
from ai_ecosystem.core.models.enums import TaskState
from ai_ecosystem.core.runtime import state_machine as sm
from ai_ecosystem.core.runtime.task_manager import AgentRuntime

MAX_GOAL_CHARS = 4_000
_MODEL_STATUS_FIELDS = {"settings_persisted", "groq_credential_configured", "startup_error"}


class ApiError(AiEcosystemError):
    """Structured API failure (malformed request, unknown task, ...)."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


class ProviderConnectionError(ApiError):
    """A controlled connection-check failure safe to return to the desktop."""

    def __init__(self, message: str) -> None:
        self.public_message = message
        super().__init__("unavailable", message)


class RuntimeAPI:
    """In-process facade over the agent runtime for UI clients."""

    def __init__(
        self,
        runtime: AgentRuntime,
        dispatch: Callable[[str], None] | None = None,
        awareness: Any | None = None,
        models: Any | None = None,
        skills: Any | None = None,
        event_store: Any | None = None,
        on_cancel: Callable[[str], None] | None = None,
        approvals: Any | None = None,
        model_settings_getter: Callable[[], dict[str, Any]] | None = None,
        model_settings_setter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        model_agent_checker: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        ollama_checker: Callable[[str], dict[str, Any]] | None = None,
        mcp: Any = None,
        subagents: Any = None,
        conversations: Any = None,
        context_guard: Callable[[str], bool] | None = None,
        feedback: Any = None,
        checkpoints: Any = None,
        memory_layers: Any = None,
        obsidian: Any = None,
        chat_permission_error: Callable[[], str] | None = None,
        file_search: Any = None,
    ) -> None:
        self._runtime = runtime
        self._dispatch = dispatch
        self._awareness = awareness
        self._models = models
        self._skills = skills
        self._event_store = event_store
        self._on_cancel = on_cancel
        self._approvals = approvals
        self._model_settings_getter = model_settings_getter
        self._model_settings_setter = model_settings_setter
        self._model_agent_checker = model_agent_checker
        self._ollama_checker = ollama_checker
        self._mcp = mcp
        self._subagents = subagents
        self._conversations = conversations
        self._context_guard = context_guard
        self._feedback = feedback
        self._checkpoints = checkpoints
        self._memory_layers, self._obsidian = memory_layers, obsidian
        self._chat_permission_error = chat_permission_error
        self._file_search = file_search

    def file_search_settings(self, payload: Any = None) -> dict:
        if self._file_search is None:
            raise ApiError("unsupported", "Built-in file search is unavailable")
        try:
            return self._file_search.settings() if payload is None else self._file_search.configure(payload)
        except (ValueError, TypeError, OSError):
            raise ApiError("malformed_request", "Choose existing local folders by their full paths. Whole drives, links and hidden folders are excluded.") from None

    def memory_action(self, action: str, payload: Any = None) -> dict:
        if self._memory_layers is None:
            raise ApiError("unsupported", "Memory controls are unavailable")
        body = payload if isinstance(payload, dict) else {}
        try:
            if action == "list":
                return self._memory_layers.view(body.get("session_id") or None)
            if action == "settings":
                return self._memory_layers.configure(body)
            if action == "clear":
                self._memory_layers.clear(body["session_id"])
                return {"cleared": True}
            if action == "forget":
                return {"forgotten": self._memory_layers.forget(body["memory_id"])}
            raise ValueError("Unknown memory action")
        except (ValueError, TypeError, KeyError):
            raise ApiError("malformed_request", "Invalid memory settings, memory identity or conversation") from None

    def obsidian_settings(self, payload: Any = None) -> dict:
        if self._obsidian is None:
            raise ApiError("unsupported", "Obsidian is unavailable")
        try:
            return self._obsidian.settings() if payload is None else self._obsidian.configure(payload)
        except (ValueError, TypeError, OSError):
            raise ApiError("malformed_request", "Choose an existing local vault folder; access is read-only and credentials are refused") from None

    def mcp_action(self, action: str, payload: Any = None) -> dict:
        """Operator configuration only; there is deliberately no direct tool-call route."""
        from ai_ecosystem.tools.mcp.config import FilesystemFoldersRequiredError

        if self._mcp is None:
            raise ApiError("unsupported", "MCP is not available in this runtime")
        try:
            if action == "list":
                return self._mcp.list()
            if action == "discover":
                return self._mcp.discover()
            if action == "save":
                if not isinstance(payload, dict):
                    raise ValueError("MCP configuration must be an object")
                return self._mcp.save(payload)
            if not isinstance(payload, dict) or not isinstance(payload.get("id"), str):
                raise ValueError("MCP server id is required")
            if action == "enable":
                if payload.get("approved") is not True:
                    raise ApiError("forbidden", "Review and approve the server before enabling it")
                return self._mcp.enable(payload["id"])
            if action == "disable":
                return self._mcp.disable(payload["id"])
            raise ValueError("Unknown MCP action")
        except ApiError:
            raise
        except FilesystemFoldersRequiredError as exc:
            raise ApiError("malformed_request", str(exc)) from None
        except (ValueError, TypeError):
            # Pydantic errors include the original input, which may contain a credential.
            raise ApiError("malformed_request", "Invalid MCP configuration or action. Use a unique id, direct executable or secure URL, and environment variable names only.") from None

    # -- tasks -----------------------------------------------------------

    def create_task(self, goal: Any, session_id: Any = None, success_criteria: Any = None, checkpoint_paths: Any = None) -> dict[str, Any]:
        """Submit a goal; returns the new task's identity and status."""
        if not isinstance(goal, str) or not goal.strip():
            raise ApiError("malformed_request", "goal must be a non-empty string")
        if len(goal) > MAX_GOAL_CHARS:
            raise ApiError("malformed_request", "goal exceeds size limit")
        if self._context_guard is not None and self._context_guard(goal):
            raise ApiError("malformed_request", "Remove credentials from the message before sending it")
        from ai_ecosystem.agent.orchestrator.completion import criteria_data
        import json
        try:
            criteria = criteria_data(success_criteria) if success_criteria is not None else []
        except ValueError:
            raise ApiError("malformed_request", "Invalid bounded artifact completion checks") from None
        if self._context_guard is not None and self._context_guard(json.dumps(criteria)):
            raise ApiError("malformed_request", "Remove credentials from completion checks")
        paths = []
        if checkpoint_paths is not None:
            from ai_ecosystem.agent.orchestrator.checkpoints import WorkspaceCheckpoints
            try:
                paths = WorkspaceCheckpoints.paths(checkpoint_paths)
                if paths and self._checkpoints is None:
                    raise ValueError("Unavailable")
            except (TypeError, ValueError):
                raise ApiError("malformed_request", "Invalid checkpoint file selection") from None
        if self._context_guard is not None and self._context_guard(json.dumps(paths)):
            raise ApiError("malformed_request", "Remove credentials from checkpoint file names")
        if self._conversations is not None and isinstance(session_id, str):
            rows = self._runtime.db.query("SELECT parent_id FROM conversations WHERE id=?", (session_id,))
            if rows and rows[0][0] is not None:
                raise ApiError("malformed_request", "Continue a child through delegation in its parent conversation")
        if self._chat_permission_error is not None and (message := self._chat_permission_error()):
            raise ApiError("forbidden", message)
        task, context = self._runtime.manager.create_task(goal.strip(), goal.strip())
        if criteria:
            context.metadata["success_criteria"] = criteria
            self._runtime.contexts_repo.save(context)
        sid = None
        if self._conversations is not None:
            if session_id is not None and (not isinstance(session_id, str) or not session_id):
                self._runtime.manager.transition(task.id, TaskState.FAILED)
                raise ApiError("malformed_request", "session_id must be a nonempty string")
            sid = session_id or self._conversations.create(goal.strip())
            try:
                self._conversations.attach(task.id, sid, goal.strip())
            except ValueError as exc:
                self._runtime.manager.transition(task.id, TaskState.FAILED)
                raise ApiError("invalid_transition", str(exc)) from None
        if paths:
            try:
                self._checkpoints.capture(task.id, paths)
            except (ValueError, OSError):
                if sid:
                    self._conversations.release(sid, task.id)
                self._runtime.manager.transition(task.id, TaskState.FAILED)
                raise ApiError("malformed_request", "Could not establish a safe checkpoint for the selected files") from None
        if self._dispatch is not None:
            try:
                self._dispatch(task.id)
            except Exception:
                if sid:
                    self._conversations.release(sid, task.id)
                self._runtime.manager.transition(task.id, TaskState.FAILED)
                raise
        view = self._task_view(task)
        if sid:
            view["session_id"] = sid
        return view

    def task_checkpoints(self, task_id: str) -> list:
        self._require(task_id)
        return self._checkpoints.list(task_id) if self._checkpoints else []

    def restore_checkpoint(self, task_id: str, checkpoint_id: str) -> dict:
        self._require(task_id)
        if self._checkpoints is None:
            raise ApiError("unsupported", "Workspace checkpoints are unavailable")
        try:
            return self._checkpoints.restore(task_id, checkpoint_id)
        except (ValueError, OSError):
            raise ApiError("invalid_transition", "Restore unavailable, denied, conflicted or requires reconciliation. Check task events and Docker configuration.") from None

    def list_conversations(self) -> list[dict]:
        return self._conversations.list() if self._conversations else []

    def conversation_messages(self, sid: str) -> list[dict]:
        if not self._conversations:
            raise ApiError("unavailable", "Conversations are unavailable")
        return self._conversations.messages(sid)

    def reconcile_conversation(self, sid: str, confirmed_stopped: bool) -> dict:
        if not self._conversations or confirmed_stopped is not True:
            raise ApiError("malformed_request", "Confirm that you checked unresolved work before continuing")
        rows = self._runtime.db.query("SELECT active_task FROM conversations WHERE id=?", (sid,))
        if not rows or not rows[0][0]:
            raise ApiError("invalid_transition", "No unresolved turn in this conversation")
        task_id = rows[0][0]
        ctx = self._runtime.manager.get_context(task_id)
        if ctx is None or not ctx.metadata.get("agent_result", {}).get("termination_unknown"):
            raise ApiError("invalid_transition", "The current turn is still active")
        from ai_ecosystem.intelligence.models.providers import ModelMessage
        self._conversations.append(sid, task_id, ModelMessage(role="user", internal=True, content="The operator confirmed they inspected unresolved work and it is safe to continue. Future actions still require normal authorization."))
        ctx.metadata["operator_reconciled"] = True
        self._runtime.contexts_repo.save(ctx)
        self._conversations.release(sid, task_id)
        return {"session_id": sid, "reconciled": True}

    def get_task(self, task_id: str) -> dict[str, Any]:
        """One task's identity and status (never fabricated)."""
        return self._task_view(self._require(task_id))

    def list_tasks(self) -> list[dict[str, Any]]:
        """All known tasks, newest last."""
        tasks = sorted(self._runtime.manager._tasks.list(), key=lambda t: t.created_at)
        return [self._task_view(task) for task in tasks]

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        """Cancel a task (safe: a legal state transition, nothing killed)."""
        task = self._require(task_id)
        if self._conversations is not None and self._conversations.session_for(task_id) and task.state not in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
            ctx = self._runtime.manager.get_context(task_id)
            if ctx is None:
                raise ApiError("not_found", "Task context is unavailable")
            ctx.metadata["cancellation_requested"] = True
            self._runtime.contexts_repo.save(ctx)
            if self._on_cancel is not None:
                self._on_cancel(task_id)
            return {**self._task_view(task), "cancellation_requested": True}
        if task.state in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
            raise ApiError("invalid_transition", f"task is already {task.state.value}")
        updated = self._runtime.manager.transition(task.id, TaskState.CANCELLED)
        if self._on_cancel is not None:
            try:
                self._on_cancel(task.id)
            except Exception:  # noqa: BLE001 -- state already terminal; hook is best effort
                pass
        return self._task_view(updated)

    def pause_task(self, task_id: str) -> dict[str, Any]:
        """Pause is not supported by the runtime: explicit, not silent."""
        self._require(task_id)
        raise ApiError("unsupported", "pause/resume is not implemented")

    def resume_task(self, task_id: str) -> dict[str, Any]:
        """Resume is not supported by the runtime: explicit, not silent."""
        self._require(task_id)
        raise ApiError("unsupported", "pause/resume is not implemented")

    def get_task_status(self, task_id: str) -> dict[str, Any]:
        """Current lifecycle state of one task."""
        task = self._require(task_id)
        return {
            "task_id": task.id,
            "state": task.state.value,
            "next": sorted(s.value for s in sm.next_states(task.state)),
        }

    def get_task_events(self, task_id: str, since: int = 0) -> list[dict[str, Any]]:
        """Event Store entries for one task (polling fallback for the UI).

        ``since`` is a cursor: the last sequence the caller has seen
        (0 = nothing seen yet). Sequences are the store's durable
        append numbers, so polling never duplicates or misses entries.
        """
        self._require(task_id)
        return [
            {
                "seq": seq,
                "type": event.event_type.value,
                "task_id": event.task_id,
                "payload": _redacted(event),
                "created_at": event.created_at.isoformat(),
            }
            for seq, event in self._events_for_since(task_id, since)
        ]

    def get_task_result(self, task_id: str) -> dict[str, Any]:
        """The agent's persisted result (summary, steps, verification).

        Raises ApiError("unavailable") while the task is still running:
        the UI polls this after the task reaches a terminal state.
        """
        self._require(task_id)
        ctx = self._runtime.manager.get_context(task_id)
        result = None
        if ctx is not None:
            result = (ctx.metadata or {}).get("agent_result")
        if not isinstance(result, dict):
            raise ApiError("unavailable", "task has no result yet")
        return result

    def get_task_inference(self, task_id: str) -> dict[str, Any]:
        self._require(task_id)
        from ai_ecosystem.agent.orchestrator.inference import InferenceJournal
        return {"task_id": task_id, "attempts": InferenceJournal(self._runtime.db).attempts(task_id)}

    def get_learning_feedback(self) -> dict:
        return self._feedback.status() if self._feedback else {"mode": "DISABLED", "event_count": 0, "proposals": [], "automatic_adoption": False}

    # -- human approvals -------------------------------------------------

    def _approval_view(self, request: Any) -> dict[str, Any]:
        from ai_ecosystem.core.secrets import redact

        try:
            arguments = redact(dict(request.arguments))
        except Exception:  # noqa: BLE001 -- redaction degrades, never fails
            arguments = {"redacted": True}
        return {
            "id": request.id,
            "task_id": request.task_id,
            "tool": request.tool,
            "arguments": arguments,
            "risk": request.risk,
            "reason": request.reason,
            "policy": request.policy,
            "status": request.status.value,
            "created_at": request.created_at.isoformat(),
            "expires_at": (request.expires_at.isoformat() if request.expires_at else None),
        }

    def _approval_store(self) -> Any:
        if self._approvals is None:
            raise ApiError("unavailable", "approvals are not configured")
        return self._approvals

    def list_approvals(self, status: str = "PENDING") -> list[dict[str, Any]]:
        """Approval requests (PENDING by default); empty when unconfigured."""
        if self._approvals is None:
            return []
        if status == "PENDING":
            requests = self._approvals.pending()
        else:
            from ai_ecosystem.core.models.enums import ApprovalStatus

            try:
                wanted = ApprovalStatus(status)
            except ValueError:
                raise ApiError("malformed_request", f"unknown approval status {status!r}") from None
            requests = [r for r in self._approvals.all() if r.status is wanted]
        return [self._approval_view(r) for r in requests]

    def decide_approval(
        self, approval_id: str, approved: bool, decided_by: str = "operator"
    ) -> dict[str, Any]:
        """Approve or deny one PENDING request (human path only)."""
        if not isinstance(approval_id, str) or not approval_id:
            raise ApiError("malformed_request", "approval_id must be a non-empty string")
        store = self._approval_store()
        try:
            decided = store.decide(approval_id, approved, decided_by=decided_by or "operator")
        except Exception as exc:
            raise ApiError("invalid_transition", str(exc)) from exc
        return self._approval_view(decided)

    # -- runtime state ----------------------------------------------------

    def get_agent_status(self) -> dict[str, Any]:
        """Counts by lifecycle state (no internals, no secrets)."""
        counts: dict[str, int] = {}
        for task in self._runtime.manager._tasks.list():
            counts[task.state.value] = counts.get(task.state.value, 0) + 1
        agents = []
        if self._subagents is not None:
            registry = self._subagents
            if not callable(getattr(registry, "list", None)):
                registry = registry._agents  # noqa: SLF001 - legacy manager adapter
            agents = [
                {"id": item.id, "name": item.name, "status": item.status.value}
                for item in registry.list()
            ]
        result: dict[str, Any] = {"tasks": counts}
        if self._subagents is not None:
            result.update({"subagents": agents, "subagent_count": len(agents)})
        if self._conversations is not None:
            children = self._runtime.db.query("SELECT active_task FROM conversations WHERE parent_id IS NOT NULL AND active_task IS NOT NULL")
            result["active_subagents"] = sum(1 for row in children if (child_task := self._runtime.manager.get_task(row[0])) is not None and child_task.state not in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED))
        return result

    def recent_permission_events(self, limit: int = 20) -> list[dict[str, Any]]:
        """Latest permission decisions across tasks (phone approval view)."""
        if self._event_store is None:
            return []
        kinds = {"PermissionGranted", "PermissionDenied"}
        matched = [event for event in self._event_store.list() if event.event_type.value in kinds]
        return [
            {
                "type": event.event_type.value,
                "task_id": event.task_id,
                "payload": _redacted(event),
                "created_at": event.created_at.isoformat(),
            }
            for event in matched[-max(0, limit) :]
        ]

    def get_system_awareness(self) -> dict[str, Any]:
        """Redacted awareness summary (unavailable when not configured)."""
        if self._awareness is None:
            raise ApiError("unavailable", "system awareness not configured")
        snapshot = self._awareness.snapshot()
        return {
            "os": snapshot.operating_system,
            "arch": snapshot.architecture,
            "pressure": snapshot.pressure.value,
            "capabilities": {n: v for n, v in snapshot.capabilities.model_dump().items() if v},
        }

    def get_model_settings(self) -> dict[str, Any]:
        """Return non-secret model settings and startup status for the desktop UI."""
        if self._model_settings_getter is None:
            from ai_ecosystem.intelligence.models.ollama import OllamaSettings

            return OllamaSettings().model_dump()
        return self._model_settings_getter()

    def update_model_settings(self, settings: Any) -> dict[str, Any]:
        """Validate, persist and apply provider settings to the active model router."""
        from ai_ecosystem.intelligence.models.compatible import GroqConfigurationError

        if not isinstance(settings, dict):
            raise ApiError("malformed_request", "model settings must be a JSON object")
        if self._model_settings_setter is None:
            raise ApiError("unsupported", "runtime model settings are not configurable")
        try:
            return self._model_settings_setter({k: v for k, v in settings.items() if k not in _MODEL_STATUS_FIELDS})
        except ApiError:
            raise
        except GroqConfigurationError as exc:
            raise ProviderConnectionError(str(exc)) from None
        except (TypeError, ValueError):
            raise ApiError("malformed_request", "Invalid provider settings; check endpoint, model, credential variable and remote permission. Ollama requires loopback endpoints.") from None

    def discover_models(self, settings: Any) -> dict:
        from ai_ecosystem.intelligence.models.compatible import CompatibleSettings, GroqConfigurationError, discover_models

        try:
            if not isinstance(settings, dict):
                raise ValueError("Settings must be an object")
            if settings.get("provider", "ollama") == "ollama":
                return self.check_ollama(settings.get("endpoint", "http://127.0.0.1:11434"))
            provider_settings = {k: v for k, v in settings.items() if k not in _MODEL_STATUS_FIELDS}
            return discover_models(CompatibleSettings.model_validate(provider_settings))
        except GroqConfigurationError as exc:
            raise ProviderConnectionError(str(exc)) from None
        except ModelError:
            if settings.get("provider") == "groq":
                raise ProviderConnectionError("Could not list Groq models. Check your API key and connection, or enter a model ID manually.") from None
            raise
        except (TypeError, ValueError):
            raise ApiError("malformed_request", "Invalid discovery settings; review endpoint and remote permission") from None

    def check_model_agent(self, settings: Any) -> dict[str, Any]:
        """Run harmless, temporary agent cases against a selected model."""
        if not isinstance(settings, dict):
            raise ApiError("malformed_request", "model settings must be a JSON object")
        if self._model_agent_checker is None:
            raise ApiError("unsupported", "Agent readiness check is unavailable")
        try:
            return self._model_agent_checker({k: v for k, v in settings.items() if k not in _MODEL_STATUS_FIELDS})
        except ApiError:
            raise
        except (TypeError, ValueError):
            raise ApiError("malformed_request", "Invalid model settings for agent readiness check") from None
        except ModelError:
            raise ProviderConnectionError("The model could not complete the agent readiness check.") from None

    def task_draft(self, task_id: str) -> dict:
        self._require(task_id)
        return self._conversations.draft(task_id) if self._conversations else {"text": "", "verified": False}

    def check_ollama(self, endpoint: str = "http://127.0.0.1:11434") -> dict[str, Any]:
        """Probe a local Ollama endpoint and return its installed model tags."""
        checker: Callable[[str], dict[str, Any]]
        if self._ollama_checker is None:
            from ai_ecosystem.intelligence.models.ollama import check_ollama

            def default_checker(value: str) -> dict[str, Any]:
                return check_ollama(value)

            checker = default_checker
        else:
            checker = self._ollama_checker
        try:
            return checker(endpoint)
        except ApiError:
            raise
        except ValueError as exc:
            raise ApiError("malformed_request", str(exc)) from exc
        except ModelUnavailableError:
            raise ProviderConnectionError("Ollama is unreachable. Start Ollama and check its endpoint.") from None
        except ModelMalformedError:
            raise ProviderConnectionError("Ollama returned an invalid model list. Check that the endpoint is an Ollama server.") from None
        except Exception:
            raise ApiError("unavailable", "Ollama connection check failed") from None

    def get_models(self) -> list[dict[str, Any]]:
        """Provider ids + capabilities only (never credentials)."""
        if self._models is None:
            return []
        return [
            {"provider_id": p.provider_id, "capabilities": p.capabilities.model_dump()}
            for p in self._models
        ]

    def get_skills(self) -> list[dict[str, Any]]:
        """Skill names + versions only (templates stay runtime-side)."""
        if self._skills is None:
            return []
        return [
            {"name": s.name, "version": s.version, "status": s.status.value} for s in self._skills
        ]

    # -- internals ----------------------------------------------------------

    def _require(self, task_id: str) -> Task:
        if not isinstance(task_id, str) or not task_id:
            raise ApiError("malformed_request", "task_id must be a non-empty string")
        task = self._runtime.manager._tasks.get(task_id)
        if task is None:
            raise ResourceNotFoundError("Task", task_id)
        return task

    @staticmethod
    def _task_view(task: Task) -> dict[str, Any]:
        return {
            "task_id": task.id,
            "title": task.title,
            "state": task.state.value,
            "created_at": task.created_at.isoformat(),
            "completed": task.state in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED),
        }

    def _events_for(self, task_id: str) -> list[Event]:
        if self._event_store is None:
            return []
        return [e for e in self._event_store.list() if e.task_id == task_id]

    def _events_for_since(self, task_id: str, since: int) -> list[tuple[int, Event]]:
        """(durable sequence, event) for one task newer than ``since``."""
        if self._event_store is None:
            return []
        events_since = getattr(self._event_store, "events_since", None)
        if callable(events_since):
            return [
                (seq, event) for seq, event in events_since(since - 1) if event.task_id == task_id
            ]
        return [
            (seq, event)
            for seq, event in enumerate(self._event_store.list())
            if event.task_id == task_id and seq >= since
        ]


def _redacted(event: Event) -> dict[str, Any]:
    """Event payloads pass through the CENTRAL redactor.

    Review fix 08/25: one redaction service everywhere. secrets.redact
    masks secret-smelling keys AND known credential formats at any
    depth -- strictly stronger than the old substring list, and the
    same function the runner, logs, and audit path use.
    """
    from ai_ecosystem.core.secrets import redact

    try:
        return redact(dict(event.payload))
    except Exception:  # noqa: BLE001 -- redaction degrades, never fails
        return {"redacted": True}
