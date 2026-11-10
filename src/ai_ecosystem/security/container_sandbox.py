"""Explicit local Docker execution for arbitrary argv; never falls back to host execution."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
import hashlib
from contextlib import contextmanager
from pathlib import Path

from ai_ecosystem.core.models.domain import ToolResult
from ai_ecosystem.security.sandbox import SandboxProvider


class DockerSandboxProvider(SandboxProvider):
    def __init__(
        self,
        workspace: str,
        image: str,
        endpoint: str | None = None,
        docker_binary: str | None = None,
        readonly_workspace: bool = False,
    ):
        self.root = Path(workspace).resolve()
        if not self.root.is_dir() or any(c in str(self.root) for c in ",\r\n"):
            raise ValueError(
                "A local workspace directory without mount-option delimiters is required"
            )
        if not re.fullmatch(r"(?:[a-zA-Z0-9._:/-]+@)?sha256:[a-f0-9]{64}", image):
            raise ValueError("Configure a locally installed immutable sha256 container image")
        self.image = image
        self.readonly_workspace = readonly_workspace
        uid = getattr(os, "getuid", lambda: 0)()
        gid = getattr(os, "getgid", lambda: 0)()
        self.user = f"{uid}:{gid}" if os.name != "nt" and uid > 0 else "65534:65534"
        self._input = threading.local()
        self.endpoint = endpoint or (
            "npipe:////./pipe/dockerDesktopLinuxEngine"
            if os.name == "nt"
            else "unix:///var/run/docker.sock"
        )
        local_pipe = self.endpoint in {
            "npipe:////./pipe/dockerDesktopLinuxEngine",
            "npipe:////./pipe/docker_engine",
        }
        local_socket = (
            self.endpoint.startswith("unix:///")
            and ".." not in self.endpoint.split("/")
            and not any(c in self.endpoint for c in "\r\n")
        )
        if not local_pipe and not local_socket:
            raise ValueError(
                "The isolated execution backend requires an explicit local engine socket"
            )
        self.binary = docker_binary or self._find_binary()

    def _find_binary(self) -> str | None:
        filename = "docker.exe" if os.name == "nt" else "docker"
        for entry in os.environ.get("PATH", "").split(os.pathsep):
            folder = Path(entry)
            if not folder.is_absolute():
                continue
            candidate = folder / filename
            if candidate.is_file() and not candidate.resolve().is_relative_to(self.root):
                return str(candidate.resolve())
        return None

    @contextmanager
    def input_bytes(self, data: bytes):
        if len(data) > 1_000_000 or getattr(self._input, "data", None) is not None:
            raise ValueError("Invalid or nested private container input")
        self._input.data = data
        try:
            yield hashlib.sha256(data).hexdigest()
        finally:
            self._input.data = None

    @staticmethod
    def _env() -> dict:
        return {
            k: os.environ[k]
            for k in ("SystemRoot", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH")
            if k in os.environ
        }

    def _command(self, config: str, arguments: list[str]) -> list[str]:
        if not self.binary:
            raise RuntimeError("Docker CLI unavailable; no host command was started")
        return [self.binary, "--host", self.endpoint, "--config", config, *arguments]

    def _cli(self, arguments: list[str], config: str, timeout: float = 10):
        return subprocess.run(
            self._command(config, arguments),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=self._env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def _cleanup(self, name: str, config: str, creation_confirmed: bool) -> bool:
        for _ in range(2):
            try:
                if self._cli(["rm", "--force", "--volumes", name], config).returncode == 0:
                    return True
                if creation_confirmed:
                    state = self._cli(["inspect", "--format", "{{.Id}}", name], config)
                    if state.returncode != 0 and "no such object" in state.stderr.lower() and name in state.stderr:
                        return True
            except (OSError, RuntimeError, subprocess.SubprocessError):
                pass
        return False

    def build_create(self, arguments: dict, profile, name: str, readonly_workspace: bool = False) -> list[str]:
        data = getattr(self._input, "data", None)
        digest = hashlib.sha256(data).hexdigest() if data is not None else None
        if arguments.get("stdin_sha256") != digest:
            raise ValueError("Private input is not bound to this authorized action")
        if profile.max_disk_mb or profile.max_cpu_s:
            raise ValueError("Requested disk or total CPU quota is not supported by this backend")
        command = arguments.get("command")
        if (
            not isinstance(command, list)
            or not command
            or any(not isinstance(s, str) or not s or "\x00" in s for s in command)
        ):
            raise ValueError("Command must be a nonempty argv list")
        if profile.allow_network:
            raise ValueError("This isolation backend does not permit network access")
        cwd = arguments.get("cwd", ".") or "."
        if not isinstance(cwd, str):
            raise ValueError("cwd must be a workspace-relative directory")
        target = (self.root / cwd).resolve()
        if not target.is_relative_to(self.root) or not target.is_dir():
            raise ValueError("cwd escapes the mounted workspace or is not a directory")
        workdir = "/workspace/" + target.relative_to(self.root).as_posix()
        return [
            "create",
            "--name",
            name,
            "--pull=never",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges=true",
            "--security-opt=seccomp=builtin",
            "--user=" + self.user,
            "--no-healthcheck",
            f"--pids-limit={min(64, max(1, profile.max_processes))}",
            f"--memory={profile.max_memory_mb or 512}m",
            f"--memory-swap={profile.max_memory_mb or 512}m",
            "--cpus=1",
            "--log-driver=none",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,noexec,size=64m",
            "--mount",
            f"type=bind,source={self.root},target=/workspace" + (",readonly" if readonly_workspace or self.readonly_workspace else ""),
            "--workdir",
            workdir,
            "--entrypoint=" + command[0],
            *(["--interactive"] if data is not None else []),
            self.image,
            *command[1:],
        ]

    def run(self, tool, handler, arguments, profile, timeout_s, cancel_token=None) -> ToolResult:
        git_commands = {
            "git.status": ["git", "-c", "safe.directory=*", "-c", "core.fsmonitor=false", "--no-optional-locks", "status", "--short", "--branch", "--ignore-submodules=all"],
            "git.diff": ["git", "-c", "safe.directory=*", "-c", "core.fsmonitor=false", "--no-pager", "diff", "--no-ext-diff", "--no-textconv", "--stat", "--", "."],
        }
        readonly_workspace = tool.name in git_commands
        if readonly_workspace:
            arguments = {**arguments, "command": git_commands[tool.name]}
        if (tool.name != "terminal.execute" and not readonly_workspace) or "arbitrary-code-execution" not in tool.capabilities:
            return ToolResult(
                success=False,
                error="Container backend only supports the registered argv terminal contract",
            )
        if cancel_token is not None and cancel_token.cancelled:
            return ToolResult(success=False, error="Cancelled before isolated execution")
        try:
            requested = float(arguments.get("timeout_s", timeout_s))
            if requested <= 0 or not requested < float("inf"):
                raise ValueError("Invalid command timeout")
            timeout = min(requested, timeout_s, profile.timeout_s)
            name = "raphael-" + uuid.uuid4().hex
            create = self.build_create(arguments, profile, name, readonly_workspace)
        except (ValueError, TypeError):
            return ToolResult(
                success=False, error="Invalid isolated command, workspace, or timeout"
            )
        deadline = min(
            time.monotonic() + timeout, getattr(cancel_token, "deadline", None) or float("inf")
        )
        output = bytearray()
        output_lock = threading.Lock()
        truncated = threading.Event()
        process = None
        reader = None
        writer = None
        created = False
        creation_confirmed = False
        result = ToolResult(success=False, error="Isolated command was not started")
        with tempfile.TemporaryDirectory(prefix="raphael-docker-config-") as config:
            try:
                inspect = self._cli(
                    ["image", "inspect", "--format", "{{.Os}}", self.image],
                    config,
                    timeout=max(0.01, min(30, deadline - time.monotonic())),
                )
                if inspect.returncode != 0 or inspect.stdout.strip() != "linux":
                    return ToolResult(
                        success=False,
                        error="Local Linux container engine or configured image unavailable; no host command was started",
                    )
                if time.monotonic() >= deadline or (cancel_token and cancel_token.cancelled):
                    return ToolResult(
                        success=False, error="Cancelled or timed out before container creation"
                    )
                created = True  # Create may time out after the daemon creates it.
                creation = self._cli(
                    create, config, timeout=max(0.01, min(30, deadline - time.monotonic()))
                )
                creation_confirmed = creation.returncode == 0
                if creation.returncode:
                    result.error = "Container creation failed; no host fallback was attempted"
                elif time.monotonic() >= deadline or (cancel_token and cancel_token.cancelled):
                    result.error = "Cancelled or timed out before isolated command startup"
                else:
                    process = subprocess.Popen(
                        self._command(config, ["start", "--attach", *(["--interactive"] if getattr(self._input, "data", None) is not None else []), name]),
                        stdin=subprocess.PIPE if getattr(self._input, "data", None) is not None else subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        env=self._env(),
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )

                    def drain():
                        stream = process.stdout
                        if stream is None:
                            return
                        while True:
                            chunk = stream.read(4096)
                            if not chunk:
                                break
                            with output_lock:
                                if len(chunk) > max(0, 64000 - len(output)):
                                    truncated.set()
                                output.extend(chunk[: max(0, 64000 - len(output))])

                    reader = threading.Thread(target=drain, daemon=True, name="container-output")
                    reader.start()
                    data = getattr(self._input, "data", None)
                    if data is not None:
                        def feed():
                            try:
                                stream = process.stdin
                                if stream is not None:
                                    stream.write(data)
                                    stream.close()
                            except (OSError, ValueError):
                                pass
                        writer = threading.Thread(target=feed, daemon=True, name="container-input")
                        writer.start()
                    while (
                        process.poll() is None
                        and time.monotonic() < deadline
                        and not (cancel_token and cancel_token.cancelled)
                    ):
                        time.sleep(0.01)
                    if process.poll() is None:
                        result.error = "Isolated command cancelled or timed out"
                    else:
                        state = self._cli(
                            ["inspect", "--format", "{{.State.Running}} {{.State.ExitCode}}", name],
                            config,
                        )
                        parts = state.stdout.strip().split()
                        if state.returncode == 0 and len(parts) == 2 and parts[0] == "false":
                            code = int(parts[1])
                            result = ToolResult(
                                success=code == 0 and process.returncode == 0,
                                exit_code=code,
                                error=None
                                if code == 0 and process.returncode == 0
                                else "Isolated command failed",
                            )
                        else:
                            result.error = "Could not establish isolated command outcome"
            except subprocess.TimeoutExpired:
                result = ToolResult(success=False, error="Isolated command setup or execution timed out")
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                result = ToolResult(
                    success=False,
                    error="Local isolation backend unavailable or command outcome unknown",
                )
            finally:
                removed = not created
                if created:
                    removed = self._cleanup(name, config, creation_confirmed)
                if process is not None and process.poll() is None:
                    try:
                        process.kill()
                        process.wait(timeout=2)
                    except (OSError, subprocess.SubprocessError):
                        pass
                if reader:
                    reader.join(timeout=1)
                if writer:
                    writer.join(timeout=1)
                if created and not removed:
                    result.success = False
                    result.termination_unknown = True
                    result.error = (
                        f"Container cleanup not confirmed; inspect {name} before reconciliation"
                    )
                result.rollback = {
                    "rollbackable": False,
                    "container_removed": removed,
                    "reason": "workspace side effects are not rolled back",
                }
                with output_lock:
                    result.output = output.decode("utf-8", "replace")
                    result.output_truncated = truncated.is_set()
                    if result.output_truncated:
                        result.output += "\n[truncated: output exceeded cap]"
        return result
