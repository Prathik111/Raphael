"""Bounded model invocation and content-free durable attempt accounting.

This layer proposes no tools and grants no permissions. Parent and child loops
share resource accounting, while each request keeps its own durable lifecycle.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from typing import Any

from pydantic import BaseModel, Field

from ai_ecosystem.agent.executor.cancellation import CancellationToken
from ai_ecosystem.core.errors.exceptions import (
    ModelMalformedError,
    PersistenceError,
    ModelTimeoutError,
)
from ai_ecosystem.core.models.base import utcnow
from ai_ecosystem.core.persistence.sqlite import Database
from ai_ecosystem.intelligence.models.providers import (
    ModelRequest,
    ModelResponse,
    chat_messages,
    extract_json_block,
)
from ai_ecosystem.intelligence.router.router import ModelRouter, RoutingRequirements


class InferenceLimits(BaseModel):
    context_tokens: int = Field(default=8192, ge=256)
    max_requests: int = Field(default=64, ge=1)
    max_total_tokens: int = Field(default=131072, ge=256)
    action_timeout_s: float = Field(default=120, gt=0)
    query_timeout_s: float = Field(default=30, gt=0)
    compaction_timeout_s: float = Field(default=30, gt=0)
    review_timeout_s: float = Field(default=30, gt=0)
    synthesis_timeout_s: float = Field(default=60, gt=0)
    final_reserve_s: float = Field(default=60, ge=0)


def prompt_tokens(request: ModelRequest, multiplier: float = 1.0) -> int:
    """Conservative fallback for the complete envelope, not a vendor tokenizer."""
    envelope = {
        "messages": chat_messages(request),
        "tools": [tool.model_dump() for tool in request.tools],
        "response_schema": request.response_schema,
        "tool_choice": request.tool_choice,
    }
    size = len(json.dumps(envelope, ensure_ascii=False).encode("utf-8"))
    return max(1, int((size / 3 + 32 * (len(request.messages) + 2)) * multiplier))


def fit_request(request: ModelRequest, window: int, multiplier: float = 1.0) -> ModelRequest:
    available = window - prompt_tokens(request, multiplier) - 64
    if available < 64:
        raise ValueError("Assembled request exceeds the model context budget")
    return request.model_copy(update={"max_tokens": min(request.max_tokens, available)})


def _classifiable_schema(schema: Any) -> Any:
    """Separate schema field names from structured examples and default values."""
    if not isinstance(schema, dict):
        return schema
    result = dict(schema)
    for keyword, value in schema.items():
        if keyword in {"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"} and isinstance(value, dict):
            result[keyword] = [[name, _classifiable_schema(child)] for name, child in value.items()]
        elif keyword in {"items", "additionalProperties", "unevaluatedProperties", "unevaluatedItems",
                         "contains", "not", "if", "then", "else", "propertyNames"}:
            result[keyword] = _classifiable_schema(value)
        elif keyword in {"oneOf", "anyOf", "allOf", "prefixItems"} and isinstance(value, list):
            result[keyword] = [_classifiable_schema(child) for child in value]
    return result


class FinishingRequired(RuntimeError):
    pass


class InferenceTimeout(RuntimeError):
    pass


class InferenceBudget:
    def __init__(self, max_requests: int = 64, max_tokens: int = 131072, root_task_id: str = ""):
        self.max_requests, self.max_tokens = max_requests, max_tokens
        self.root_task_id = root_task_id
        self.finish_requested = False
        self.finish_tokens = min(16384, max_tokens // 3)
        self._lock = threading.Lock()
        self.requests = self.input_tokens = self.output_tokens = self.pending_tokens = 0
        self.estimated_tokens = 0
        self._ratios: dict[str, float] = {}

    def reserve(self, tokens: int, *, finishing: bool = False, owner: str = "") -> None:
        with self._lock:
            if not self.root_task_id:
                self.root_task_id = owner
            root_finishing = finishing and owner == self.root_task_id
            # Keep two calls for synthesis/review across the whole agent tree.
            request_limit = self.max_requests if root_finishing else max(1, self.max_requests - 2)
            token_limit = (
                self.max_tokens if root_finishing else self.max_tokens - self.finish_tokens
            )
            if (
                self.requests >= request_limit
                or self.total + self.pending_tokens + tokens > token_limit
            ):
                self.finish_requested = True
                error = RuntimeError if root_finishing else FinishingRequired
                raise error(
                    "Shared inference budget exhausted; root finishing capacity is reserved"
                )
            self.requests += 1
            self.pending_tokens += tokens

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens + self.estimated_tokens

    def settle(
        self,
        reserved: int,
        response: ModelResponse | None,
        estimated_input: int,
        key: str,
        *,
        dispatched: bool = True,
    ) -> None:
        with self._lock:
            self.pending_tokens -= reserved
            if not dispatched:
                return
            if response is not None and (response.input_tokens or response.output_tokens):
                self.input_tokens += max(0, response.input_tokens)
                self.output_tokens += max(0, response.output_tokens)
                if not response.input_tokens:
                    self.estimated_tokens += estimated_input
                if not response.output_tokens and (
                    response.text or response.tool_calls or response.structured
                ):
                    self.estimated_tokens += max(1, reserved - estimated_input)
                if response.input_tokens:
                    self._ratios[key] = max(
                        self._ratios.get(key, 1.0), response.input_tokens / max(1, estimated_input)
                    )
            else:
                self.estimated_tokens += reserved

    def multiplier(self, key: str) -> float:
        with self._lock:
            return self._ratios.get(key, 1.0)

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "requests": self.requests,
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "estimated_tokens": self.estimated_tokens,
                "total_tokens": self.total,
                "pending_tokens": self.pending_tokens,
                "max_requests": self.max_requests,
                "max_total_tokens": self.max_tokens,
                "finish_requested": self.finish_requested,
                "finish_tokens": self.finish_tokens,
            }


class InferenceJournal:
    def __init__(self, db: Database):
        self.db = db

    def begin(self, task_id: str, session_id: str, stage: str, request: ModelRequest) -> str:
        identity = uuid.uuid4().hex
        record = {
            "id": identity,
            "task_id": task_id,
            "session_id": session_id,
            "stage": stage,
            "status": "QUEUED",
            "created_at": utcnow().isoformat(),
            "request_hash": hashlib.sha256(request.model_dump_json().encode()).hexdigest(),
            "estimated_input_tokens": prompt_tokens(request),
            "input_tokens": 0,
            "output_tokens": 0,
            "usage_source": "estimate",
            "queue_s": 0.0,
            "elapsed_s": 0.0,
            "late_completion": False,
        }
        self.db.write(
            "INSERT INTO inference_attempts VALUES (?, ?, ?)",
            (identity, task_id, json.dumps(record)),
        )
        return identity

    def update(self, identity: str, **fields: Any) -> None:
        with self.db.transaction():
            record = json.loads(
                self.db.query("SELECT snapshot FROM inference_attempts WHERE id=?", (identity,))[0][
                    0
                ]
            )
            if record["status"] in {"TIMED_OUT", "CANCELLED"} and fields.get("status") in {
                "COMPLETED",
                "FAILED",
                "MALFORMED",
            }:
                fields.pop("status")
                fields["late_completion"] = True
            record.update(fields)
            self.db.write(
                "UPDATE inference_attempts SET snapshot=? WHERE id=?",
                (json.dumps(record), identity),
            )

    def attempts(self, task_id: str) -> list[dict]:
        return [
            json.loads(row[0])
            for row in self.db.query(
                "SELECT snapshot FROM inference_attempts WHERE task_id=? ORDER BY rowid", (task_id,)
            )
        ]

    def recover_interrupted(self) -> int:
        """Startup only: retained state is uncertainty, never a replay request."""
        changed = 0
        with self.db.transaction():
            for identity, snapshot in self.db.query("SELECT id, snapshot FROM inference_attempts"):
                record = json.loads(snapshot)
                if record["status"] in {"QUEUED", "RUNNING"}:
                    self.update(identity, status="INTERRUPTED_UNKNOWN", usage_source="unknown")
                    changed += 1
        return changed


_SLOTS_LOCK = threading.Lock()
_SLOTS: dict[str, threading.BoundedSemaphore] = {}


class InferenceRuntime:
    def __init__(
        self,
        router: ModelRouter,
        journal: InferenceJournal,
        task_id: str,
        session_id: str,
        token: CancellationToken,
        limits: InferenceLimits,
        budget: InferenceBudget | None = None,
    ):
        self.router, self.journal = router, journal
        self.task_id, self.session_id, self.token, self.limits = task_id, session_id, token, limits
        self.budget = budget or InferenceBudget(
            limits.max_requests, limits.max_total_tokens, task_id
        )
        remaining = max(0.0, (token.deadline or time.monotonic() + 900) - time.monotonic())
        self.finish_reserve_s = min(limits.final_reserve_s, remaining * 0.25)

    @property
    def should_finish(self) -> bool:
        remaining = (self.token.deadline or float("inf")) - time.monotonic()
        snapshot = self.budget.snapshot()
        return (
            remaining <= self.finish_reserve_s
            or snapshot["finish_requested"]
            or snapshot["requests"] >= max(1, snapshot["max_requests"] - 2)
            or snapshot["total_tokens"] + snapshot["pending_tokens"]
            >= snapshot["max_total_tokens"] - snapshot["finish_tokens"]
        )

    def invoke(
        self,
        request: ModelRequest,
        *,
        stage: str = "action",
        provider_id: str | None = None,
        schema: type[BaseModel] | None = None,
    ):
        if schema is not None:
            request = request.model_copy(update={"response_schema": schema.model_json_schema()})
        identity = self.journal.begin(self.task_id, self.session_id, stage, request)
        started = time.monotonic()
        try:
            from ai_ecosystem.security.data_policy import DataPolicy, DataClass
            if self.router.contains_credential(request.model_dump_json()):
                raise ValueError("Configured credential content is withheld from inference")
            classified = request.model_dump(exclude={"tools", "response_schema"})
            classified["tools"] = [
                {**tool.model_dump(), "parameters": _classifiable_schema(tool.parameters)}
                for tool in request.tools
            ]
            classified["response_schema"] = _classifiable_schema(request.response_schema)
            classification = DataPolicy().classify(classified)
            # Unstructured chat, files and recalled context may contain PII that
            # a key-based detector cannot recognize. Remote chat is conservative.
            if classification is not DataClass.SECRET:
                classification = DataClass.PERSONAL
            provider = self.router.select(RoutingRequirements(
                privacy="any", provider_id=provider_id,
                data_classification=classification,
            ))
            key = provider.inference_key
            window = min(
                self.limits.context_tokens,
                provider.capabilities.context_length or self.limits.context_tokens,
            )
            estimate = prompt_tokens(request)
            request = fit_request(request, window, self.budget.multiplier(key))
            remaining = (self.token.deadline or started + 900) - started
            finishing = stage in {"synthesis", "review"}
            if not finishing:
                remaining -= self.finish_reserve_s
            elif stage == "synthesis":
                remaining -= min(self.limits.review_timeout_s, remaining * 0.4)
            if self.token.cancelled:
                raise RuntimeError("Cancelled before inference dispatch")
            if remaining <= 0:
                error = RuntimeError if finishing else FinishingRequired
                raise error("Time is reserved for finishing; no auxiliary work was started")
            timeout = min(
                remaining, getattr(self.limits, stage + "_timeout_s", self.limits.action_timeout_s)
            )
            deadline = started + timeout
            request = request.model_copy(update={"timeout_s": timeout})
            reserved = prompt_tokens(request, self.budget.multiplier(key)) + request.max_tokens
            self.budget.reserve(reserved, finishing=finishing, owner=self.task_id)
        except Exception:
            self.journal.update(identity, status="REJECTED", elapsed_s=time.monotonic() - started)
            raise
        with _SLOTS_LOCK:
            slot = _SLOTS.setdefault(
                key, threading.BoundedSemaphore(provider.capabilities.max_concurrency)
            )
        while not slot.acquire(timeout=0.01):
            if self.token.cancelled or time.monotonic() >= deadline:
                self.budget.settle(reserved, None, 0, key, dispatched=False)
                self.journal.update(
                    identity,
                    status="CANCELLED" if self.token.cancelled else "TIMED_OUT",
                    queue_s=time.monotonic() - started,
                    elapsed_s=time.monotonic() - started,
                )
                raise InferenceTimeout("Model capacity deadline reached before dispatch")
        self.journal.update(identity, status="RUNNING", queue_s=time.monotonic() - started)
        box: dict[str, Any] = {}
        done = threading.Event()
        abandoned = threading.Event()

        def work():
            response = None
            dispatched = False
            status = "FAILED"
            try:
                if self.token.cancelled or time.monotonic() >= deadline:
                    raise RuntimeError("Model deadline reached before dispatch")
                dispatched = True
                response = provider.complete(
                    request.model_copy(
                        update={"timeout_s": max(0.001, deadline - time.monotonic())}
                    )
                )
                box["result"] = response
                if schema:
                    try:
                        box["result"] = (
                            schema.model_validate(response.structured)
                            if response.structured
                            else schema.model_validate_json(extract_json_block(response.text))
                        )
                    except Exception as exc:
                        status = "MALFORMED"
                        raise ModelMalformedError(
                            "Provider returned invalid structured output"
                        ) from exc
                status = "COMPLETED"
            except BaseException as exc:
                box["error"] = exc
                if isinstance(exc, ModelTimeoutError) or time.monotonic() >= deadline:
                    status = "TIMED_OUT"
                elif self.token.cancelled:
                    status = "CANCELLED"
                elif isinstance(exc, ModelMalformedError):
                    status = "MALFORMED"
            finally:
                self.budget.settle(reserved, response, estimate, key, dispatched=dispatched)
                try:
                    self.journal.update(
                        identity,
                        status=status,
                        elapsed_s=time.monotonic() - started,
                        input_tokens=max(0, response.input_tokens) if response else 0,
                        output_tokens=max(0, response.output_tokens) if response else 0,
                        usage_source="provider"
                        if response and response.input_tokens and response.output_tokens
                        else "mixed"
                        if response and (response.input_tokens or response.output_tokens)
                        else "estimate",
                    )
                except (sqlite3.Error, PersistenceError) as exc:
                    # A late abandoned worker may outlive repository shutdown.
                    # Its earlier timeout remains durable; no late tool dispatch exists.
                    if not abandoned.is_set():
                        box["error"] = exc
                finally:
                    slot.release()
                    done.set()

        threading.Thread(target=work, daemon=True, name="model-inference").start()
        while not done.wait(0.01):
            if self.token.cancelled or time.monotonic() >= deadline:
                abandoned.set()
                self.journal.update(
                    identity,
                    status="CANCELLED" if self.token.cancelled else "TIMED_OUT",
                    elapsed_s=time.monotonic() - started,
                )
                raise InferenceTimeout("Model request deadline reached; inference may still be running")
        if "error" in box:
            raise box["error"]
        return box["result"]
