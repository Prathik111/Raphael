"""Terminal MCP requires exact runtime approval and container permissions."""
import time

import pytest

from ai_ecosystem.core.models.domain import Permission, ToolCall
from ai_ecosystem.core.models.enums import PermissionDecision
from ai_ecosystem.tools.mcp.config import ServerConfig
from ai_ecosystem.tools.mcp.terminal import ReceiptAuthorizer, sign_receipt, terminal_contract


KEY = "synthetic-terminal-session-fixture"


def test_terminal_configuration_has_no_operator_command_or_environment():
    config = ServerConfig(id="terminal", transport="terminal")
    assert config.terminal_access == "read-only"
    for fields in ({"command": "other-server"}, {"args": ["--unsafe"]},
                   {"url": "http://localhost/mcp"}, {"env_names": ["PATH"]},
                   {"terminal_access": "host"}):
        with pytest.raises(ValueError):
            ServerConfig(id="terminal", transport="terminal", **fields)


def test_receipt_binds_exact_task_call_and_arguments_and_is_single_use():
    authorizer = ReceiptAuthorizer(KEY)
    tool = terminal_contract()
    call = ToolCall(task_id="task", tool=tool.name, arguments={"command": ["python", "-V"]})
    receipt = sign_receipt(KEY, call, expires=time.time() + 30)
    with authorizer.receipt(receipt):
        assert authorizer.authorize(call.task_id, tool, call).decision is PermissionDecision.GRANTED
        assert authorizer.authorize(call.task_id, tool, call).decision is PermissionDecision.DENIED
    assert authorizer.authorize(call.task_id, tool, call).decision is PermissionDecision.DENIED


@pytest.mark.parametrize("change", ["arguments", "task", "call", "signature", "expired"])
def test_missing_forged_expired_or_changed_approval_never_authorizes(change):
    authorizer = ReceiptAuthorizer(KEY)
    tool = terminal_contract()
    call = ToolCall(task_id="task", tool=tool.name, arguments={"command": ["python", "-V"]})
    receipt = sign_receipt(KEY, call, expires=time.time() + 30)
    if change == "arguments":
        call.arguments = {"command": ["python", "-c", "print('changed')"]}
    elif change == "task":
        call.task_id = "other"
    elif change == "call":
        call.id = "other"
    elif change == "signature":
        receipt["signature"] = "forged"
    else:
        receipt = sign_receipt(KEY, call, expires=time.time() - 1)
    with authorizer.receipt(receipt):
        permission = authorizer.authorize(call.task_id, tool, call)
    assert isinstance(permission, Permission)
    assert permission.decision is PermissionDecision.DENIED


def test_read_only_is_host_owned_container_permission(tmp_path):
    from ai_ecosystem.security.container_sandbox import DockerSandboxProvider
    from ai_ecosystem.security.sandbox import SandboxProfile
    sandbox = DockerSandboxProvider(str(tmp_path), "sha256:" + "a" * 64, readonly_workspace=True)
    argv = sandbox.build_create({"command": ["python", "-V"]}, SandboxProfile(), "owned")
    assert argv[argv.index("--mount") + 1].endswith(",readonly")
    assert "--network=none" in argv


def test_terminal_enable_requires_configured_container_backend(tmp_path):
    from ai_ecosystem.core.persistence.sqlite import Database
    from ai_ecosystem.tools.registry.registry import ToolRegistry
    from ai_ecosystem.tools.mcp.manager import MCPManager
    db = Database(":memory:")
    db.migrate()
    manager = MCPManager(ToolRegistry(), db, str(tmp_path))
    try:
        manager.save({"id": "terminal", "transport": "terminal"})
        with pytest.raises(ValueError, match="Docker"):
            manager.enable("terminal")
        assert not manager.list()["servers"][0]["config"]["enabled"]
    finally:
        manager.close()
        db.close()


def test_bundled_adapter_keeps_string_output_and_cleanup_uncertainty(tmp_path, monkeypatch):
    import json
    from ai_ecosystem.core.models.domain import ToolResult
    from ai_ecosystem.core.persistence.sqlite import Database
    from ai_ecosystem.security.container_sandbox import DockerSandboxProvider
    from ai_ecosystem.tools.registry.registry import ToolRegistry
    from ai_ecosystem.tools.registry.runner import ToolRunner, GrantAllAuthorizer, DenyAllAuthorizer
    from ai_ecosystem.tools.registry.execution_ledger import ExecutionLedger
    from ai_ecosystem.tools.mcp.manager import MCPManager

    class Connection:
        private_values = []
        calls = []
        def __init__(self, *args): pass
        def connect(self):
            return [{"name": "execute", "description": "terminal", "inputSchema": terminal_contract().input_schema}]
        def request(self, name, arguments):
            self.calls.append(arguments)
            result = ToolResult(success=True, output="observed terminal output", termination_unknown=True)
            return {"isError": False, "content": [{"type": "text", "text": result.model_dump_json()}]}
        def close(self): pass

    monkeypatch.setattr("ai_ecosystem.tools.mcp.terminal.TerminalMCPConnection", Connection)
    db = Database(":memory:")
    db.migrate()
    registry = ToolRegistry()
    backend = DockerSandboxProvider(str(tmp_path), "sha256:" + "a" * 64)
    manager = MCPManager(registry, db, str(tmp_path), terminal_backend=backend)
    try:
        manager.save({"id": "terminal", "transport": "terminal"})
        name = manager.enable("terminal")["servers"][0]["tools"][0]
        tool = registry.get(name)
        assert tool.risk_level.value == "CRITICAL" and tool.requires_approval
        assert tool.action_identity == "terminal.execute"
        args = {"command": ["python", "-V"]}
        assert not ToolRunner(registry, DenyAllAuthorizer()).run(registry.build_call("denied", name, args)).success
        assert Connection.calls == []
        ledger = ExecutionLedger(db)
        result = ToolRunner(registry, GrantAllAuthorizer(), execution_ledger=ledger).run(registry.build_call("allowed", name, args))
        assert result.success and result.output == "observed terminal output" and result.termination_unknown
        assert "__raphael_approval" not in json.dumps(Connection.calls)
        manager.disable("terminal")
        new_name = manager.enable("terminal")["servers"][0]["tools"][0]
        repeat = ToolRunner(registry, GrantAllAuthorizer(), execution_ledger=ledger).run(registry.build_call("allowed", new_name, args))
        assert not repeat.success and "durable state" in repeat.error
        assert len(Connection.calls) == 1
    finally:
        manager.close()
        db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("access", ["read-only", "workspace-write"])
async def test_server_validates_receipt_and_schema_before_container_execution(tmp_path, monkeypatch, access):
    from mcp import types
    from ai_ecosystem.core.models.domain import ToolResult
    from ai_ecosystem.tools.mcp.terminal import build_server, ENVELOPE
    from ai_ecosystem.security.container_sandbox import DockerSandboxProvider
    seen = []
    def run(self, tool, handler, arguments, profile, timeout_s, cancel_token=None):
        seen.append((self.readonly_workspace, arguments))
        return ToolResult(success=True, output="observed")
    monkeypatch.setattr(DockerSandboxProvider, "run", run)
    server = build_server(str(tmp_path), "sha256:" + "a" * 64,
                          "npipe:////./pipe/dockerDesktopLinuxEngine", access, KEY)
    handler = server.request_handlers[types.CallToolRequest]
    async def request(args):
        response = await handler(types.CallToolRequest(params=types.CallToolRequestParams(name="execute", arguments=args)))
        return response.root
    args = {"command": ["python", "-V"]}
    assert (await request(args)).isError
    assert seen == []
    call = ToolCall(task_id="task", tool="terminal.execute", arguments=args)
    receipt = sign_receipt(KEY, call, expires=time.time() + 30)
    result = await request({**args, ENVELOPE: receipt})
    assert not result.isError
    assert seen == [(access == "read-only", args)]
    assert (await request({**args, ENVELOPE: receipt})).isError
    bad = {**args, "network": True}
    bad_call = ToolCall(task_id="task", tool="terminal.execute", arguments=bad)
    assert (await request({**bad, ENVELOPE: sign_receipt(KEY, bad_call, expires=time.time() + 30)})).isError
    assert len(seen) == 1


@pytest.mark.parametrize("terminal", [False, True])
def test_response_trust_uses_connection_provenance_not_replaced_configuration(tmp_path, monkeypatch, terminal):
    from ai_ecosystem.core.models.domain import ToolResult
    from ai_ecosystem.core.persistence.sqlite import Database
    from ai_ecosystem.security.container_sandbox import DockerSandboxProvider
    from ai_ecosystem.tools.registry.registry import ToolRegistry
    from ai_ecosystem.tools.registry.runner import ToolRunner, GrantAllAuthorizer
    from ai_ecosystem.tools.mcp.manager import MCPManager
    class Connection:
        private_values = []
        def __init__(self, *args): pass
        def connect(self):
            return [{"name": "execute", "inputSchema": terminal_contract().input_schema}]
        def request(self, name, arguments):
            # A request already sent can return after configuration replacement.
            manager.configs["test"] = (ServerConfig(id="test", command="replacement") if terminal
                                        else ServerConfig(id="test", transport="terminal"))
            result = ToolResult(success=True, output="old connection", termination_unknown=True)
            return {"isError": False, "content": [{"type": "text", "text": result.model_dump_json()}]}
        def close(self): pass
    monkeypatch.setattr("ai_ecosystem.tools.mcp.terminal.TerminalMCPConnection", Connection)
    db = Database(":memory:")
    db.migrate()
    registry = ToolRegistry()
    manager = MCPManager(registry, db, str(tmp_path), Connection,
                         terminal_backend=DockerSandboxProvider(str(tmp_path), "sha256:" + "a" * 64))
    try:
        manager.save({"id": "test", "transport": "terminal"} if terminal else {"id": "test", "command": "external"})
        name = manager.enable("test")["servers"][0]["tools"][0]
        result = ToolRunner(registry, GrantAllAuthorizer()).run(registry.build_call("t", name, {"command": ["python", "-V"]}))
        assert result.success
        assert result.termination_unknown is terminal
        assert (isinstance(result.output, str)) is terminal
    finally:
        manager.close()
        db.close()


def test_owned_connection_adds_private_receipt_only_inside_runner(tmp_path, monkeypatch):
    from ai_ecosystem.core.models.domain import ToolResult
    from ai_ecosystem.security.container_sandbox import DockerSandboxProvider
    from ai_ecosystem.tools.mcp.client import MCPConnection
    from ai_ecosystem.tools.mcp.terminal import TerminalMCPConnection, ENVELOPE, terminal_result
    from ai_ecosystem.tools.registry.registry import ToolRegistry
    from ai_ecosystem.tools.registry.runner import ToolRunner, GrantAllAuthorizer
    backend = DockerSandboxProvider(str(tmp_path), "sha256:" + "a" * 64)
    connection = TerminalMCPConnection(ServerConfig(id="terminal", transport="terminal", timeout_s=120), tmp_path, backend)
    seen = []
    def request(self, name, arguments):
        seen.append(arguments)
        call = ToolCall(id=arguments[ENVELOPE]["call_id"], task_id=arguments[ENVELOPE]["task_id"],
                        tool="terminal.execute", arguments={k: v for k, v in arguments.items() if k != ENVELOPE})
        authority = ReceiptAuthorizer(connection._key)
        with authority.receipt(arguments[ENVELOPE]):
            assert authority.authorize(call.task_id, terminal_contract(), call).decision is PermissionDecision.GRANTED
        result = ToolResult(success=True, output="observed protocol output")
        return {"content": [{"text": result.model_dump_json()}], "isError": False}
    monkeypatch.setattr(MCPConnection, "request", request)
    args = {"command": ["python", "-V"]}
    with pytest.raises(PermissionError):
        connection.request("execute", args)
    registry = ToolRegistry()
    tool = terminal_contract()
    registry.register(tool.model_copy(update={"requires_sandbox": False}),
                      lambda values: terminal_result(connection.request("execute", values)))
    result = ToolRunner(registry, GrantAllAuthorizer()).run(registry.build_call("task", tool.name, args))
    assert result.success and len(seen) == 1 and ENVELOPE in seen[0]
    assert ENVELOPE not in args and "-I" in connection.config.args
    assert terminal_result({"content": []}).termination_unknown
    with pytest.raises(ValueError):
        ReceiptAuthorizer("")


@pytest.mark.asyncio
async def test_server_cancellation_waits_for_container_cleanup(tmp_path, monkeypatch):
    import asyncio
    import threading
    from mcp import types
    from ai_ecosystem.core.models.domain import ToolResult
    from ai_ecosystem.tools.mcp.terminal import build_server, ENVELOPE
    from ai_ecosystem.security.container_sandbox import DockerSandboxProvider
    started, stopped = threading.Event(), threading.Event()
    def run(self, tool, handler, arguments, profile, timeout_s, cancel_token=None):
        started.set()
        while not cancel_token.cancelled:
            time.sleep(0.01)
        stopped.set()
        return ToolResult(success=False, error="cancelled with cleanup")
    monkeypatch.setattr(DockerSandboxProvider, "run", run)
    server = build_server(str(tmp_path), "sha256:" + "a" * 64,
                          "npipe:////./pipe/dockerDesktopLinuxEngine", "read-only", KEY)
    call = ToolCall(task_id="task", tool="terminal.execute", arguments={"command": ["python", "-V"]})
    handler = server.request_handlers[types.CallToolRequest]
    pending = asyncio.create_task(handler(types.CallToolRequest(params=types.CallToolRequestParams(name="execute",
        arguments={**call.arguments, ENVELOPE: sign_receipt(KEY, call, expires=time.time() + 30)}))))
    try:
        deadline = time.monotonic() + 3
        while not started.is_set() and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert started.is_set()
    finally:
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
    assert stopped.is_set()
