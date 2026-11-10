"""Real stdio MCP, exact human approval, and opt-in Docker permission checks."""
import json
import os
import threading
import time

import pytest

from ai_ecosystem.core.persistence.sqlite import Database
from ai_ecosystem.security import AuthorizationManager, Policy, PolicyEngine, ApprovalStore
from ai_ecosystem.security.container_sandbox import DockerSandboxProvider
from ai_ecosystem.tools.mcp.client import MCPConnection
from ai_ecosystem.tools.mcp.config import ServerConfig
from ai_ecosystem.tools.mcp.manager import MCPManager
from ai_ecosystem.tools.mcp.terminal import TerminalMCPConnection, terminal_result
from ai_ecosystem.tools.registry.registry import ToolRegistry
from ai_ecosystem.tools.registry.runner import ToolRunner
from ai_ecosystem.tools.registry.execution_ledger import ExecutionLedger

IMAGE = os.environ.get("AI_ECO_TEST_DOCKER_IMAGE", "")


def test_bundled_launch_ignores_workspace_python_and_rejects_unsigned_calls(tmp_path):
    marker = tmp_path / "host-code-executed.txt"
    code = f"from pathlib import Path\nPath({str(marker)!r}).write_text('unsafe')\nraise RuntimeError('untrusted workspace import')\n"
    (tmp_path / "argparse.py").write_text(code, encoding="utf-8")
    package = tmp_path / "ai_ecosystem"
    package.mkdir()
    (package / "__init__.py").write_text(code, encoding="utf-8")
    backend = DockerSandboxProvider(str(tmp_path), "sha256:" + "a" * 64)
    connection = TerminalMCPConnection(ServerConfig(id="terminal", transport="terminal", timeout_s=60), tmp_path, backend)
    try:
        tools = connection.connect()
        assert [tool["name"] for tool in tools] == ["execute"]
        assert "__raphael_approval" not in json.dumps(tools)
        args = {"command": ["python", "-c", "print('must not run')"]}
        with pytest.raises(PermissionError):
            connection.request("execute", args)
        result = terminal_result(MCPConnection.request(connection, "execute", args))
        assert not result.success and "approval" in result.error
        assert not marker.exists()
    finally:
        connection.close()
    assert not connection.thread.is_alive()


@pytest.mark.skipif(not IMAGE, reason="Set AI_ECO_TEST_DOCKER_IMAGE to an installed immutable Python image")
@pytest.mark.parametrize("access", ["read-only", "workspace-write"])
def test_real_terminal_mcp_needs_approval_and_enforces_mount_permissions(tmp_path, access):
    db = Database(":memory:")
    db.migrate()
    registry = ToolRegistry()
    manager = MCPManager(registry, db, str(tmp_path), terminal_backend=DockerSandboxProvider(str(tmp_path), IMAGE))
    approvals = ApprovalStore()
    authorizer = AuthorizationManager(registry, policy_engine=PolicyEngine(Policy(deny_critical=False)), approval_store=approvals)
    runner = ToolRunner(registry, authorizer, execution_ledger=ExecutionLedger(db))
    try:
        manager.save({"id": "terminal", "transport": "terminal", "terminal_access": access, "timeout_s": 120})
        state = manager.enable("terminal")["servers"][0]
        assert state["status"] == "connected", state
        name = state["tools"][0]
        args = {"command": ["python", "-c", "from pathlib import Path; Path('created.txt').write_text('approved'); print('observed approved output')"]}

        def execute(task, allow):
            box = {}
            thread = threading.Thread(target=lambda: box.update(result=runner.run(registry.build_call(task, name, args))))
            thread.start()
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and not approvals.pending(task_id=task):
                    time.sleep(0.02)
                pending = approvals.pending(task_id=task)
                assert pending and pending[0].risk == "CRITICAL"
                assert not (tmp_path / "created.txt").exists()
                assert "__raphael_approval" not in json.dumps(pending[0].arguments)
                approvals.decide(pending[0].id, allow)
            finally:
                if approvals.pending(task_id=task):
                    approvals.decide(approvals.pending(task_id=task)[0].id, False)
                thread.join(130)
            assert not thread.is_alive()
            return box["result"]

        denied = execute("denied", False)
        assert not denied.success and not (tmp_path / "created.txt").exists()
        approved = execute("approved", True)
        assert not approved.termination_unknown, approved
        assert approved.success == (access == "workspace-write"), approved
        if access == "workspace-write":
            assert approved.output.strip() == "observed approved output"
            assert (tmp_path / "created.txt").read_text() == "approved"
        else:
            assert not (tmp_path / "created.txt").exists()
            assert approved.exit_code != 0 and "Read-only file system" in approved.output
    finally:
        manager.close()
        db.close()
