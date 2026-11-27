"""Model abstraction and normalized provider contracts."""

from __future__ import annotations

import json
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from typing import Any

from pydantic import BaseModel, Field

from ai_ecosystem.core.errors.exceptions import ModelMalformedError, ModelUnavailableError


class ModelCapabilities(BaseModel):
    max_concurrency: int = Field(default=1, ge=1, le=32)
    tool_calling: bool = False
    structured_output: bool = False
    reasoning: bool = False
    vision: bool = False
    streaming: bool = False
    parallel_tool_calls: bool = False
    context_length: int = 0


class ModelToolDefinition(BaseModel):
    """Provider-neutral function tool definition."""

    name: str
    description: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict)


class ModelToolCall(BaseModel):
    """One normalized native tool call returned by a model."""

    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ModelMessage(BaseModel):
    """Provider-neutral conversation message; tool results retain call identity."""

    role: str
    content: str = ""
    tool_calls: list[ModelToolCall] = Field(default_factory=list)
    tool_call_id: str = ""
    name: str = ""
    internal: bool = False


def chat_messages(request: ModelRequest, *, ollama: bool = False) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    if request.system:
        messages.append({"role": "system", "content": request.system})
    for message in request.messages:
        item: dict[str, Any] = {"role": message.role, "content": message.content}
        if message.tool_calls:
            item["tool_calls"] = [{"id": call.id, "type": "function", "function": {
                "name": call.name, "arguments": call.arguments if ollama else json.dumps(call.arguments),
            }} for call in message.tool_calls]
        if message.role == "tool":
            item["tool_name" if ollama else "tool_call_id"] = message.name if ollama else message.tool_call_id
        messages.append(item)
    if request.prompt:
        messages.append({"role": "user", "content": request.prompt})
    return messages


class ModelRequest(BaseModel):
    on_text: Callable[[str], None] | None = Field(default=None, exclude=True)
    prompt: str = ""
    system: str = ""
    timeout_s: float = 30.0
    max_tokens: int = 1024
    tools: list[ModelToolDefinition] = Field(default_factory=list)
    tool_choice: str | dict[str, Any] = "auto"
    messages: list[ModelMessage] = Field(default_factory=list)
    response_schema: dict[str, Any] | None = None


class ModelResponse(BaseModel):
    text: str = ""
    structured: dict[str, Any] = Field(default_factory=dict)
    tool_calls: list[ModelToolCall] = Field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    latency_s: float = 0.0
    finish_reason: str = ""


class ModelProvider(ABC):
    def __init__(self, provider_id: str, capabilities: ModelCapabilities) -> None:
        self.provider_id = provider_id
        self.capabilities = capabilities

    @property
    def inference_key(self) -> str:
        return self.provider_id

    @property
    def prefers_native_tools(self) -> bool:
        return self.capabilities.tool_calling

    @abstractmethod
    def complete(self, request: ModelRequest) -> ModelResponse:
        raise NotImplementedError

    def stream(self, request: ModelRequest) -> Iterator[str]:
        if not self.capabilities.streaming:
            raise ModelUnavailableError(f"provider {self.provider_id!r} does not support streaming")
        yield self.complete(request).text


class MockModelProvider(ModelProvider):
    """Scriptable provider for deterministic tests and offline development."""

    def __init__(
        self,
        provider_id: str = "mock",
        capabilities: ModelCapabilities | None = None,
        handler: Callable[[ModelRequest], ModelResponse] | None = None,
    ) -> None:
        super().__init__(provider_id, capabilities or ModelCapabilities(structured_output=True))
        self._handler = handler or (lambda req: ModelResponse(text="mock", model=provider_id))
        self.calls: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(request)
        started = time.monotonic()
        response = self._handler(request)
        response.latency_s = time.monotonic() - started
        if not response.model:
            response.model = self.provider_id
        return response

    def stream(self, request: ModelRequest) -> Iterator[str]:
        if not self.capabilities.streaming:
            raise ModelUnavailableError(f"provider {self.provider_id!r} does not support streaming")
        text = self.complete(request).text
        for index in range(0, len(text), 8):
            yield text[index : index + 8]


def extract_json_block(text: str) -> str:
    stripped = text.strip()
    try:
        json.loads(stripped)
        return stripped
    except ValueError:
        pass
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, re.S)
    if fence:
        return fence.group(1)
    start = stripped.find("{")
    if start >= 0:
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(stripped)):
            char = stripped[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
            elif char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return stripped[start : index + 1]
    return stripped


def _task_spec_fallback(request: ModelRequest, model_cls: type[BaseModel]) -> BaseModel | None:
    """Build the minimal safe task spec without hiding provider failures.

    Understanding is metadata, not authorization or execution. If a local
    model answered conversationally instead of emitting the requested JSON,
    the original goal is still the authoritative desired outcome and research
    remains opt-in rather than guessed.
    """
    if model_cls.__name__ != "TaskSpec":
        return None
    marker = "UNDERSTAND:"
    goal = request.prompt.split(marker, 1)[1].strip() if marker in request.prompt else request.prompt.strip()
    if not goal:
        return None
    return model_cls.model_validate(
        {
            "title": goal[:120],
            "constraints": [],
            "desired_outcome": goal,
            "needs_research": False,
        }
    )


def request_structured(
    provider: ModelProvider, request: ModelRequest, model_cls: type[BaseModel]
) -> BaseModel:
    response = provider.complete(request.model_copy(update={"response_schema": model_cls.model_json_schema()}))
    try:
        if response.structured:
            return model_cls.model_validate(response.structured)
        return model_cls.model_validate_json(extract_json_block(response.text))
    except Exception as exc:
        fallback = _task_spec_fallback(request, model_cls)
        if fallback is not None:
            return fallback
        raise ModelMalformedError(
            f"provider {provider.provider_id!r} returned invalid output: {exc}"
        ) from exc
