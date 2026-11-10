"""Opt-in real-engine confinement checks; only temporary workspace data is mounted."""
import json
import os

import pytest

from ai_ecosystem.security.container_sandbox import DockerSandboxProvider
from ai_ecosystem.security.sandbox import SandboxProfile
from ai_ecosystem.tools.local.terminal import terminal_tools

IMAGE = os.environ.get("AI_ECO_TEST_DOCKER_IMAGE", "")
pytestmark = pytest.mark.skipif(not IMAGE, reason="Set AI_ECO_TEST_DOCKER_IMAGE to an installed immutable Python image ID")


def run(tmp_path, command, timeout=60):
    sandbox = DockerSandboxProvider(str(tmp_path), IMAGE)
    tool, handler = terminal_tools(str(tmp_path))[0]
    return sandbox.run(tool, handler, {"command": ["python", "-c", command]},
        SandboxProfile(fs_root=str(tmp_path), max_processes=32, timeout_s=timeout), timeout)


def test_real_engine_nonroot_readonly_root_no_capabilities_and_no_network(tmp_path):
    command = '''
import json, os, socket
from pathlib import Path
blocked = False
try:
    Path('/host-root-write').write_text('should fail')
except OSError:
    blocked = True
network = False
try:
    socket.create_connection(('1.1.1.1', 80), timeout=1).close()
    network = True
except OSError:
    pass
Path('/workspace/artifact.txt').write_text('container fixture')
caps = next(line.split(':')[1].strip() for line in Path('/proc/self/status').read_text().splitlines() if line.startswith('CapEff:'))
print(json.dumps(dict(uid=os.getuid(), root_write_blocked=blocked, network_connected=network, caps=caps, socket_present=Path('/var/run/docker.sock').exists())))
'''
    result = run(tmp_path, command)
    assert result.success, result.error
    output = json.loads(result.output)
    assert output["uid"] != 0 and output["root_write_blocked"]
    assert not output["network_connected"] and not output["socket_present"]
    assert int(output["caps"], 16) == 0
    assert (tmp_path / "artifact.txt").read_text() == "container fixture"
    assert result.rollback["container_removed"] and not result.termination_unknown


def test_real_engine_timeout_removes_running_container(tmp_path):
    result = run(tmp_path, "from pathlib import Path; import time; Path('/workspace/started.txt').write_text('started'); time.sleep(60)", timeout=12)
    assert not result.success and "timed out" in result.error
    assert (tmp_path / "started.txt").read_text() == "started"
    assert result.rollback["container_removed"] and not result.termination_unknown


def test_real_engine_output_flood_is_bounded_and_marked(tmp_path):
    result = run(tmp_path, "print('x' * 200000)")
    assert result.success, result.error
    assert result.output_truncated and len(result.output) < 65000


@pytest.mark.parametrize("conflict", [False, True])
def test_selected_file_restore_uses_docker_and_refuses_newer_edits(tmp_path, conflict):
    from ai_ecosystem.agent.orchestrator.checkpoints import WorkspaceCheckpoints
    from ai_ecosystem.core.runtime import AgentRuntime
    from ai_ecosystem.core.persistence.conversations import ConversationStore
    from ai_ecosystem.core.models.enums import TaskState
    from ai_ecosystem.tools import ToolRegistry, ToolRunner, GrantAllAuthorizer
    runtime = AgentRuntime(":memory:")
    store, registry = ConversationStore(runtime.db), ToolRegistry()
    for tool, handler in terminal_tools(str(tmp_path)):
        registry.register(tool, handler)
    runner = ToolRunner(registry, GrantAllAuthorizer(), sandbox=DockerSandboxProvider(str(tmp_path), IMAGE),
        sandbox_profiles={"terminal": SandboxProfile(fs_root=str(tmp_path), max_processes=32, timeout_s=30)})
    checkpoints = WorkspaceCheckpoints(runtime, str(tmp_path), runner, store, enabled=True)
    path = tmp_path / "report.txt"
    path.write_text("original fixture")
    task, context = runtime.manager.create_task("Edit", "Edit report")
    sid = store.create("Fixture")
    store.attach(task.id, sid, context.goal)
    try:
        checkpoints.capture(task.id, ["report.txt"])
        path.write_text("edited fixture")
        runtime.manager.transition(task.id, TaskState.FAILED)
        checkpoints.finish(task.id)
        store.release(sid, task.id)
        checkpoint = checkpoints.list(task.id)[0]
        if conflict:
            path.write_text("newer operator change")
            with pytest.raises(ValueError):
                checkpoints.restore(task.id, checkpoint["id"])
            assert path.read_text() == "newer operator change"
        else:
            result = checkpoints.restore(task.id, checkpoint["id"])
            assert result["restored"] and path.read_text() == "original fixture"
            from ai_ecosystem.interface.api import RuntimeAPI
            assert RuntimeAPI(runtime).get_task_result(result["task_id"])["verification_status"] == "ARTIFACT_CHECKED"
    finally:
        runtime.shutdown()
