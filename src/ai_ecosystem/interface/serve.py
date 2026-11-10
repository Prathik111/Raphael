"""Production composition root for the local authenticated runtime API."""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import secrets
import threading
from dataclasses import dataclass, field
from typing import Any

from ai_ecosystem.agent.executor.cancellation import CancellationToken
from ai_ecosystem.agent.orchestrator import AgentConfig, SingleAgent
from ai_ecosystem.agent.orchestrator.conversation import ConversationAgent, LoopOptions
from ai_ecosystem.core.persistence.conversations import ConversationStore
from ai_ecosystem.tools.local.agent_tools import conversation_tools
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
from ai_ecosystem.intelligence.models.compatible import CompatibleSettings, CompatibleModelProvider, discover_models, local_endpoint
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


class BoundedDispatcher:
    """Fixed worker pool with bounded intake and cooperative shutdown."""

    def __init__(self, max_workers: int = 2, max_queued: int = 16) -> None:
        import queue

        self._queue: queue.Queue = queue.Queue(maxsize=max(0, max_queued))
        self._stopped = threading.Event()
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

        try:
            self._queue.put_nowait((task_id, fn))
        except queue.Full:
            raise ApiError("queue_full", "agent queue is full; try again later") from None

    def _loop(self) -> None:
        import queue

        while not self._stopped.is_set():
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

    def shutdown(self, timeout_s: float = 10.0) -> None:
        import time

        self._stopped.set()
        deadline = time.monotonic() + min(max(timeout_s, 0.0), 60.0)
        for worker in self._workers:
            worker.join(max(0.0, deadline - time.monotonic()))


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
    router, providers, model_configured = build_router()
    model_state = {"configured": model_configured}
    active_model_settings = (
        providers[0].settings.model_dump()
        if providers and isinstance(providers[0], OllamaModelProvider)
        else OllamaSettings().model_dump()
    )

    model_lock = threading.RLock()

    def get_model_settings() -> dict[str, Any]:
        with model_lock:
            return dict(active_model_settings)

    def provider_entries(settings):
        factory = CompatibleModelProvider if isinstance(settings, CompatibleSettings) else OllamaModelProvider
        local = not isinstance(settings, CompatibleSettings) or local_endpoint(settings.endpoint)
        classes = set(DataClass) if local else {DataClass.PUBLIC, DataClass.INTERNAL}
        if isinstance(settings, CompatibleSettings) and settings.allow_personal:
            classes.add(DataClass.PERSONAL)
        entries = []
        for role, name in (("", settings.model), ("subagent", settings.subagent_model),
                           ("review", settings.review_model), ("fallback", settings.fallback_model)):
            if role and not name:
                continue
            provider = factory(settings.model_copy(update={"model": name}))
            if role:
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

    def set_model_settings(raw_settings: dict[str, Any]) -> dict[str, Any]:
        settings = (CompatibleSettings if raw_settings.get("provider") == "openai-compatible" else OllamaSettings).model_validate(raw_settings)
        if not settings.model and settings.auto_discover:
            available = (discover_models(settings)["models"] if isinstance(settings, CompatibleSettings)
                         else list_ollama_models(settings.endpoint))
            if available:
                settings.model = available[0]
        entries = provider_entries(settings)
        with model_lock:
            router.replace(entries)
            providers[:] = [provider for provider, _ in entries]
            active_model_settings.clear()
            active_model_settings.update(settings.model_dump())
            model_state["configured"] = bool(settings.model)
            configure_roles(settings)
            return dict(active_model_settings)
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
    skills = SqliteSkillRepository(runtime.db).list()
    awareness: SystemAwarenessManager | None = None
    try:
        awareness = SystemAwarenessManager(LocalSystemProbe(), bus=bus)
    except Exception:
        log.warning("system awareness unavailable")
    tokens: dict[str, CancellationToken] = {}
    tokens_lock = threading.Lock()
    from ai_ecosystem.agent.orchestrator.checkpoints import WorkspaceCheckpoints
    checkpoints = WorkspaceCheckpoints(runtime, workspace, runner, conversations,
        enabled=config.sandbox_backend == "docker", guard=lambda text: agent_factory()._safe_text(text) != text,
        tokens=tokens, tokens_lock=tokens_lock)
    dispatcher = BoundedDispatcher(max_workers=config.max_workers, max_queued=config.max_queued_tasks)

    loop_options = LoopOptions(context_tokens=max(2048, get_model_settings()["num_ctx"]))
    initial_settings = OllamaSettings.model_validate(active_model_settings)
    if providers and isinstance(providers[0], OllamaModelProvider):
        initial_entries = provider_entries(initial_settings)
        router.replace(initial_entries)
        providers[:] = [p for p, _ in initial_entries]
        configure_roles(initial_settings)
    for tool, handler in conversation_tools(runtime, router, registry, conversations, approval_store, execution_ledger, subagents, loop_options, workspace, memories=memories, parent_runner=runner, memory_layers=memory_layers):
        registry.register(tool, handler, argument_guard=(lambda arguments: None if memory_layers.safe(json.dumps(arguments)) else "Private knowledge arguments withheld") if tool.name in {"agent.remember", "agent.recall"} else None)
    from ai_ecosystem.tools.local.knowledge import knowledge_tools
    import json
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
            return ConversationAgent(runtime, router, registry, runner, conversations, loop_options, context_builder=runtime_context, workspace=workspace)

    def dispatch(task_id: str) -> None:
        if not model_state["configured"]:
            try:
                runtime.manager.transition(task_id, TaskState.FAILED)
                message = (
                    "Ollama is not configured: start Ollama, install a model, and select it in Raphael Settings"
                )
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
        dispatched_agent = agent_factory()
        capture_settings = memory_layers.settings()
        capture_preference = capture_settings["long_term_enabled"] and capture_settings["auto_save_personal_preferences"]
        capture_fact = capture_settings["long_term_enabled"] and capture_settings["auto_save_long_term_facts"]
        token = CancellationToken()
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
        ollama_checker=check_ollama,
        mcp=mcp,
        subagents=subagents,
        conversations=conversations,
        context_guard=lambda text: agent_factory()._safe_text(text) != text,
        feedback=RuntimeFeedback(runtime, config.observation_mode, registry),
        checkpoints=checkpoints,
        memory_layers=memory_layers,
        obsidian=obsidian,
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
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        stack.server.stop()
        if stack.dispatcher is not None:
            stack.dispatcher.shutdown()
        if stack.mcp is not None:
            stack.mcp.close()
        stack.runtime.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
