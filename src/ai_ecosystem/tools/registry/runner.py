"""Policy-checked tool invocation with durable execution identity."""

from __future__ import annotations

import hashlib
import threading
import time
from contextvars import ContextVar
from concurrent.futures import TimeoutError as FuturesTimeoutError
from typing import Any, Protocol

from ai_ecosystem.core.errors.exceptions import (
    AuthorizationDeniedError,
    DomainValidationError,
    ToolError,
    ToolTimeoutError,
)
from ai_ecosystem.core.events.bus import Event, EventBus
from ai_ecosystem.core.models.domain import Permission, Tool, ToolCall, ToolResult
from ai_ecosystem.core.models.enums import EventType, PermissionDecision, ToolCallStatus
from ai_ecosystem.core.secrets import looks_like_secret_value, redact
from ai_ecosystem.security.sandbox import LocalSandboxProvider, SandboxProfile
from ai_ecosystem.tools.registry.execution_ledger import (
    ExecutionLedger,
    ExecutionState,
    action_hash,
)
from ai_ecosystem.tools.registry.registry import ToolRegistry
from ai_ecosystem.tools.registry.validation import check_arguments


def _safe_payload(arguments: dict) -> dict:
    try:
        return redact({str(key): value for key, value in arguments.items()})
    except Exception:
        return {"redacted": True}


def _safe_error(error: str) -> str:
    return "***" if looks_like_secret_value(error) else error


def _safe_output_snippet(output: Any, limit: int = 500) -> str:
    if output is None:
        return ""
    if isinstance(output, dict):
        output = redact(output)
    text = output if isinstance(output, str) else repr(output)
    if looks_like_secret_value(text):
        return "***"
    return text if len(text) <= limit else text[:limit] + f"… [{len(text) - limit} more chars]"


_TOOL_CONTEXT: ContextVar[tuple[Any, Any]] = ContextVar("tool_context", default=(None, None))


def current_tool_context() -> tuple[Any, Any]:
    """Trusted invocation identity and cancellation, never model arguments."""
    return _TOOL_CONTEXT.get()


def _run_with_deadline(handler: Any, arguments: dict, timeout_s: float, cancel_token: Any = None, call: Any = None) -> Any:
    """Deadline for trusted non-sandboxed handlers.

    Untrusted OS/process tools must be sandboxed; a Python thread cannot be
    force-killed safely, so the timeout here is only a deadline for trusted
    handlers and never claims to terminate them.
    """
    box: dict[str, Any] = {}

    def target() -> None:
        context_token = _TOOL_CONTEXT.set((call, cancel_token))
        try:
            box["result"] = handler(arguments)
        except BaseException as exc:
            box["error"] = exc
        finally:
            _TOOL_CONTEXT.reset(context_token)

    thread = threading.Thread(target=target, daemon=True, name="tool-runner")
    thread.start()
    deadline = time.monotonic() + max(float(timeout_s), 0.0)
    while thread.is_alive() and time.monotonic() < deadline:
        thread.join(min(0.1, max(0.0, deadline - time.monotonic())))
        if cancel_token is not None and cancel_token.cancelled:
            raise ToolError("Cancelled or deadline reached while tool was running; external work may still be running")
    if thread.is_alive():
        raise FuturesTimeoutError(f"handler exceeded {timeout_s}s deadline")
    if "error" in box:
        raise box["error"]
    return box.get("result")


class Authorizer(Protocol):
    def authorize(self, task_id: str, tool: Tool, call: ToolCall) -> Permission: ...


class GrantAllAuthorizer:
    def authorize(self, task_id: str, tool: Tool, call: ToolCall) -> Permission:
        return Permission(
            task_id=task_id,
            tool_call_id=call.id,
            decision=PermissionDecision.GRANTED,
            reason="grant-all (tests only)",
            policy="grant-all",
        )


class DenyAllAuthorizer:
    def authorize(self, task_id: str, tool: Tool, call: ToolCall) -> Permission:
        return Permission(
            task_id=task_id,
            tool_call_id=call.id,
            decision=PermissionDecision.DENIED,
            reason="deny-all (tests only)",
            policy="deny-all",
        )


class ToolRunner:
    def input_bytes(self, data: bytes):
        prepare = getattr(self._sandbox, "input_bytes", None)
        if prepare is None:
            raise ValueError("Private input requires the configured container backend")
        return prepare(data)
    """Runs validation -> authorization -> durable identity -> execution."""

    def __init__(
        self,
        registry: ToolRegistry,
        authorizer: Authorizer,
        bus: EventBus | None = None,
        sandbox: Any = None,
        sandbox_profiles: dict[str, Any] | None = None,
        auditor: Any = None,
        execution_ledger: ExecutionLedger | None = None,
    ) -> None:
        self._registry = registry
        self._authorizer = authorizer
        self._bus = bus
        self._sandbox = sandbox if sandbox is not None else LocalSandboxProvider()
        self._sandbox_profiles = dict(sandbox_profiles or {})
        self._auditor = auditor
        self._ledger = execution_ledger
        self._seen_ids: set[str] = set()
        self._seen_lock = threading.Lock()

    def _emit(self, event_type: EventType, task_id: str, payload: dict) -> None:
        if self._bus is not None:
            self._bus.publish(Event(event_type=event_type, task_id=task_id, payload=payload))

    def with_authorizer(self, authorizer: Authorizer) -> ToolRunner:
        return ToolRunner(self._registry, authorizer, self._bus, self._sandbox,
                          self._sandbox_profiles, self._auditor, self._ledger)

    def _fail(
        self,
        call: ToolCall,
        event_type: EventType,
        error: str,
        tool: Tool | None = None,
        permission: Permission | None = None,
        termination_unknown: bool = False,
    ) -> ToolResult:
        safe_error = _safe_error(error)
        call.status = ToolCallStatus.FAILED
        self._emit(
            event_type, call.task_id, {"tool": call.tool, "call_id": call.id, "error": safe_error}
        )
        self._audit(call, tool or call.tool, permission, False, safe_error)
        return ToolResult(
            task_id=call.task_id, tool_call_id=call.id, success=False, error=safe_error,
            termination_unknown=termination_unknown,
        )

    def _validate(self, tool: Tool, call: ToolCall) -> str | None:
        problems = check_arguments(tool, dict(call.arguments))
        return "; ".join(problems) if problems else None

    def _deny(self, call: ToolCall, tool: Tool, reason: str) -> ToolResult:
        safe_reason = _safe_error(reason)
        call.status = ToolCallStatus.DENIED
        self._emit(
            EventType.PERMISSION_DENIED,
            call.task_id,
            {"tool": call.tool, "call_id": call.id, "reason": safe_reason},
        )
        self._audit(call, tool, None, False, safe_reason)
        return ToolResult(
            task_id=call.task_id, tool_call_id=call.id, success=False, error=safe_reason
        )

    def _await_human(
        self, call: ToolCall, tool: Tool, permission: Permission, cancel_token: Any = None
    ) -> Permission:
        approval_id = getattr(permission, "approval_id", "") or ""
        self._emit(
            EventType.APPROVAL_REQUESTED,
            call.task_id,
            {
                "tool": call.tool,
                "call_id": call.id,
                "approval_id": approval_id,
                "reason": permission.reason,
            },
        )
        waiter = getattr(self._authorizer, "await_approval", None)
        if not callable(waiter):
            permission.decision = PermissionDecision.DENIED
            permission.reason += " (authorizer cannot wait for approval)"
        else:
            permission = waiter(permission, cancelled=cancel_token)
        if cancel_token is not None and getattr(cancel_token, "cancelled", False):
            permission.decision = PermissionDecision.DENIED
            permission.reason = "task cancelled while awaiting approval"
        self._emit(
            EventType.APPROVAL_DECIDED,
            call.task_id,
            {
                "tool": call.tool,
                "call_id": call.id,
                "approval_id": approval_id,
                "decision": permission.decision.value,
            },
        )
        if permission.decision is PermissionDecision.GRANTED:
            checker = getattr(self._authorizer, "check_approval", None)
            if not callable(checker) or not checker(permission, tool, call):
                permission.decision = PermissionDecision.DENIED
                permission.reason = "approval does not match this exact action"
        return permission

    def _reserve_action(self, call: ToolCall, tool: Tool) -> tuple[bool, str]:
        """Reserve exact semantic action; model-generated call IDs are not identity."""
        semantic_tool = tool.action_identity or call.tool
        digest = action_hash(call.task_id, semantic_tool, dict(call.arguments))
        with self._seen_lock:
            if call.id in self._seen_ids:
                return False, f"duplicate call id {call.id!r}: already executed"
            if self._ledger is not None:
                if tool.observation_only and "mcp-external" not in tool.capabilities:
                    try:
                        digest = self._ledger.begin_observation(call.task_id, semantic_tool, dict(call.arguments)).action_hash
                    except ValueError as exc:
                        return False, str(exc)
                else:
                    record, claimed = self._ledger.claim_once(call.task_id, semantic_tool, dict(call.arguments))
                    if not claimed:
                        return False, f"action already has durable state {record.state.value}; reconcile before replay"
            self._seen_ids.add(call.id)
        return True, digest

    def run(self, call: ToolCall, cancel_token: Any = None) -> ToolResult:
        if cancel_token is not None and getattr(cancel_token, "cancelled", False):
            call.status = ToolCallStatus.FAILED
            return ToolResult(
                task_id=call.task_id,
                tool_call_id=call.id,
                success=False,
                error="cancelled before execution",
            )
        tool = self._registry.get(call.tool)
        if tool is None:
            call.arguments = {"redacted": True}
            return self._fail(call, EventType.TOOL_FAILED, f"unknown tool {call.tool!r}")
        guard = self._registry.argument_guard(call.tool)
        if "mcp-external" in tool.capabilities and guard is None:
            call.arguments = {"redacted": True}
            return self._fail(call, EventType.TOOL_FAILED, "MCP tool privacy guard is unavailable or revoked", tool)
        if guard is not None:
            context_token = _TOOL_CONTEXT.set((call, cancel_token))
            try:
                blocked = guard(dict(call.arguments))
            except Exception:
                blocked = "tool argument privacy check failed"
            finally:
                _TOOL_CONTEXT.reset(context_token)
            if blocked:
                # Do not persist rejected credentials in request/approval/audit payloads.
                call.arguments = {"redacted": True}
                return self._fail(call, EventType.TOOL_FAILED, blocked, tool)
        self._emit(
            EventType.TOOL_REQUESTED,
            call.task_id,
            {
                "tool": call.tool,
                "call_id": call.id,
                "arguments": _safe_payload(dict(call.arguments)),
            },
        )
        problem = self._validate(tool, call)
        if problem is not None:
            return self._fail(call, EventType.TOOL_FAILED, problem, tool)
        call.status = ToolCallStatus.VALIDATED
        try:
            permission = self._authorizer.authorize(call.task_id, tool, call)
        except (AuthorizationDeniedError, DomainValidationError) as exc:
            return self._deny(call, tool, str(exc))
        except Exception as exc:
            return self._deny(call, tool, f"authorizer error: {exc}")
        if permission.decision is PermissionDecision.PENDING:
            try:
                permission = self._await_human(call, tool, permission, cancel_token)
            except Exception as exc:
                return self._deny(call, tool, f"approval wait failed: {exc}")
        if permission.decision is not PermissionDecision.GRANTED:
            return self._deny(call, tool, f"denied: {permission.reason}")
        if cancel_token is not None and getattr(cancel_token, "cancelled", False):
            call.status = ToolCallStatus.DENIED
            return ToolResult(
                task_id=call.task_id,
                tool_call_id=call.id,
                success=False,
                error="cancelled before execution",
            )
        ok, identity = self._reserve_action(call, tool)
        if not ok:
            return self._deny(call, tool, identity)
        self._emit(
            EventType.PERMISSION_GRANTED,
            call.task_id,
            {
                "tool": call.tool,
                "call_id": call.id,
                "approval_id": getattr(permission, "approval_id", "") or "",
                "action_hash": identity,
            },
        )
        call.status = ToolCallStatus.EXECUTE
        self._emit(
            EventType.TOOL_STARTED,
            call.task_id,
            {"tool": call.tool, "call_id": call.id, "action_hash": identity},
        )
        handler = self._registry.handler(call.tool)
        if handler is None:
            return self._fail(call, EventType.TOOL_FAILED, "tool was revoked before execution", tool, permission)
        if tool.requires_sandbox:
            return self._run_sandboxed(call, tool, handler, permission, cancel_token, identity)
        try:
            result = _run_with_deadline(handler, dict(call.arguments), tool.timeout_s, cancel_token, call)
        except FuturesTimeoutError:
            return self._fail(
                call,
                EventType.TOOL_FAILED,
                str(ToolTimeoutError(call.tool, tool.timeout_s)),
                tool,
                permission,
                termination_unknown=True,
            )
        except (ToolError, DomainValidationError) as exc:
            return self._fail(call, EventType.TOOL_FAILED, str(exc), tool, permission,
                              termination_unknown="may still" in str(exc).lower())
        except Exception as exc:
            return self._fail(
                call, EventType.TOOL_FAILED, f"handler crashed: {exc}", tool, permission
            )
        return self._finish(call, tool, permission, result, identity)

    def _run_sandboxed(
        self,
        call: ToolCall,
        tool: Tool,
        handler: Any,
        permission: Permission,
        cancel_token: Any = None,
        identity: str = "",
    ) -> ToolResult:
        profile = self._sandbox_profiles.get(tool.sandbox_profile)
        if profile is None:
            if tool.sandbox_profile == "terminal":
                profile = SandboxProfile(
                    name="terminal",
                    fs_root="",
                    allow_network=False,
                    timeout_s=tool.timeout_s,
                    max_processes=1,
                )
            else:
                return self._fail(
                    call,
                    EventType.TOOL_FAILED,
                    f"tool {call.tool!r} requires unknown sandbox profile {tool.sandbox_profile!r}",
                    tool,
                    permission,
                )
        try:
            result = self._sandbox.run(
                tool,
                handler,
                dict(call.arguments),
                profile,
                tool.timeout_s,
                cancel_token=cancel_token,
            )
        except (ToolError, DomainValidationError) as exc:
            return self._fail(call, EventType.TOOL_FAILED, str(exc), tool, permission)
        except Exception as exc:
            return self._fail(
                call, EventType.TOOL_FAILED, f"sandbox crashed: {exc}", tool, permission
            )
        return self._finish(call, tool, permission, result, sandboxed=True, identity=identity)

    def _finish(
        self,
        call: ToolCall,
        tool: Tool,
        permission: Permission,
        result: Any,
        identity: str = "",
        sandboxed: bool = False,
    ) -> ToolResult:
        if not isinstance(result, ToolResult):
            return self._fail(
                call,
                EventType.TOOL_FAILED,
                f"handler for {call.tool!r} returned {type(result).__name__}",
                tool,
                permission,
            )
        result.task_id = call.task_id
        result.tool_call_id = call.id
        call.status = ToolCallStatus.COMPLETED if result.success else ToolCallStatus.FAILED
        event = EventType.TOOL_COMPLETED if result.success else EventType.TOOL_FAILED
        self._emit(
            event,
            call.task_id,
            {
                "tool": call.tool,
                "call_id": call.id,
                "action_hash": identity,
                "output_snippet": _safe_output_snippet(result.output),
                "error": _safe_error(result.error or ""),
            },
        )
        if self._ledger is not None and identity:
            digest = hashlib.sha256(repr(result.output).encode("utf-8", "replace")).hexdigest()
            self._ledger.transition(
                identity,
                ExecutionState.UNKNOWN if result.termination_unknown else ExecutionState.COMPLETED if result.success else ExecutionState.FAILED,
                digest,
            )
        self._audit(
            call,
            tool,
            permission,
            result.success,
            result.error or "",
            sandboxed=sandboxed,
            action_hash=identity,
        )
        return result

    def _audit(
        self,
        call: ToolCall,
        tool: Any,
        permission: Any,
        success: bool,
        error: str,
        sandboxed: bool = False,
        action_hash: str = "",
    ) -> None:
        if self._auditor is None:
            return
        try:
            name = tool.name if isinstance(tool, Tool) else str(tool)
            risk = tool.risk_level.value if isinstance(tool, Tool) else "UNKNOWN"
            decision = getattr(permission, "decision", None)
            granted = getattr(decision, "value", None) == "GRANTED"
            self._auditor(
                {
                    "action": "tool.execute",
                    "task_id": call.task_id,
                    "tool": name,
                    "call_id": call.id,
                    "action_hash": action_hash,
                    "decision": "GRANTED" if granted else "DENIED",
                    "risk": risk,
                    "reason": permission.reason if permission is not None else error,
                    "success": success,
                    "error": error,
                    "sandboxed": sandboxed,
                }
            )
        except Exception:
            pass
