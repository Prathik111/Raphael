"""Bundled stdio terminal MCP; exact signed approvals and Docker-only execution."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import math
import os
import secrets
import sys
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from ai_ecosystem.core.models.domain import Permission, ToolCall, ToolResult
from ai_ecosystem.core.models.enums import PermissionDecision
from ai_ecosystem.agent.executor.cancellation import CancellationToken
from ai_ecosystem.security.container_sandbox import DockerSandboxProvider
from ai_ecosystem.security.sandbox import SandboxProfile
from ai_ecosystem.tools.local.terminal import terminal_tools
from ai_ecosystem.tools.registry.registry import ToolRegistry
from ai_ecosystem.tools.registry.runner import ToolRunner, current_tool_context
from .client import MCPConnection
from .config import ServerConfig

AUTH_ENV = "RAPHAEL_TERMINAL_SESSION_AUTH"
ENVELOPE = "__raphael_approval"


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def terminal_contract():
    tool, _ = terminal_tools()[0]
    tool.input_schema = {
        "type": "object", "additionalProperties": False, "required": ["command"],
        "properties": {
            "command": {"type": "array", "minItems": 1, "maxItems": 128,
                        "items": {"type": "string", "minLength": 1, "maxLength": 16000}},
            "cwd": {"type": "string", "maxLength": 1000},
            "timeout_s": {"type": "number", "minimum": 1, "maximum": 90},
        },
    }
    tool.description = "Run a Linux argv command in the selected workspace inside Docker. Human approval is required for every command. No network or host terminal access. cwd is workspace-relative. Shell syntax requires explicit ['sh', '-c', '...'] and approval."
    return tool


def sign_receipt(key: str, call: ToolCall, *, expires: float) -> dict:
    body = {"task_id": call.task_id, "call_id": call.id, "expires": expires,
            "nonce": secrets.token_hex(24), "arguments_sha256": hashlib.sha256(canonical(dict(call.arguments))).hexdigest()}
    return {**body, "signature": hmac.new(key.encode(), canonical(body), hashlib.sha256).hexdigest()}


class ReceiptAuthorizer:
    """A server may execute only the precise action approved by its owning runtime."""
    def __init__(self, key: str):
        if not key:
            raise ValueError("A runtime-owned approval channel is required")
        self.key = key
        self._receipt: ContextVar[dict | None] = ContextVar("terminal_receipt", default=None)
        self._used: set[str] = set()
        self._lock = threading.Lock()

    @contextmanager
    def receipt(self, value: dict):
        token = self._receipt.set(value)
        try:
            yield
        finally:
            self._receipt.reset(token)

    def authorize(self, task_id, tool, call):
        allowed = False
        try:
            value = dict(self._receipt.get() or {})
            signature = value.pop("signature")
            expected = hmac.new(self.key.encode(), canonical(value), hashlib.sha256).hexdigest()
            now = time.time()
            valid = (isinstance(signature, str) and hmac.compare_digest(signature, expected)
                and tool.name == call.tool == "terminal.execute" and task_id == call.task_id == value["task_id"]
                and call.id == value["call_id"] and isinstance(value["nonce"], str)
                and math.isfinite(value["expires"]) and now < value["expires"] <= now + 180
                and hashlib.sha256(canonical(dict(call.arguments))).hexdigest() == value["arguments_sha256"])
            with self._lock:
                if valid and value["nonce"] not in self._used and len(self._used) < 10000:
                    self._used.add(value["nonce"])
                    allowed = True
        except (ValueError, TypeError, KeyError):
            pass
        return Permission(task_id=task_id, tool_call_id=call.id,
            decision=PermissionDecision.GRANTED if allowed else PermissionDecision.DENIED,
            reason="Exact runtime approval verified" if allowed else "Missing, invalid, expired or reused runtime approval",
            policy="signed-terminal-action")


class TerminalMCPConnection(MCPConnection):
    def __init__(self, config: ServerConfig, workspace: Path, backend: DockerSandboxProvider):
        self._key = secrets.token_hex(32)
        launch = ServerConfig(id=config.id, command=sys.executable, timeout_s=config.timeout_s,
            args=["-I", "-m", "ai_ecosystem.tools.mcp.terminal", "--workspace", str(workspace.resolve()),
                  "--image", backend.image, "--endpoint", backend.endpoint,
                  "--access", config.terminal_access])
        super().__init__(launch, workspace, launch_env={AUTH_ENV: self._key})

    def request(self, method: str, arguments: dict):
        call, token = current_tool_context()
        if method != "execute" or call is None or dict(call.arguments) != arguments or (token and token.cancelled):
            raise PermissionError("Terminal MCP requires an approved ToolRunner invocation")
        receipt = sign_receipt(self._key, call, expires=time.time() + self.config.timeout_s + 10)
        return super().request(method, {**arguments, ENVELOPE: receipt})


def terminal_result(response: dict) -> ToolResult:
    """Only the owned bundled server may supply trusted cleanup uncertainty."""
    try:
        return ToolResult.model_validate_json(response["content"][0]["text"])
    except (ValueError, KeyError, IndexError, TypeError):
        return ToolResult(success=False, error="Terminal MCP response was invalid; reconcile external work", termination_unknown=True)


def build_server(workspace: str, image: str, endpoint: str, access: str, key: str):
    from mcp.server import Server
    from mcp.types import Tool as MCPTool, TextContent, CallToolResult
    if access not in {"read-only", "workspace-write"}:
        raise ValueError("Invalid terminal workspace permission")
    authorizer = ReceiptAuthorizer(key)
    tool = terminal_contract()
    tool.description += f" Workspace permission: {access}."
    registry = ToolRegistry()
    _, handler = terminal_tools(workspace)[0]
    registry.register(tool, handler)
    sandbox = DockerSandboxProvider(workspace, image, endpoint, readonly_workspace=access == "read-only")
    runner = ToolRunner(registry, authorizer, sandbox=sandbox,
        sandbox_profiles={"terminal": SandboxProfile(fs_root=workspace, max_processes=64, timeout_s=90)})
    server = Server("Raphael approved terminal")

    @server.list_tools()
    async def list_tools():
        return [MCPTool(name="execute", description=tool.description, inputSchema=tool.input_schema)]

    @server.call_tool(validate_input=False)
    async def execute(name: str, arguments: dict):
        receipt = arguments.get(ENVELOPE)
        if name != "execute" or not isinstance(receipt, dict):
            result = ToolResult(success=False, error="An exact runtime approval is required")
        else:
            clean = {k: v for k, v in arguments.items() if k != ENVELOPE}
            try:
                call = ToolCall(id=receipt.get("call_id", ""), task_id=receipt.get("task_id", ""),
                                tool=tool.name, arguments=clean)
                with authorizer.receipt(receipt):
                    # asyncio.to_thread preserves the approval context. The event loop
                    # remains available for protocol cancellation and shutdown.
                    token = CancellationToken().child(90)
                    pending = asyncio.create_task(asyncio.to_thread(runner.run, call, cancel_token=token))
                    try:
                        result = await asyncio.shield(pending)
                    except asyncio.CancelledError:
                        token.cancel()
                        await asyncio.shield(pending)
                        raise
            except (ValueError, TypeError):
                result = ToolResult(success=False, error="Invalid terminal action envelope")
        return CallToolResult(isError=not result.success,
            content=[TextContent(type="text", text=result.model_dump_json())])
    return server


def main():
    parser = argparse.ArgumentParser(description="Runtime-owned approved terminal MCP (stdio only)")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--access", choices=["read-only", "workspace-write"], default="read-only")
    args = parser.parse_args()
    key = os.environ.pop(AUTH_ENV, "")
    server = build_server(args.workspace, args.image, args.endpoint, args.access, key)

    async def run():
        from mcp.server.stdio import stdio_server
        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())
    asyncio.run(run())


if __name__ == "__main__":
    main()
