"""Isolated desktop visual-check API; no model calls or user runtime data."""

import tempfile
import threading
from pathlib import Path

from ai_ecosystem.core.runtime import AgentRuntime
from ai_ecosystem.interface import RuntimeAPI, LocalHttpServer
from ai_ecosystem.intelligence.models.ollama import OllamaSettings
from ai_ecosystem.tools.mcp.manager import MCPManager
from ai_ecosystem.tools.registry.registry import ToolRegistry
from ai_ecosystem.core.persistence.conversations import ConversationStore
from ai_ecosystem.agent.orchestrator.conversation import ConversationAgent
from ai_ecosystem.intelligence.models.providers import MockModelProvider, ModelResponse
from ai_ecosystem.intelligence.router.router import ModelRouter, ProviderProfile
from ai_ecosystem.tools.registry.runner import ToolRunner, GrantAllAuthorizer


class PreviewAPI(RuntimeAPI):
    def list_tasks(self):
        return [
            {
                "task_id": "preview",
                "title": "Layout preview",
                "state": "COMPLETED",
                "completed": True,
                "created_at": "2026-10-28T10:00:00Z",
            }
        ]

    def get_model_settings(self):
        return OllamaSettings(model="preview").model_dump()

    def update_model_settings(self, settings):
        return OllamaSettings.model_validate(settings).model_dump()

    def check_ollama(self, endpoint="http://127.0.0.1:11434"):
        return {
            "provider": "ollama",
            "endpoint": endpoint,
            "connected": True,
            "models": ["preview"],
        }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="raphael-visual-") as folder:
        runtime = AgentRuntime(str(Path(folder) / "preview.db"))
        registry = ToolRegistry()
        manager = MCPManager(registry, runtime.db, folder)
        store, router = ConversationStore(runtime.db), ModelRouter()
        provider = MockModelProvider(
            "preview",
            handler=lambda request: ModelResponse(
                text="I can see your messages. This conversation now has "
                + str(sum(m.role == "user" and not m.internal for m in request.messages))
                + " user messages."
            ),
        )
        router.register(provider, ProviderProfile(provider_id="preview", local=True))
        agent = ConversationAgent(
            runtime, router, registry, ToolRunner(registry, GrantAllAuthorizer()), store
        )
        api = PreviewAPI(
            runtime,
            mcp=manager,
            conversations=store,
            dispatch=lambda task_id: agent.run_task(task_id),
        )
        server = LocalHttpServer(api).start()
        print(server.url, flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        finally:
            server.stop()
            manager.close()
            runtime.shutdown()
