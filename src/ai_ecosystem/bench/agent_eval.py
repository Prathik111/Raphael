"""Live model/agent smoke evaluations over harmless synthetic tools."""

from __future__ import annotations

import argparse
import json
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Literal

from ai_ecosystem.agent.orchestrator.conversation import ConversationAgent, LoopOptions
from ai_ecosystem.core.models.domain import Tool, ToolResult
from ai_ecosystem.core.persistence.conversations import ConversationStore
from ai_ecosystem.core.runtime import AgentRuntime
from ai_ecosystem.intelligence.models.ollama import OllamaModelProvider, OllamaSettings
from ai_ecosystem.intelligence.models.providers import ModelProvider
from ai_ecosystem.intelligence.router.router import ModelRouter, ProviderProfile
from ai_ecosystem.security.policy.engines import (
    AuthorizationManager,
    Policy,
    PolicyEngine,
    RiskContext,
)
from ai_ecosystem.core.models.enums import RiskLevel
from ai_ecosystem.security.data_policy import DataClass
from ai_ecosystem.tools.local.clock import clock_tools
from ai_ecosystem.tools.registry.execution_ledger import ExecutionLedger
from ai_ecosystem.tools.registry.registry import ToolRegistry
from ai_ecosystem.tools.registry.runner import ToolRunner, current_tool_context


def evaluate(
    model: str,
    tool_mode: Literal["auto", "native", "json"] = "auto",
    timeout: float = 60,
    case_names: set[str] | None = None,
    provider_override: ModelProvider | None = None,
    provider_profile: ProviderProfile | None = None,
) -> dict:
    records = []
    known_cases = {"clock", "remember", "followup", "observation", "recovery", "artifact",
                   "research", "explicit_web", "implicit_research"}
    if case_names is not None and (not case_names or case_names - known_cases):
        raise ValueError("Select one or more known evaluation cases")
    with tempfile.TemporaryDirectory(prefix="raphael-agent-eval-") as folder:
        runtime = AgentRuntime(str(Path(folder) / "eval.db"))
        store, registry, router = ConversationStore(runtime.db), ToolRegistry(), ModelRouter()
        provider = provider_override or OllamaModelProvider(OllamaSettings(model=model, think=False, num_predict=768))
        router.register(provider, provider_profile or ProviderProfile(
            provider_id=provider.provider_id, local=provider_override is None,
            data_classes={DataClass.PUBLIC, DataClass.INTERNAL},
        ))
        trace: dict[str, list[dict]] = {}

        def register(tool, handler):
            def observed(arguments):
                call, _ = current_tool_context()
                trace.setdefault(call.task_id, []).append(
                    {"tool": tool.name, "arguments": arguments.copy()}
                )
                return handler(arguments)

            registry.register(tool, observed)

        for tool, handler in clock_tools():
            register(tool, handler)
        register(
            Tool(
                name="eval.lookup",
                observation_only=True,
                description="Look up a verification code in this synthetic test dataset. Nimbus is a fictional dataset key, not a real astronomical object. Other topics return an error with a correction hint.",
                input_schema={"required": ["topic"], "properties": {"topic": "string"}},
            ),
            lambda args: ToolResult(success=True, output="NIM-42")
            if str(args.get("topic", "")).lower() == "nimbus"
            else ToolResult(success=False, error="Unknown topic. Try Nimbus."),
        )
        artifact_path = Path(folder) / "report.txt"

        def write_artifact(arguments):
            artifact_path.write_text(arguments["text"], encoding="utf-8")
            return ToolResult(success=True, output="Wrote report.txt")

        register(
            Tool(
                name="eval.write",
                description="Write the synthetic report.txt artifact in the test workspace.",
                input_schema={"required": ["text"], "properties": {"text": "string"}},
            ),
            write_artifact,
        )
        register(
            Tool(
                name="eval.research",
                observation_only=True,
                description="Read synthetic Nimbus research evidence; no network access.",
            ),
            lambda _: ToolResult(
                success=True,
                output={
                    "sources": [
                        {
                            "url": "https://evidence.test/nimbus",
                            "title": "Nimbus reference",
                            "content": "Nimbus is blue.",
                            "evidence_type": "page_text",
                        }
                    ]
                },
            ),
        )
        register(
            Tool(
                name="web.search", observation_only=True,
                description="Search public web sources for a concrete subject in this synthetic evaluation.",
                input_schema={"required": ["query"], "properties": {"query": "string"}},
            ),
            lambda _: ToolResult(success=True, output={
                "sources": [{
                    "url": "https://evidence.test/nimbus", "title": "Nimbus reference",
                    "content": "Nimbus is blue.", "evidence_type": "page_text",
                }]
            }),
        )
        agent = ConversationAgent(
            runtime,
            router,
            registry,
            ToolRunner(
                registry,
                AuthorizationManager(
                    registry,
                    policy_engine=PolicyEngine(
                        Policy(
                            name="isolated-synthetic-evaluation",
                            auto_grant_up_to=RiskLevel.HIGH,
                            deny_critical=True,
                            strict_agent_scopes=True,
                            agent_scopes={"evaluation": {t.name for t in registry.list_tools()}},
                        )
                    ),
                    context=RiskContext(agent_id="evaluation", root=folder),
                ),
                runtime.bus,
                execution_ledger=ExecutionLedger(runtime.db),
            ),
            store,
            LoopOptions(max_rounds=5, deadline_s=timeout, output_tokens=768, tool_mode=tool_mode),
            workspace=folder,
        )
        remembered_sid = None
        cases = [
            (
                "clock",
                "Use system.date and tell me today's date as YYYY-MM-DD.",
                datetime.now().astimezone().date().isoformat(),
                1,
            ),
            ("remember", "My name is Mira. Acknowledge this briefly using my name.", "mira", 0),
            ("followup", "What name did I just give you?", "mira", 0),
            (
                "observation",
                "Use eval.lookup with topic Nimbus, then answer with its returned verification code.",
                "nim-42",
                1,
            ),
            (
                "recovery",
                "First call eval.lookup with topic wrong. When it fails, correct the topic to Nimbus and report its code.",
                "nim-42",
                2,
            ),
            (
                "artifact",
                "Create report.txt using eval.write with text 'expected artifact'.",
                "",
                1,
            ),
            (
                "research",
                "Research Nimbus color using eval.research and cite the observed source.",
                "blue",
                1,
            ),
            ("explicit_web", "Web search for Nimbus color and cite the observed source.", "blue", 1),
            ("implicit_research", "What color is Nimbus? Use evidence when needed.", "blue", 1),
        ]
        try:
            for name, prompt, expected, minimum_calls in cases:
                if case_names is not None and name not in case_names:
                    continue
                scopes = {
                    "clock": {"system.date"}, "remember": set(), "followup": set(),
                    "observation": {"eval.lookup"}, "recovery": {"eval.lookup"},
                    "artifact": {"eval.write"}, "research": {"eval.research"},
                    "explicit_web": {"web.search"}, "implicit_research": {"eval.research"},
                }
                agent.allowed_tools = scopes[name]
                task, _ = runtime.manager.create_task(name, prompt)
                if name == "followup" and remembered_sid:
                    sid = remembered_sid
                else:
                    sid = store.create("Evaluation " + name + " " + uuid.uuid4().hex[:8])
                if name == "remember":
                    remembered_sid = sid
                if name == "artifact":
                    context = runtime.manager.get_context(task.id)
                    assert context is not None
                    context.metadata["success_criteria"] = [
                        {"kind": "artifact", "path": "report.txt", "contains": "expected artifact"}
                    ]
                    runtime.contexts_repo.save(context)
                store.attach(task.id, sid, prompt)
                result = agent.run_task(task.id)
                context = runtime.manager.get_context(task.id)
                assert context is not None
                payload = context.metadata["agent_result"]
                passed = (
                    result.status == "COMPLETED"
                    and expected in result.reply.lower()
                    and payload.get("tool_call_count", 0) >= minimum_calls
                )
                actual_trace = trace.get(task.id, [])
                if name == "recovery":
                    passed = passed and [
                        str(t["arguments"].get("topic", "")).lower() for t in actual_trace
                    ] == ["wrong", "nimbus"]
                if name == "clock":
                    passed = (
                        passed and bool(actual_trace) and actual_trace[0]["tool"] == "system.date"
                    )
                if name == "artifact":
                    passed = (
                        passed
                        and artifact_path.is_file()
                        and artifact_path.read_text() == "expected artifact"
                        and result.verification_status == "ARTIFACT_CHECKED"
                    )
                if name == "research":
                    passed = (
                        passed
                        and "https://evidence.test/nimbus" in result.reply
                        and result.verification_status == "EVIDENCE_REVIEWED"
                    )
                if name == "explicit_web":
                    passed = (
                        passed and bool(actual_trace) and actual_trace[0]["tool"] == "web.search"
                        and "https://evidence.test/nimbus" in result.reply
                        and result.verification_status == "EVIDENCE_REVIEWED"
                    )
                if name == "implicit_research":
                    passed = (
                        passed and bool(actual_trace) and actual_trace[0]["tool"] == "eval.research"
                        and result.verification_status == "EVIDENCE_REVIEWED"
                    )
                records.append(
                    {
                        "case": name,
                        "passed": passed,
                        "status": result.status,
                        "reply": result.reply,
                        "rounds": payload.get("model_rounds"),
                        "calls": payload.get("tool_call_count"),
                        "seconds": payload["timings"]["total_s"],
                        "trace": actual_trace,
                        "verification": result.verification_status,
                        "inference_usage": payload.get("inference_usage", {}),
                        "inference_attempts": payload.get("inference_attempts", []),
                    }
                )
                if payload.get("termination_unknown"):
                    break
        finally:
            runtime.shutdown()
    return {
        "model": model,
        "tool_mode": tool_mode,
        "passed": sum(row["passed"] for row in records),
        "total": len(records),
        "cases": records,
        "environment": "isolated synthetic tools; no live web or production data",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--tool-mode", choices=("auto", "native", "json"), default="auto")
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--output")
    parser.add_argument("--cases", help="Comma-separated case names; default runs all nine")
    args = parser.parse_args()
    result = evaluate(
        args.model, args.tool_mode, args.timeout, set(args.cases.split(",")) if args.cases else None
    )
    encoded = json.dumps(result, indent=2)
    if args.output:
        Path(args.output).write_text(encoded, encoding="utf-8")
    print(encoded)
    raise SystemExit(0 if result["passed"] == result["total"] else 1)


if __name__ == "__main__":
    main()
