"""Production composition root for the local authenticated runtime API."""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import secrets
import sys
import threading
from dataclasses import dataclass, field
from typing import Any

from ai_ecosystem.agent.executor.cancellation import CancellationToken
from ai_ecosystem.agent.orchestrator import AgentConfig, SingleAgent
from ai_ecosystem.agent.orchestrator.conversation import ConversationAgent, LoopOptions
from ai_ecosystem.core.persistence.conversations import ConversationStore
from ai_ecosystem.tools.local.agent_tools import conversation_tools
from ai_ecosystem.tools.local.file_search import LocalFileSearch
from ai_ecosystem.tools.local.web_fetch import web_fetch_tools, web_guard
from ai_ecosystem.agent.multi.definitions import AgentDefinition, AgentStatus
from ai_ecosystem.agent.multi.manager import AgentRegistry
from ai_ecosystem.core.config import AppConfig
from ai_ecosystem.core.events.bus import Event
from ai_ecosystem.core.events.sqlite import SqliteEventStore
from ai_ecosystem.core.models.enums import EventType, RiskLevel, TaskState
from ai_ecosystem.core.models import Tool
from ai_ecosystem.core.persistence import (
    SqliteApprovalRepository,
    SqliteMemoryRepository,
    SqliteSkillRepository,
)
from ai_ecosystem.core.runtime import AgentRuntime
from ai_ecosystem.core.secrets import looks_like_secret_value
from ai_ecosystem.intelligence import (
    MockModelProvider,
    ModelProvider,
    ModelRouter,
    ProviderProfile,
)
from ai_ecosystem.intelligence.models.providers import ModelResponse
from ai_ecosystem.intelligence.models.ollama import (
    DEFAULT_ENDPOINT as OLLAMA_DEFAULT_ENDPOINT,
    OllamaModelProvider,
    OllamaSettings,
    check_ollama,
    list_ollama_models,
)
from ai_ecosystem.intelligence.models.compatible import (
    CompatibleModelProvider,
    CompatibleSettings,
    GroqConfigurationError,
    discover_models,
    groq_credential_configured,
    local_endpoint,
)
from ai_ecosystem.interface.api import ApiError, RuntimeAPI
from ai_ecosystem.interface.server import LocalHttpServer
from ai_ecosystem.personalization.memory import MemoryStore
from ai_ecosystem.learning.runtime import RuntimeFeedback
from ai_ecosystem.personalization.personality import (
    PersonalizationEngine,
    PersonalityStore,
    PreferenceStore,
)
from ai_ecosystem.security import (
    ApprovalStore,
    AuthorizationManager,
    Policy,
    PolicyEngine,
    RiskContext,
)
from ai_ecosystem.security.data_policy import DataClass
from ai_ecosystem.system.monitor.manager import SystemAwarenessManager
from ai_ecosystem.system.monitor.probe import LocalSystemProbe
from ai_ecosystem.tools import (
    ToolRegistry,
    ToolRunner,
    filesystem_tools,
    clock_tools,
    git_tools,
    respond_tools,
    terminal_tools,
    web_search_tools,
)
from ai_ecosystem.tools.registry import ToolHandler
from ai_ecosystem.tools.registry.execution_ledger import ExecutionLedger
from ai_ecosystem.tools.mcp.manager import MCPManager

log = logging.getLogger("ai_ecosystem.serve")


@dataclass
class Stack:
    config: AppConfig
    runtime: AgentRuntime
    api: RuntimeAPI
    server: LocalHttpServer
    agent: SingleAgent | ConversationAgent | None = None
    providers: list[ModelProvider] = field(default_factory=list)
    model_configured: bool = False
    workspace: str = ""
    auth_token: str | None = None
    dispatcher: BoundedDispatcher | None = None
    mcp: MCPManager | None = None
    shutdown_token: CancellationToken = field(default_factory=CancellationToken)


class BoundedDispatcher:
    """Fixed worker pool with bounded intake and cooperative shutdown."""

    def __init__(self, max_workers: int = 2, max_queued: int = 16) -> None:
        import queue

        self._queue: queue.Queue = queue.Queue(maxsize=max(0, max_queued))
        self._stopped = threading.Event()
        self._intake_lock = threading.Lock()
        self._workers = [
            threading.Thread(target=self._loop, daemon=True, name=f"agent-worker-{i}")
            for i in range(max(1, max_workers))
        ]
        for worker in self._workers:
            worker.start()

    @property
    def depth(self) -> int:
        return self._queue.qsize()

    def submit(self, task_id: str, fn: Any) -> None:
        import queue

        with self._intake_lock:
            if self._stopped.is_set():
                raise ApiError("unavailable", "Raphael is shutting down")
            try:
                self._queue.put_nowait((task_id, fn))
            except queue.Full:
                raise ApiError("queue_full", "agent queue is full; try again later") from None

    def _loop(self) -> None:
        import queue

        while not self._stopped.is_set() or not self._queue.empty():
            try:
                _, fn = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                fn()
            except Exception as exc:
                log.error("agent worker failed: %s", exc)
            finally:
                self._queue.task_done()

    def shutdown(self, timeout_s: float = 10.0) -> bool:
        import time

        with self._intake_lock:
            self._stopped.set()
        deadline = time.monotonic() + min(max(timeout_s, 0.0), 60.0)
        for worker in self._workers:
            worker.join(max(0.0, deadline - time.monotonic()))
        return not any(worker.is_alive() for worker in self._workers)


def load_or_create_token(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as handle:
            token = handle.read().strip()
        if token:
            return token
    except OSError:
        pass
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    token = secrets.token_urlsafe(32)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        with open(path, encoding="utf-8") as handle:
            existing = handle.read().strip()
        if existing:
            return existing
        raise RuntimeError("credential file exists but contains no token") from None
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(token)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    return token


def build_router() -> tuple[ModelRouter, list[ModelProvider], bool]:
    """Build an Ollama-only router; provider switching happens through RuntimeAPI."""
    endpoint = (
        os.environ.get("AI_ECO_MODEL_ENDPOINT")
        or os.environ.get("MODEL_ENDPOINT")
        or OLLAMA_DEFAULT_ENDPOINT
    )
    model = os.environ.get("AI_ECO_MODEL_NAME") or os.environ.get("MODEL_NAME") or ""
    settings = OllamaSettings(endpoint=endpoint, model=model)
    if not settings.model:
        try:
            available = list_ollama_models(settings.endpoint)
        except Exception:
            available = []
        if available:
            settings.model = available[0]

    router = ModelRouter()
    if settings.model:
        provider = OllamaModelProvider(settings)
        router.register(
            provider,
            ProviderProfile(
                provider_id=provider.provider_id,
                local=True,
                trusted=False,
                data_classes=set(DataClass),
                latency_class="standard",
                retains_data=False,
                trains_on_data=False,
            ),
        )
        return router, [provider], True

    # Keep the runtime/agent shell constructible before the user selects a model.
    # This stub is deliberately not returned as a configured/selectable provider.
    from ai_ecosystem.core.errors.exceptions import ModelUnavailableError

    def unavailable(_request: Any) -> ModelResponse:
        raise ModelUnavailableError(
            "Ollama is not configured: start Ollama, install a model, and select it in Raphael Settings"
        )

    stub = MockModelProvider("unconfigured", handler=unavailable)
    router.register(
        stub,
        ProviderProfile(
            provider_id=stub.provider_id,
            local=True,
            data_classes=set(DataClass),
        ),
    )
    return router, [], False


def build_stack(
    config: AppConfig | None = None,
    workspace: str = "workspace",
    auth_token: str | None = None,
    no_auth: bool = False,
) -> Stack:
    config = config or AppConfig.from_env()
    workspace = os.path.abspath(workspace)
    os.makedirs(workspace, exist_ok=True)
    runtime = AgentRuntime(config.db_path)
    conversations = ConversationStore(runtime.db)
    from ai_ecosystem.agent.orchestrator.inference import InferenceJournal
    InferenceJournal(runtime.db).recover_interrupted()
    conversations.import_legacy(runtime)
    bus = runtime.bus
    bus._on_error = lambda report: log.error("event subscriber failed: %s", report)  # noqa: SLF001
    events = SqliteEventStore(runtime.db)
    events.attach(bus)
    registry = ToolRegistry()
    raw_allowlist = os.environ.get("AI_ECO_ENV_ALLOWLIST", "")
    env_allowlist = frozenset(name.strip() for name in raw_allowlist.split(",") if name.strip())
    bundles: list[tuple[Tool, ToolHandler]] = (
        list(filesystem_tools(workspace))
        + list(git_tools(workspace))
        + list(respond_tools())
        + list(clock_tools())
        + list(terminal_tools(workspace, env_allowlist or None))
        + list(web_search_tools())
        + list(web_fetch_tools())
    )
    for tool, handler in bundles:
        registry.register(tool, handler, argument_guard=web_guard if tool.name in {"web.search", "web.fetch"} else None)
    subagents = AgentRegistry(runtime.db, bus)
    researcher = subagents.lookup("researcher")
    if researcher is None:
        researcher = subagents.register(
            AgentDefinition(
                id="researcher",
                name="Research specialist",
                role="research",
                description="Searches the public web and returns attributed source data.",
                capabilities=["research", "web search"],
                allowed_tools=["web.search", "web.fetch", "filesystem.read", "filesystem.list", "system.date"],
            )
        )
    if researcher.status is AgentStatus.CREATED:
        subagents.set_status(researcher.id, AgentStatus.READY)
    if researcher.name == "Research specialist" and researcher.allowed_tools == ["web.search"]:
        researcher.allowed_tools = ["web.search", "web.fetch", "filesystem.read", "filesystem.list", "system.date"]
        subagents._table.update(researcher)
    workspace_reader = subagents.lookup("workspace_reader")
    if workspace_reader is None:
        workspace_reader = subagents.register(
            AgentDefinition(
                id="workspace_reader", name="Workspace analyst", role="workspace",
                description="Inspects allowed workspace files and verifies bounded file properties.",
                capabilities=["workspace inspection", "file analysis"],
                allowed_tools=["filesystem.read", "filesystem.list", "filesystem.exists",
                               "agent.verify", "agent.history"],
            )
        )
    if workspace_reader.status is AgentStatus.CREATED:
        subagents.set_status(workspace_reader.id, AgentStatus.READY)
    floor = {
        "LOW": RiskLevel.LOW,
        "MEDIUM": RiskLevel.MEDIUM,
        "HIGH": RiskLevel.HIGH,
        "CRITICAL": RiskLevel.CRITICAL,
    }.get(config.require_approval.strip().upper())
    # The local policy grants only through MEDIUM. HIGH actions must enter
    # the approval queue, including network tools and delegated actions.
    if floor is None or floor is RiskLevel.CRITICAL:
        floor = RiskLevel.HIGH
    approval_store = ApprovalStore(SqliteApprovalRepository(runtime.db))
    authorizer = AuthorizationManager(
        registry,
        policy_engine=PolicyEngine(
            Policy(
                name="local-operator",
                auto_grant_up_to=RiskLevel.MEDIUM,
                deny_critical=False,
                approval_required_from=floor,
            )
        ),
        context=RiskContext(agent_id="single-agent", root=workspace),
        allow_shells=config.allow_shells,
        approval_store=approval_store,
    )
    execution_ledger = ExecutionLedger(runtime.db)
    execution_ledger.recover_unknowns()
    sandbox = None
    sandbox_profiles = None
    if config.sandbox_backend == "docker":
        from ai_ecosystem.security.container_sandbox import DockerSandboxProvider
        sandbox = DockerSandboxProvider(workspace, config.sandbox_image, config.sandbox_endpoint or None)
        from ai_ecosystem.security.sandbox import SandboxProfile
        sandbox_profiles = {"terminal": SandboxProfile(name="terminal", fs_root=workspace, max_processes=64, timeout_s=120)}
    runner = ToolRunner(registry, authorizer, bus, sandbox=sandbox, sandbox_profiles=sandbox_profiles, execution_ledger=execution_ledger)
    mcp = MCPManager(registry, runtime.db, workspace, terminal_backend=sandbox)
    saved_settings = runtime.db.query("SELECT value FROM meta WHERE key='model_settings'")
    settings_persisted = bool(saved_settings)
    if settings_persisted:
        router = ModelRouter()
        providers: list[ModelProvider] = []
        model_configured = False
    else:
        router, providers, model_configured = build_router()
    model_state = {"configured": model_configured}
    active_model_settings = (
        providers[0].settings.model_dump()
        if providers and isinstance(providers[0], OllamaModelProvider)
        else OllamaSettings().model_dump()
    )

    model_lock = threading.RLock()
    startup_error = ""
    consent_error = ""

    def chat_permission_error() -> str:
        with model_lock:
            return consent_error

    def get_model_settings() -> dict[str, Any]:
        with model_lock:
            return {
                **active_model_settings,
                "settings_persisted": settings_persisted,
                "groq_credential_configured": groq_credential_configured(),
                "startup_error": startup_error or consent_error,
            }

    def validate_settings(raw_settings: dict[str, Any]) -> OllamaSettings | CompatibleSettings:
        kind = OllamaSettings if raw_settings.get("provider", "ollama") == "ollama" else CompatibleSettings
        settings = kind.model_validate(raw_settings)
        if any(looks_like_secret_value(value) for value in settings.model_dump().values()):
            raise ValueError("Invalid model settings")
        return settings

    def provider_entries(settings):
        factory = CompatibleModelProvider if isinstance(settings, CompatibleSettings) else OllamaModelProvider
        primary = factory(settings)
        if isinstance(primary, CompatibleModelProvider) and any(
            primary.contains_credential(value) for value in (
                settings.endpoint, settings.model, settings.subagent_model,
                settings.review_model, settings.fallback_model,
            ) if value
        ):
            raise ValueError("Invalid model settings")
        local = not isinstance(settings, CompatibleSettings) or local_endpoint(settings.endpoint)
        classes = set(DataClass) if local else {DataClass.PUBLIC, DataClass.INTERNAL}
        if isinstance(settings, CompatibleSettings) and settings.allow_personal:
            classes.add(DataClass.PERSONAL)
        entries = []
        for role, name in (("", settings.model), ("subagent", settings.subagent_model),
                           ("review", settings.review_model), ("fallback", settings.fallback_model)):
            if role and not name:
                continue
            provider = primary
            if role:
                provider = (primary.for_model(name) if isinstance(primary, CompatibleModelProvider)
                            else OllamaModelProvider(settings.model_copy(update={"model": name})))
                provider.provider_id += ":" + role
            entries.append((provider, ProviderProfile(provider_id=provider.provider_id,
                local=local, trusted=not local, data_classes=classes, retains_data=not local,
                trains_on_data=not local)))
        return entries

    def configure_roles(settings) -> None:
        loop_options.context_tokens = max(2048, settings.num_ctx)
        loop_options.output_tokens = max(128, min(settings.num_predict, 4096))
        loop_options.tool_mode = settings.tool_mode
        prefix = settings.provider
        loop_options.provider_id = prefix if providers else None
        for role in ("subagent", "review", "fallback"):
            setattr(loop_options, f"{role}_provider_id", prefix + ":" + role if getattr(settings, role + "_model") else None)

    def apply_settings(settings, entries) -> None:
        nonlocal active_model_settings, startup_error, consent_error
        router.replace(entries)
        providers[:] = [provider for provider, _ in entries]
        active_model_settings = settings.model_dump()
        startup_error = ""
        consent_error = ""
        if (settings.model and isinstance(settings, CompatibleSettings)
                and not entries[0][1].local and not settings.allow_personal):
            destination = "Groq" if settings.provider == "groq" else "this provider"
            consent_error = f"To chat, enable “Allow chat context to be sent to {destination}” in Settings, then save."
        model_state["configured"] = bool(settings.model) and not consent_error
        configure_roles(settings)

    def set_model_settings(raw_settings: dict[str, Any]) -> dict[str, Any]:
        nonlocal settings_persisted
        if_unsaved = raw_settings.get("if_unsaved") is True
        with model_lock:
            if if_unsaved and settings_persisted:
                return dict(active_model_settings)
        settings = validate_settings({key: value for key, value in raw_settings.items() if key != "if_unsaved"})
        if settings.provider == "groq" and not settings.model:
            raise ApiError("malformed_request", "Choose a Groq chat model from the list or enter its model ID.")
        if not settings.model and settings.auto_discover:
            available = (discover_models(settings)["models"] if isinstance(settings, CompatibleSettings)
                         else list_ollama_models(settings.endpoint))
            if available:
                settings.model = available[0]
                settings = validate_settings(settings.model_dump())
        entries = provider_entries(settings)
        with model_lock:
            if if_unsaved and settings_persisted:
                return dict(active_model_settings)
            runtime.db.write("INSERT OR REPLACE INTO meta (key, value) VALUES ('model_settings', ?)",
                             (settings.model_dump_json(),))
            settings_persisted = True
            apply_settings(settings, entries)
            return dict(active_model_settings)

    model_check_lock = threading.Lock()

    def check_model_agent(raw_settings: dict[str, Any]) -> dict[str, Any]:
        """Explicit, synthetic two-case probe; never changes the selected model."""
        from ai_ecosystem.bench.agent_eval import evaluate

        if not model_check_lock.acquire(blocking=False):
            raise ApiError("busy", "An agent readiness check is already running.")
        try:
            return run_model_agent_check(raw_settings, evaluate)
        finally:
            model_check_lock.release()

    def run_model_agent_check(raw_settings, evaluate):
        settings = validate_settings(raw_settings)
        if not settings.model:
            raise ApiError("malformed_request", "Choose a model ID before testing agent readiness.")
        provider, profile = provider_entries(settings)[0]
        report = evaluate(
            settings.model, tool_mode=settings.tool_mode,
            timeout=min(settings.timeout_s, 90), case_names={"clock", "observation"},
            provider_override=provider, provider_profile=profile,
        )
        return {
            "model": settings.model,
            "passed": report["passed"], "total": report["total"],
            "cases": [
                {"name": case["case"], "passed": case["passed"],
                 "tool_calls": case["calls"], "verification": case["verification"]}
                for case in report["cases"]
            ],
            "scope": "Synthetic tool use only; live web, files and task quality were not tested.",
        }
    memories = MemoryStore(SqliteMemoryRepository(runtime.db), bus=bus)
    personalities = PersonalityStore(runtime.db, bus)
    preferences = PreferenceStore(runtime.db, bus)
    personalization = PersonalizationEngine(personalities, preferences, memories, bus)
    from ai_ecosystem.personalization.memory.layers import MemoryLayers
    from ai_ecosystem.personalization.memory.obsidian import ObsidianVault
    def knowledge_guard(text):
        return agent_factory()._safe_text(text) != text
    memory_layers = MemoryLayers(runtime.db, conversations, memories, guard=knowledge_guard)
    obsidian = ObsidianVault(runtime.db, guard=knowledge_guard)
    file_search = LocalFileSearch(runtime.db, guard=knowledge_guard)
    registry.register(file_search.tool(), file_search.search, argument_guard=file_search.guard_arguments)
    skills = SqliteSkillRepository(runtime.db).list()
    awareness: SystemAwarenessManager | None = None
    try:
        awareness = SystemAwarenessManager(LocalSystemProbe(), bus=bus)
    except Exception:
        log.warning("system awareness unavailable")
    tokens: dict[str, CancellationToken] = {}
    tokens_lock = threading.Lock()
    shutdown_token = CancellationToken()
    from ai_ecosystem.agent.orchestrator.checkpoints import WorkspaceCheckpoints
    checkpoints = WorkspaceCheckpoints(runtime, workspace, runner, conversations,
        enabled=config.sandbox_backend == "docker", guard=lambda text: agent_factory()._safe_text(text) != text,
        tokens=tokens, tokens_lock=tokens_lock, shutdown_token=shutdown_token)
    dispatcher = BoundedDispatcher(max_workers=config.max_workers, max_queued=config.max_queued_tasks)

    loop_options = LoopOptions(context_tokens=max(2048, active_model_settings["num_ctx"]))
    if settings_persisted:
        try:
            raw = json.loads(saved_settings[0][0])
            if not isinstance(raw, dict):
                raise ValueError("Invalid saved settings")
            settings = validate_settings(raw)
            try:
                apply_settings(settings, provider_entries(settings))
            except GroqConfigurationError as exc:
                active_model_settings = settings.model_dump()
                startup_error = str(exc)
        except ValueError:
            startup_error = "Could not restore saved model settings. Choose a provider and save it in Settings."
    elif providers and isinstance(providers[0], OllamaModelProvider):
        settings = OllamaSettings.model_validate(active_model_settings)
        apply_settings(settings, provider_entries(settings))
    for tool, handler in conversation_tools(runtime, router, registry, conversations, approval_store, execution_ledger, subagents, loop_options, workspace, memories=memories, parent_runner=runner, memory_layers=memory_layers):
        registry.register(tool, handler, argument_guard=(lambda arguments: None if memory_layers.safe(json.dumps(arguments)) else "Private knowledge arguments withheld") if tool.name in {"agent.remember", "agent.recall"} else None)
    from ai_ecosystem.tools.local.knowledge import knowledge_tools
    for tool, handler in knowledge_tools(runtime, conversations, memory_layers, obsidian):
        registry.register(tool, handler, argument_guard=lambda arguments: None if memory_layers.safe(json.dumps(arguments)) else "Private knowledge arguments withheld")

    def runtime_context(task_id: str) -> str:
        context = runtime.manager.get_context(task_id)
        query = context.goal if context else ""
        profile = personalization.build_context(task_id=task_id, project_id="default", query=query)
        return memory_layers.prompt_context(task_id, query, {
            "personality": profile.personality.model_dump(mode="json"),
            "preferences": profile.preferences.model_dump(mode="json"),
            "scoped_memories": [m.model_dump(mode="json") for m in profile.relevant_memories] if memory_layers.settings()["long_term_enabled"] else [],
        })

    def agent_factory() -> ConversationAgent:
        with model_lock:
            return ConversationAgent(runtime, router, registry, runner, conversations, loop_options,
                                     context_builder=runtime_context, workspace=workspace,
                                     file_search_scopes=file_search.scopes)

    def dispatch(task_id: str) -> None:
        with model_lock:
            dispatched_agent = agent_factory() if model_state["configured"] else None
            unavailable_message = startup_error or consent_error or (
                "Ollama is not configured: start Ollama, install a model, and select it in Raphael Settings"
                if active_model_settings["provider"] == "ollama"
                else "Select a chat model for the saved provider in Raphael Settings."
            )
        if dispatched_agent is None:
            try:
                runtime.manager.transition(task_id, TaskState.FAILED)
                message = unavailable_message
                ctx = runtime.manager.get_context(task_id)
                if ctx is not None:
                    ctx.metadata["agent_result"] = {
                        "task_id": task_id,
                        "status": "FAILED",
                        "summary": message,
                        "reply": "",
                        "step_states": {},
                        "verification_status": "NOT_RUN",
                        "memory_ids": [],
                        "evidence": [],
                        "timings": {},
                        "error": message,
                    }
                    runtime.contexts_repo.save(ctx)
                sid = conversations.session_for(task_id)
                if sid:
                    from ai_ecosystem.intelligence.models.providers import ModelMessage
                    conversations.append(sid, task_id, ModelMessage(role="assistant", content=message))
                    conversations.release(sid, task_id)
                bus.publish(
                    Event(
                        event_type=EventType.TASK_FAILED,
                        task_id=task_id,
                        payload={"error": message},
                    )
                )
            except Exception:
                log.exception("could not fail task %s cleanly", task_id)
            return
        capture_settings = memory_layers.settings()
        capture_preference = capture_settings["long_term_enabled"] and capture_settings["auto_save_personal_preferences"]
        capture_fact = capture_settings["long_term_enabled"] and capture_settings["auto_save_long_term_facts"]
        token = shutdown_token.child()
        with tokens_lock:
            tokens[task_id] = token

        def work() -> None:
            try:
                if (capture_preference or capture_fact) and not token.cancelled:
                    try:
                        memory_layers.capture_long_term(
                            task_id, allow_preferences=capture_preference, allow_facts=capture_fact,
                            privacy_filter=dispatched_agent._safe_text,
                        )
                    except Exception:
                        log.warning("Automatic long-term memory capture failed for task %s", task_id)
                dispatched_agent.run_task(
                    task_id,
                    AgentConfig(workspace=workspace, project_id="default"),
                    cancel_token=token,
                )
            except Exception as exc:
                log.error("dispatch failed for %s: %s", task_id, exc)
            finally:
                checkpoints.finish(task_id)
                with tokens_lock:
                    tokens.pop(task_id, None)

        try:
            dispatcher.submit(task_id, work)
        except Exception:
            with tokens_lock:
                tokens.pop(task_id, None)
            raise

    def on_cancel(task_id: str) -> None:
        with tokens_lock:
            token = tokens.get(task_id)
        if token is not None:
            token.cancel()

    api = RuntimeAPI(
        runtime,
        dispatch=dispatch,
        awareness=awareness,
        models=providers,
        skills=skills,
        event_store=events,
        on_cancel=on_cancel,
        approvals=approval_store,
        model_settings_getter=get_model_settings,
        model_settings_setter=set_model_settings,
        model_agent_checker=check_model_agent,
        ollama_checker=check_ollama,
        mcp=mcp,
        subagents=subagents,
        conversations=conversations,
        context_guard=lambda text: agent_factory()._safe_text(text) != text,
        feedback=RuntimeFeedback(runtime, config.observation_mode, registry),
        checkpoints=checkpoints,
        memory_layers=memory_layers,
        obsidian=obsidian,
        chat_permission_error=chat_permission_error,
        file_search=file_search,
    )
    token = None if no_auth else auth_token
    server = LocalHttpServer(api, host=config.api_host, port=config.api_port, auth_token=token)
    threading.Thread(target=mcp.restore, daemon=True, name="mcp-restore").start()
    agent = agent_factory()
    for task in runtime.manager._tasks.list():  # noqa: SLF001
        if task.state in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
            continue
        ctx = runtime.manager.get_context(task.id)
        if ctx is not None and (ctx.plan is not None or conversations.session_for(task.id)):
            try:
                agent_factory().resume(task.id)
            except Exception:
                log.exception("could not reconcile interrupted task %s", task.id)
        else:
            try:
                runtime.manager.transition(task.id, TaskState.FAILED)
                bus.publish(
                    Event(
                        event_type=EventType.TASK_FAILED,
                        task_id=task.id,
                        payload={
                            "error": "interrupted before a resumable plan was persisted"
                        },
                    )
                )
            except Exception:
                log.exception("could not settle interrupted task %s", task.id)
    return Stack(
        config=config,
        runtime=runtime,
        api=api,
        server=server,
        agent=agent,
        providers=providers,
        model_configured=model_state["configured"],
        workspace=workspace,
        auth_token=token,
        dispatcher=dispatcher,
        mcp=mcp,
        shutdown_token=shutdown_token,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the AI Ecosystem local runtime API")
    parser.add_argument("--db", default=None)
    parser.add_argument("--workspace", default="workspace")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--api-token-file", default=None)
    parser.add_argument("--api-token", default=None)
    parser.add_argument("--no-auth", action="store_true")
    parser.add_argument("--managed-stdin", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    config = AppConfig.from_env()
    if args.db:
        config.db_path = args.db
    if args.host:
        config.api_host = args.host
    if args.port:
        config.api_port = args.port
    if args.no_auth:
        if config.environment != "development":
            parser.error("--no-auth requires AI_ECO_ENVIRONMENT=development")
        if config.api_host not in ("127.0.0.1", "localhost", "::1"):
            parser.error("--no-auth refuses non-loopback binds")
    token_file = args.api_token_file or os.path.join(
        os.path.dirname(os.path.abspath(config.db_path)), "api_credential"
    )
    token = None if args.no_auth else (args.api_token or load_or_create_token(token_file))
    stack = build_stack(config, workspace=args.workspace, auth_token=token, no_auth=args.no_auth)
    stack.server.start()
    log.info(
        "serving %s (db=%s workspace=%s model=%s auth=%s)",
        stack.server.url,
        config.db_path,
        stack.workspace,
        "configured" if stack.model_configured else "NOT CONFIGURED",
        "off" if args.no_auth else "on",
    )
    try:
        if args.managed_stdin:
            # The launcher owns the write end. EOF also covers an unexpected launcher exit.
            while sys.stdin.buffer.read(1):
                pass
        else:
            threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        stack.shutdown_token.cancel()
        stack.server.stop()
        drained = stack.dispatcher is None or stack.dispatcher.shutdown(timeout_s=6.0)
        requests_finished = stack.server.wait_for_requests(timeout_s=2.0)
        drained = drained and requests_finished
        if stack.mcp is not None:
            stack.mcp.close()
        if drained:
            stack.runtime.shutdown()
            log.info("Raphael backend shut down cleanly")
        else:
            log.warning("Shutdown deadline expired with unfinished work; startup reconciliation is required")
    return 0 if drained else 1


if __name__ == "__main__":
    raise SystemExit(main())
