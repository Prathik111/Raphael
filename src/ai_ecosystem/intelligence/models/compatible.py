"""Configured OpenAI-compatible chat and discovery; credentials stay backend-only."""
from __future__ import annotations

import asyncio
from copy import copy
import hashlib
import ipaddress
import json
import math
import os
import re
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit

import httpx
import httpcore
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ai_ecosystem.core.errors.exceptions import (
    ModelMalformedError, ModelOutputRejectedError, ModelTimeoutError, ModelUnavailableError,
)
from ai_ecosystem.core.secrets import CredentialError, looks_like_secret_value, read_groq_credential
from ai_ecosystem.intelligence.models.http import _parse_response
from ai_ecosystem.intelligence.models.providers import ModelCapabilities, ModelProvider, ModelRequest, chat_messages
from ai_ecosystem.tools.mcp.http_transport import MCPHTTPTransport

GROQ_ENDPOINT = "https://api.groq.com/openai/v1"
GROQ_KEY_ENV = "GROQ_API_KEY"
GROQ_GPT_OSS = frozenset({"openai/gpt-oss-20b", "openai/gpt-oss-120b"})


class GroqConfigurationError(ModelUnavailableError):
    """An actionable Groq setup error with a fixed public message."""


def local_endpoint(endpoint: str) -> bool:
    host = urlsplit(endpoint).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def normalize_base(value: str) -> str:
    parsed = urlsplit(value.strip().rstrip("/"))
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("Use an absolute API base URL without credentials, query or fragment")
    _ = parsed.port
    if parsed.scheme == "http" and not local_endpoint(value):
        raise ValueError("Remote model endpoints require HTTPS; HTTP is loopback-only")
    if parsed.hostname.lower().endswith((".local", ".internal")):
        raise ValueError("Private remote model endpoints are not supported")
    path = parsed.path.rstrip("/")
    for suffix in ("/chat/completions", "/models"):
        if path.endswith(suffix):
            path = path[:-len(suffix)]
    if any(part in {".", ".."} for part in path.split("/")):
        raise ValueError("Invalid model API base path")
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


class CompatibleSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["openai-compatible", "groq"] = "openai-compatible"
    endpoint: str = "https://api.openai.com/v1"
    model: str = ""
    subagent_model: str = ""
    review_model: str = ""
    fallback_model: str = ""
    api_key_env: str = "OPENAI_API_KEY"
    allow_remote: bool = False
    allow_personal: bool = False
    auto_discover: bool = True
    schema_mode: Literal["json_object", "json_schema", "none"] = "json_object"
    tool_mode: Literal["auto", "native", "json"] = "auto"
    temperature: float = Field(default=0.7, ge=0, le=2)
    top_p: float = Field(default=0.9, gt=0, le=1)
    top_k: int = Field(default=40, ge=0, le=1000)
    repeat_penalty: float = Field(default=1.1, ge=0.1, le=3)
    num_ctx: int = Field(default=8192, ge=256, le=262144)
    num_predict: int = Field(default=1024, ge=1, le=32768)
    timeout_s: float = Field(default=180, ge=1, le=600)
    think: bool = False
    stream_output: bool = True

    @model_validator(mode="before")
    @classmethod
    def groq_defaults(cls, value: Any) -> Any:
        if isinstance(value, dict) and value.get("provider") == "groq":
            return {"endpoint": GROQ_ENDPOINT, "api_key_env": GROQ_KEY_ENV, **value}
        return value

    @model_validator(mode="after")
    def validate_groq_destination(self):
        if self.provider == "groq" and (self.endpoint != GROQ_ENDPOINT or self.api_key_env != GROQ_KEY_ENV):
            raise ValueError("Groq requires its official API endpoint and GROQ_API_KEY")
        return self

    @field_validator("endpoint")
    @classmethod
    def endpoint_url(cls, value):
        return normalize_base(value)

    @field_validator("api_key_env")
    @classmethod
    def credential_reference(cls, value):
        if value and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,100}", value):
            raise ValueError("Enter the backend environment variable name, never the credential value")
        return value

    @field_validator("model", "subagent_model", "review_model", "fallback_model")
    @classmethod
    def model_id(cls, value):
        value = value.strip()
        if len(value) > 200 or any(ord(c) < 32 for c in value) or looks_like_secret_value(value):
            raise ValueError("Invalid model ID")
        return value


async def _check_status(response: httpx.Response) -> None:
    status = response.status_code
    if status < 300:
        return
    if status == 400:
        body = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=8192):
            if len(body) + len(chunk) > 65_536:
                break
            body.extend(chunk)
        else:
            try:
                code = json.loads(body).get("error", {}).get("code")
            except (ValueError, AttributeError):
                code = None
            if code == "tool_use_failed":
                raise ModelOutputRejectedError("The model provider rejected a generated tool call (HTTP 400). Raphael did not run that call.")
            if code == "json_validate_failed":
                raise ModelOutputRejectedError("The model provider could not generate valid JSON (HTTP 400).")
        raise ModelUnavailableError("The model API rejected the request format (HTTP 400). Check the model and its compatibility settings.")
    if status == 401:
        raise ModelUnavailableError("The model API rejected the credential (HTTP 401). Check the API key.")
    if status == 403:
        raise ModelUnavailableError("The model API denied access (HTTP 403). Check the credential's model permissions.")
    if status == 404:
        raise ModelUnavailableError("The model API could not find the endpoint or model (HTTP 404).")
    raise ModelUnavailableError(f"The model API refused the request (HTTP {status}).")


def request_json(url: str, payload: dict | None, headers: dict, timeout: float) -> dict:
    """Pinned destination, verified TLS, no proxy/redirect inheritance, bounded body."""
    async def run():
        async with httpx.AsyncClient(transport=MCPHTTPTransport(url), trust_env=False,  # noqa: SIM117
                                     follow_redirects=False, timeout=timeout) as client:
            async with client.stream("GET" if payload is None else "POST", url,
                                     headers=headers, json=payload) as response:
                await _check_status(response)
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > 4_000_000:
                        raise ModelMalformedError("Model API response exceeds size limit")
                try:
                    decoded = json.loads(body)
                except (ValueError, UnicodeDecodeError):
                    raise ModelMalformedError("Model API returned invalid JSON") from None
                if not isinstance(decoded, dict):
                    raise ModelMalformedError("Model API response must be an object")
                return decoded
    try:
        return asyncio.run(asyncio.wait_for(run(), timeout))
    except (httpx.TimeoutException, httpcore.TimeoutException, TimeoutError):
        raise ModelTimeoutError("Model API request timed out") from None
    except (httpx.HTTPError, httpcore.NetworkError, httpcore.ProtocolError, OSError):
        raise ModelUnavailableError("Model API is unreachable; check the endpoint and TLS configuration") from None


def collect_stream(events, on_text) -> dict:
    content: list[str] = []
    calls: dict[int, Any] = {}
    usage: dict = {}
    completed = False
    total = 0
    finish_reason = ""
    for line in events:
        total += len(line)
        if total > 4_000_000:
            raise ModelMalformedError("Model stream exceeds size limit")
        if not line.startswith("data:"):
            continue
        value = line[5:].strip()
        if value == "[DONE]":
            completed = True
            break
        try:
            chunk = json.loads(value)
            usage = chunk.get("usage") or usage
            for choice in chunk.get("choices", []):
                if choice.get("index", 0) != 0:
                    continue
                delta = choice.get("delta", {})
                finish_reason = choice.get("finish_reason") or finish_reason
                text = delta.get("content") or ""
                if not isinstance(text, str):
                    raise ValueError("Invalid text")
                content.append(text)
                if text:
                    on_text(text)
                for call in delta.get("tool_calls") or []:
                    index = call.get("index", 0)
                    if not isinstance(index, int) or index < 0 or index > 128:
                        raise ValueError("Invalid tool index")
                    target = calls.setdefault(index, {"id": "", "function": {"name": "", "arguments": ""}})
                    if call.get("id"):
                        target["id"] = call["id"]
                    for field in ("name", "arguments"):
                        target["function"][field] += call.get("function", {}).get(field, "")
        except (ValueError, TypeError, AttributeError):
            raise ModelMalformedError("Model API returned malformed stream data") from None
    if not completed:
        raise ModelMalformedError("Model stream ended before completion")
    return {"choices": [{"message": {"content": "".join(content),
        "tool_calls": [calls[k] for k in sorted(calls)]}, "finish_reason": finish_reason or "stop"}], "usage": usage}


def request_stream(url, payload, headers, timeout, on_text):
    async def run():
        async with httpx.AsyncClient(transport=MCPHTTPTransport(url), trust_env=False, follow_redirects=False, timeout=timeout) as client:  # noqa: SIM117
            async with client.stream("POST", url, headers=headers, json={**payload, "stream": True, "stream_options": {"include_usage": True}}) as response:
                await _check_status(response)
                # Only text is forwarded live; tool fragments stay buffered until
                # completion and ordinary proposal validation.
                lines = []
                total = 0
                async for line in response.aiter_lines():
                    total += len(line)
                    if total > 4_000_000:
                        raise ModelMalformedError("Model stream exceeds size limit")
                    lines.append(line)
                    if line.startswith("data:") and line[5:].strip() == "[DONE]":
                        break
                    if line.startswith("data:") and line[5:].strip() != "[DONE]":
                        try:
                            chunk = json.loads(line[5:].strip())
                            for choice in chunk.get("choices", []):
                                if choice.get("index", 0) == 0 and isinstance(choice.get("delta", {}).get("content"), str):
                                    on_text(choice["delta"]["content"])
                        except (ValueError, TypeError, AttributeError):
                            raise ModelMalformedError("Malformed model stream") from None
                return collect_stream(lines, lambda _: None)
    try:
        return asyncio.run(asyncio.wait_for(run(), timeout))
    except (httpx.TimeoutException, httpcore.TimeoutException, TimeoutError):
        raise ModelTimeoutError("Model stream timed out") from None
    except (httpx.HTTPError, httpcore.NetworkError, httpcore.ProtocolError, OSError):
        raise ModelUnavailableError("Model streaming endpoint is unreachable") from None


def _groq_credential() -> str:
    try:
        saved = read_groq_credential()
    except CredentialError as exc:
        raise GroqConfigurationError(str(exc)) from None
    key = os.environ.get(GROQ_KEY_ENV, "") if saved is None else saved
    if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise GroqConfigurationError("Enter your Groq API key in Model Settings, or set GROQ_API_KEY in the backend environment.")
    return key


def _wire_tool_name(name: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) and not name.startswith("raphael_"):
        return name
    slug = re.sub(r"[^A-Za-z0-9_-]", "_", name)[-32:].strip("_") or "tool"
    digest = hashlib.sha256(name.encode()).hexdigest()[:16]
    return f"raphael_{slug}_{digest}"


def groq_credential_configured() -> bool:
    """Report credential availability without exposing its value."""
    try:
        _groq_credential()
    except GroqConfigurationError:
        return False
    return True


class CompatibleModelProvider(ModelProvider):
    def __init__(self, settings: CompatibleSettings):
        settings = CompatibleSettings.model_validate(settings.model_dump())
        self.settings = settings
        if not local_endpoint(settings.endpoint) and not settings.allow_remote:
            if settings.provider == "groq":
                raise GroqConfigurationError("Allow connections to Groq in Model Settings first.")
            raise ValueError("Explicitly allow remote model requests to this endpoint first")
        super().__init__(settings.provider, ModelCapabilities(tool_calling=True,
            structured_output=True, context_length=settings.num_ctx))
        if settings.provider == "groq":
            self._credential = _groq_credential()
        else:
            self._credential = os.environ.get(settings.api_key_env, "") if settings.api_key_env else ""

    @property
    def inference_key(self):
        return "compatible:" + self.settings.endpoint

    def for_model(self, model: str) -> CompatibleModelProvider:
        """Create another role with the credential snapshot of this provider."""
        provider = copy(self)
        provider.settings = self.settings.model_copy(update={"model": model})
        return provider

    @property
    def prefers_native_tools(self) -> bool:
        return (
            self.settings.provider != "groq" or self.settings.model in GROQ_GPT_OSS
        ) and super().prefers_native_tools

    def contains_credential(self, text: str) -> bool:
        return bool(self._credential and any(value in text for value in (
            self._credential, json.dumps(self._credential)[1:-1],
            json.dumps(self._credential, ensure_ascii=False)[1:-1],
        )))

    def headers(self):
        headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "Raphael/0.1"}
        if self._credential:
            headers["Authorization"] = "Bearer " + self._credential
        return headers

    def complete(self, request: ModelRequest):
        if self.contains_credential(request.model_dump_json()):
            raise ModelUnavailableError("Credential content cannot enter model prompts")
        if not local_endpoint(self.settings.endpoint) and not self.settings.allow_personal:
            raise ModelUnavailableError("Conversation context is treated as PERSONAL; explicitly allow personal data for this remote endpoint")
        if not math.isfinite(request.timeout_s) or request.timeout_s <= 0:
            raise ModelTimeoutError("Model timeout must be positive and finite")
        token_limit = "max_completion_tokens" if self.settings.provider == "groq" else "max_tokens"
        messages = chat_messages(request)
        for message in messages:
            for call in message.get("tool_calls", []):
                function = call["function"]
                function["name"] = _wire_tool_name(function["name"])
        payload = {"model": self.settings.model, "messages": messages,
                   token_limit: request.max_tokens, "temperature": self.settings.temperature,
                   "top_p": self.settings.top_p, "stream": False}
        names = {}
        if request.tools:
            names = {_wire_tool_name(tool.name): tool.name for tool in request.tools}
            if len(names) != len(request.tools):
                raise ModelMalformedError("Native tool names are ambiguous")
            payload["tools"] = [{"type": "function", "function": {"name": _wire_tool_name(tool.name),
                "description": tool.description, "parameters": tool.parameters}} for tool in request.tools]
            choice = request.tool_choice
            if isinstance(choice, dict) and isinstance(choice.get("function"), dict):
                function = choice["function"]
                selected = function.get("name")
                if not isinstance(selected, str) or _wire_tool_name(selected) not in names:
                    raise ModelMalformedError("Native tool choice is not exposed")
                choice = {**choice, "function": {**function, "name": _wire_tool_name(selected)}}
            payload["tool_choice"] = choice
            if self.settings.provider == "groq" and self.settings.model in GROQ_GPT_OSS:
                payload["parallel_tool_calls"] = False
        if request.response_schema and self.settings.schema_mode != "none":
            payload["response_format"] = ({"type": "json_schema", "json_schema": {
                "name": "agent_action", "schema": request.response_schema, "strict": True}}
                if self.settings.schema_mode == "json_schema" else {"type": "json_object"})
        timeout = min(self.settings.timeout_s, request.timeout_s)
        if request.on_text and not request.response_schema and self.settings.stream_output:
            decoded = request_stream(self.settings.endpoint + "/chat/completions", payload, self.headers(), timeout, request.on_text)
        else:
            decoded = request_json(self.settings.endpoint + "/chat/completions", payload, self.headers(), timeout)
        try:
            result = _parse_response(decoded, self.provider_id, self.settings.model)
        except (TypeError, ValueError):
            raise ModelMalformedError("Model API returned malformed response fields") from None
        if self.contains_credential(result.model_dump_json()):
            raise ModelMalformedError("Credential content was withheld from model output")
        for call in result.tool_calls:
            if call.name not in names:
                raise ModelOutputRejectedError("The model returned a native tool that was not exposed. Raphael did not run that call.")
            call.name = names[call.name]
        return result


def discover_models(settings: CompatibleSettings) -> dict:
    provider = CompatibleModelProvider(settings)
    decoded = request_json(settings.endpoint + "/models", None, provider.headers(), min(10, settings.timeout_s))
    if not isinstance(decoded.get("data"), list):
        raise ModelMalformedError("Model discovery expects a data array; enter a model ID manually if listing is unsupported")
    names = []
    for item in decoded["data"][:10000]:
        name = item.get("id") if isinstance(item, dict) else None
        if isinstance(name, str) and name and not provider.contains_credential(name):
            names.append(CompatibleSettings.model_id(name))
    return {"provider": settings.provider, "endpoint": settings.endpoint, "connected": True,
            "models": sorted(set(names), key=str.casefold)}
