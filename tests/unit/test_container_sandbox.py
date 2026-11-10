import io
import subprocess

import pytest

from ai_ecosystem.agent.executor.cancellation import CancellationToken
from ai_ecosystem.core.models.domain import ToolCall
from ai_ecosystem.security.container_sandbox import DockerSandboxProvider
from ai_ecosystem.security.sandbox import SandboxProfile
from ai_ecosystem.tools import ToolRegistry, ToolRunner, GrantAllAuthorizer
from ai_ecosystem.tools.local.terminal import terminal_tools

IMAGE = "sha256:" + "a" * 64


def provider(tmp_path):
    binary = tmp_path / "docker.exe"
    binary.touch()
    return DockerSandboxProvider(str(tmp_path), IMAGE, docker_binary=str(binary))


def test_container_has_only_workspace_mount_and_no_network_or_privileges(tmp_path):
    sandbox = provider(tmp_path)
    argv = sandbox.build_create(
        {"command": ["python", "-c", "print(1)"]}, SandboxProfile(), "owned"
    )
    assert "--network=none" in argv and "--read-only" in argv
    assert "--cap-drop=ALL" in argv and "--security-opt=no-new-privileges=true" in argv
    assert "--pull=never" in argv and "--user=" + sandbox.user in argv
    assert argv.count("--mount") == 1
    assert (
        argv[argv.index("--mount") + 1]
        == f"type=bind,source={tmp_path.resolve()},target=/workspace"
    )
    assert argv[-3:] == [IMAGE, "-c", "print(1)"]
    assert not any("docker.sock" in a or a in {"--privileged", "--env-file", "--env"} for a in argv)


def test_remote_daemon_and_mutable_image_are_rejected(tmp_path):
    with pytest.raises(ValueError):
        DockerSandboxProvider(str(tmp_path), IMAGE, endpoint="tcp://remote:2375")
    with pytest.raises(ValueError):
        DockerSandboxProvider(str(tmp_path), "python:latest")


def test_cwd_cannot_add_a_host_mount_or_escape_workspace(tmp_path):
    sandbox = provider(tmp_path)
    with pytest.raises(ValueError):
        sandbox.build_create({"command": ["sh"], "cwd": "../outside"}, SandboxProfile(), "owned")


def test_process_supervision_never_runs_arbitrary_terminal_without_isolation(tmp_path):
    registry = ToolRegistry()
    for tool, handler in terminal_tools(str(tmp_path)):
        registry.register(tool, handler)
    result = ToolRunner(registry, GrantAllAuthorizer()).run(
        ToolCall(task_id="t", tool="terminal.execute", arguments={"command": ["should-never-run"]})
    )
    assert not result.success
    assert "filesystem isolation" in result.error.lower()


def test_git_inspection_is_isolated_because_repo_config_can_execute_code(tmp_path):
    from ai_ecosystem.tools.local.git_tools import git_tools
    sandbox = provider(tmp_path)
    registry = ToolRegistry()
    for tool, handler in git_tools(str(tmp_path)):
        assert tool.requires_sandbox and "arbitrary-code-execution" in tool.capabilities
        assert tool.observation_only
        registry.register(tool, handler)
    result = ToolRunner(registry, GrantAllAuthorizer()).run(ToolCall(
        task_id="t", tool="git.status", arguments={"cwd": "."}
    ))
    assert not result.success and "filesystem isolation" in result.error
    argv = sandbox.build_create({"command": ["git", "status"], "cwd": "."},
                                 SandboxProfile(), "owned", readonly_workspace=True)
    assert argv[argv.index("--mount") + 1].endswith(",readonly")


@pytest.mark.parametrize("removed", [True, False])
def test_timeout_reports_cleanup_uncertainty_honestly(tmp_path, monkeypatch, removed):
    sandbox = provider(tmp_path)
    removals = []

    def cli(arguments, config, timeout=10):
        if arguments[:2] == ["image", "inspect"]:
            return subprocess.CompletedProcess(arguments, 0, "linux", "")
        if arguments[:2] == ["rm", "--force"]:
            removals.append(arguments[-1])
            return subprocess.CompletedProcess(arguments, 0 if removed else 1, "", "")
        return subprocess.CompletedProcess(arguments, 0, "container-id", "")

    class Process:
        stdout = io.BytesIO(b"observed output")
        returncode = None

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = -1

        def wait(self, timeout=None):
            self.returncode = -1

    monkeypatch.setattr(sandbox, "_cli", cli)
    monkeypatch.setattr(
        "ai_ecosystem.security.container_sandbox.subprocess.Popen", lambda *a, **k: Process()
    )
    tool, handler = terminal_tools(str(tmp_path))[0]
    outcome = sandbox.run(
        tool,
        handler,
        {"command": ["sleep", "10"], "timeout_s": 0.03},
        SandboxProfile(),
        0.03,
        CancellationToken().child(0.03),
    )
    assert not outcome.success and outcome.termination_unknown is not removed
    assert len(removals) == (1 if removed else 2)


@pytest.mark.parametrize("exit_code", [0, 7])
def test_stopped_container_output_is_bounded_marked_and_exit_checked(tmp_path, monkeypatch, exit_code):
    sandbox = provider(tmp_path)
    def cli(arguments, config, timeout=10):
        output = "linux" if arguments[:2] == ["image", "inspect"] else f"false {exit_code}" if arguments[0] == "inspect" else "owned"
        return subprocess.CompletedProcess(arguments, 0, output, "")
    class Process:
        stdout = io.BytesIO(b"x" * 300000)
        returncode = exit_code
        def poll(self): return self.returncode
    monkeypatch.setattr(sandbox, "_cli", cli)
    monkeypatch.setattr("ai_ecosystem.security.container_sandbox.subprocess.Popen", lambda *a, **k: Process())
    tool, handler = terminal_tools(str(tmp_path))[0]
    result = sandbox.run(tool, handler, {"command": ["echo", "fixture"]}, SandboxProfile(), 2)
    assert result.success is (exit_code == 0)
    assert result.exit_code == exit_code
    assert len(result.output) < 65000 and "truncated" in result.output
    assert result.output_truncated
    assert result.rollback["container_removed"] and not result.termination_unknown


def test_missing_engine_never_starts_a_host_or_container_command(tmp_path, monkeypatch):
    sandbox = provider(tmp_path)
    monkeypatch.setattr(sandbox, "_cli", lambda arguments, config, timeout=10: subprocess.CompletedProcess(arguments, 1, "", ""))
    monkeypatch.setattr("ai_ecosystem.security.container_sandbox.subprocess.Popen", lambda *a, **k: pytest.fail("Command started without isolation"))
    tool, handler = terminal_tools(str(tmp_path))[0]
    result = sandbox.run(tool, handler, {"command": ["do-not-start"]}, SandboxProfile(), 2)
    assert not result.success and "unavailable" in result.error


def test_create_timeout_and_failed_cleanup_preserve_container_uncertainty(tmp_path, monkeypatch):
    sandbox = provider(tmp_path)
    def cli(arguments, config, timeout=10):
        if arguments[0] == "create":
            raise subprocess.TimeoutExpired("synthetic-create", 1)
        if arguments[0] == "rm":
            return subprocess.CompletedProcess(arguments, 1, "", "")
        return subprocess.CompletedProcess(arguments, 0, "linux", "")
    monkeypatch.setattr(sandbox, "_cli", cli)
    tool, handler = terminal_tools(str(tmp_path))[0]
    result = sandbox.run(tool, handler, {"command": ["python", "-c", "print(1)"]}, SandboxProfile(), 2)
    assert not result.success and result.termination_unknown
    assert "raphael-" in result.error and not result.rollback["container_removed"]


def test_cleanup_can_confirm_a_container_already_removed_by_engine(tmp_path, monkeypatch):
    sandbox = provider(tmp_path)
    def cli(arguments, config, timeout=10):
        if arguments[0] == "rm":
            return subprocess.CompletedProcess(arguments, 1, "", "No such container")
        if arguments[0] == "inspect" and arguments[-2] == "{{.Id}}":
            return subprocess.CompletedProcess(arguments, 1, "", "Error: No such object: " + arguments[-1])
        output = "linux" if arguments[:2] == ["image", "inspect"] else "false 0" if arguments[0] == "inspect" else "created"
        return subprocess.CompletedProcess(arguments, 0, output, "")
    class Process:
        stdout = io.BytesIO(b"fixture")
        returncode = 0
        def poll(self): return 0
    monkeypatch.setattr(sandbox, "_cli", cli)
    monkeypatch.setattr("ai_ecosystem.security.container_sandbox.subprocess.Popen", lambda *a, **k: Process())
    tool, handler = terminal_tools(str(tmp_path))[0]
    result = sandbox.run(tool, handler, {"command": ["python", "-c", "print(1)"]}, SandboxProfile(), 2)
    assert result.success and result.rollback["container_removed"] and not result.termination_unknown
