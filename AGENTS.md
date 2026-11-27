# Raphael / AI Ecosystem — Agent Operating Instructions

This file is the entry point for autonomous coding agents working on Raphael.

## Mandatory read order

1. `AGENTS.md` (this file)
2. `docs/AGENT_CONTEXT.md`
3. `docs/ARCHITECTURE.md`
4. `docs/SECURITY_MODEL.md`
5. `docs/EXECUTION_MODEL.md`
6. `docs/CURRENT_STATUS.md`
7. `docs/BUILD_PLAN.md` for historical gate intent and roadmap
8. `docs/THREAT_MODEL.md` before security-sensitive changes
9. Relevant tests before changing a subsystem

Then inspect the actual implementation. **Code and tests are authoritative over stale documentation.** If code and docs disagree, do not silently choose one: reconcile the docs in the same change.

## Project identity

Raphael is the repository/product name. The Python package is currently named `ai_ecosystem`, with project metadata describing it as a personal AI operating layer.

The goal is a persistent, model-independent personal AI system that can understand goals, plan, use controlled tools, execute work, verify external state, recover from failure, retain useful memory, personalize behavior, and eventually operate across desktop/cloud/device nodes.

The immediate engineering priority is the **agent core and trustworthy execution boundary**, not adding more surface features.

## Non-negotiable invariants

- The model proposes; it does not authorize.
- No LLM output may directly invoke an executable tool.
- Tool calls pass schema validation, risk/policy/authorization, then the `ToolRunner` choke point.
- Tool output, research content, files, model output, and memory are untrusted data unless independently verified/promoted.
- Memory is evidence/context, never an authorization source.
- Working memory is conversation-scoped and expires; it is never automatically promoted to long-term facts. Obsidian roots are operator-owned, note content stays untrusted, and importing a note excerpt requires normal exact-action approval.
- Automatic long-term capture requires operator opt-in for the category, long-term memory, and an allowlisted standalone statement from the current root user message. Model output and other untrusted sources cannot use this capture path.
- Personality/preferences never grant permissions.
- Verification determines reality; exit code or model claims are not proof of success.
- An explicit web or configured filename search cannot finish successfully without a current-turn, successful observation from the relevant search tool. A different tool call never satisfies that obligation; retrieval obligations do not authorize execution.
- Authorization and sandboxing are separate boundaries.
- Cancellation must not be represented as successful termination when work may still be running.
- The desktop only stops backends it starts. Managed shutdown signals the private child pipe, cancels active work cooperatively, and preserves durable reconciliation when termination is uncertain.
- Production conversations serialize turns. Tool/descendant uncertainty survives restart and keeps the conversation locked until explicit operator reconciliation; transcript repair alone is not reconciliation.
- Replay protection must survive process restarts and must not rely only on model-controlled IDs.
- Fresh observations require trusted registry metadata, new runtime-owned durable identities and current authorization. Unknown prior observations still require reconciliation. Observation metadata never exempts MCP actions from replay protection.
- Parent and descendant inference share resource budgets; finishing headroom belongs to the root. Budget metadata is not an authorization source.
- Continuing a child must preserve its parent, agent identity and persisted tool ceiling; root chat endpoints must not promote child sessions.
- MCP configuration discovery never authorizes server startup. Dynamic tool names must preserve a stable, registry-owned semantic action identity across reconnects.
- Offering a connected MCP tool schema to the model never authorizes its invocation. Automatic first-round retrieval is limited to strongly related observation-style names; every proposal still passes the normal policy and ToolRunner path.
- Built-in file search uses only operator-selected local directory identities, requires exact-action approval, and returns filenames without reading or executing file contents.
- Bundled terminal MCP executes only exact runtime-signed approvals through ToolRunner and Docker. Workspace permissions and connection provenance are host-owned; isolated server startup must not import workspace code.
- Security failures fail closed.
- Secrets must not enter prompts, memory, skills, logs, events, or model context.
- Desktop Groq key entry uses a write-only native command and Windows Credential Manager. Raw keys stay out of HTTP settings and renderer persistence. The desktop background runs in a separate frame origin.
- Data egress is classification/policy controlled.
- Provider changes are atomic; running turns and descendants retain their model configuration. Remote conversation inference requires explicit destination and personal-context consent.
- Privacy knowledge survives tool revocation for the turn. Live drafts never authorize tools or count as verified final output.
- Checkpoint restore payloads stay off command lines and logs; approved actions bind their private stdin digest and still pass ToolRunner and the configured execution boundary.
- Remote interfaces must not silently downgrade security for convenience.

## Documentation rule

**Every future repository change must update documentation when the change affects architecture, security, behavior, status, tests, interfaces, limitations, or roadmap.** At minimum update `docs/CURRENT_STATUS.md` and the relevant subsystem document. If a new invariant or architectural decision is introduced, update `AGENTS.md` and/or add an ADR.

Do not claim a feature is complete merely because code exists. Record what was implemented, what was tested, what was not tested, and known limitations.

## Safe working procedure

1. Inspect the current branch and commit.
2. Read this documentation set and the relevant implementation/tests.
3. Identify the exact boundary being changed.
4. Preserve existing contracts unless deliberately changing them.
5. Add regression tests for the failure/security property being fixed.
6. Run the narrow tests first, then the broader suite and static checks available in the environment.
7. Re-read the diff for security bypasses, stale docs, and accidental scope expansion.
8. Update documentation in the same change.
9. Report exact verification results; distinguish `passed`, `not run`, and `not available`.

## Current security warning

The hardened branch improves policy, replay, cancellation, memory trust, data classification, transport, and Windows process supervision. It **does not yet constitute a complete OS-level filesystem sandbox for arbitrary terminal commands**. Windows Job Objects control process lifetime/resources, not arbitrary filesystem permissions. Linux namespace/seccomp/cgroup isolation is also not a completed guarantee. Do not describe the current sandbox as a full security boundary for arbitrary untrusted code.

The process provider now refuses arbitrary-code tools. Terminal and Git inspection
require the optional local Docker backend, a pinned installed Linux image and
normal authorization. There is no host fallback. Docker runtime confinement must
be tested against a real engine before claiming environment-specific isolation;
local MCP server startup remains a separate, explicitly enabled account boundary.
