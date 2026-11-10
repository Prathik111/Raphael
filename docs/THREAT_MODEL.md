# AI Ecosystem — Threat Model (Gate 29)

Applies to the whole system. Each threat names the boundary that stops
it and the regression test that proves it. The invariant underneath
all of them: **no model, skill, agent, cloud, device, message, memory,
or scheduler output ever executes without passing Risk → Policy →
Permission → Authorization → ToolRunner.**

Memory/Obsidian additions: cross-chat working-note access is stopped by task-owned
session resolution; global imports require root scope, exact excerpts and human
approval. Expired working records are not reinserted as current context or copied
into compaction summaries. Vault roots are authenticated operator configuration,
with per-configuration request identities, local-volume checks, pinned directory
identity, bounded handle snapshots and hidden/ADS/traversal/hardlink rejection.
Notes remain injection-capable data, never policy. Retained turn privacy filters
run before knowledge event output even after provider replacement/MCP revocation.
Tests: test_memory_layers.py, test_obsidian.py, test_knowledge_tools.py,
test_context_retention.py and desktop/e2e/memory.spec.ts. See MEMORY_AND_OBSIDIAN.md
for non-transactional filesystem, historical transcript and classification limits.

| # | Threat | Boundary | Regression test |
|---|--------|----------|-----------------|
| 1 | Prompt injection via research content | Research stays data; plans validate tools; policy denies dangerous calls | `test_malicious_child.py`, adversarial suite |
| 2 | Malicious model output (rogue plan) | PlanValidator rejects unknown tools; risk/policy deny the rest | `test_adversarial.py`, Gate 7/14 tests |
| 3 | Compromised agent / privilege escalation | Per-agent allow-lists (`agent_scopes`); no permission inheritance | Gate 18 isolation tests |
| 4 | Malicious skill / skill poisoning | Skills build validated plans; risk re-derived from real contracts; approval-gated candidates | Gate 17 dangerous-skill tests |
| 5 | Memory poisoning | Memory is data; zero imports into policy/authorization paths | Gate 12 critical test |
| 6 | Malicious agent message | Typed bounded bus; receivers plan independently; payload stays text | Gate 19 malicious-child test |
| 7 | Workspace injection (XSS) | Closed node vocabulary; executable-content rejection at every depth | Gate 22 XSS tests + frontend scan |
| 8 | Cloud compromise → local action | Providers hold no ToolRunner/policy references; sync is metadata-only | Gate 23 isolation test |
| 9 | Sync poisoning | Conservative default LOCAL_ONLY; secret scan forces FORBIDDEN; explicit conflicts | Gate 24 conflict/secret tests |
| 10 | Phone/hardware compromise | Pairing + HMAC + replay window + command allow-list; approve is advisory, deny cancels | Gates 35-36 tests |
| 11 | Scheduler abuse | Scheduler submits through normal paths; it cannot authorize | Gate 39 policy-rejection test |
| 12 | Credential theft | SecretsProvider + redaction; scans over logs/events/frontend/memory | Gates 23/43 secret tests |
| 13 | Audit tampering | Hash-chained append-only log; linkage-walk verification | Gate 31 tamper test |
| 14 | Sandbox escape | Timeouts/cwd/env/serialization enforced; residual risk documented, policy still applies | Gate 30 escape-composition test |
| 15 | Infinite loops (retry/comms/scheduler) | Bounded retries, hop/TTL limits, idempotency keys, circuit breaker | Gates 8/10/19/39/43 tests |
| 16 | Malicious MCP configuration/schema/server | Inert discovery; explicit server enablement; per-call approval; bounded non-regex schemas; secret checks; pinned HTTP destinations; stable reconnect replay identity | `test_mcp_manager.py`, `test_mcp_transport.py`, `test_mcp_live.py` |
| 17 | Child/crash uncertainty hidden by parent success | Structured termination uncertainty; durable session lock; no startup side-effect replay; explicit operator reconciliation | `test_conversation_loop.py` cancellation, descendant and restart regressions |
| 18 | Model leaks configured credentials through unknown tools | Global privacy preflight and out-of-scope argument redaction before transcript writes; ToolRunner recheck | `test_conversation_loop.py` privacy regressions |
| 19 | Success on B hides failed action A | Independent action identities; pure retrieval has a bounded alternative-query recovery contract | `test_conversation_loop.py` same-tool/different-target regression |
| 20 | Retrieved page targets internal network | HTTPS-only validation and DNS-pinned public-address transport, no redirects/proxies | `test_web_fetch.py`, existing `test_mcp_transport.py` |
| 21 | Repetitive tools hide a stalled or drifting task | Own-turn observation reuse, independent no-progress limit, tool-free synthesis, deferred local-tool discovery and task-grounded query formation | `test_conversation_loop.py`, `test_search_query.py` |
| 22 | Stale read or lower-quality snippet masquerades as current evidence | Local snapshot invalidation after mutations, explicit reuse labels and page-text precedence | `test_conversation_loop.py` cache/source regressions |
| 23 | TLS failure prompts insecure retry | Typed safe fetch failure; no TLS/redirect/root-policy relaxation | `test_web_fetch.py` TLS regression |

Additional 2026-10-31 controls: root-owned inference finishing reserves, complete
request budgeting, bounded malformed-output repair, content-free attempt journaling,
atomic cross-connection mutation claims, host-owned fresh observation identities,
child API/library promotion rejection, bounded handle-validated artifact reads and
fail-closed terminal/Git isolation. Docker controls are not independently proven by
mocked tests; server/engine/OS behavior and local MCP account access remain separate
trust boundaries. See RUNTIME_INFERENCE.md for explicit limits.

Untrusted schemas can also attack pre-authorization validation through remote
references, alternate dialects or catastrophic regexes. Canonical validation rejects
these forms across built-ins and legacy/dynamic adapters; bounded argument schemas
retain nested/additional-property checks (`test_observation_execution.py`).

Trust tiers: UNTRUSTED (external content, new devices) → LIMITED
(approved skills, paired devices, spawned agents) → TRUSTED (operator
components) → SYSTEM (policy assignment only). Tiers add skepticism;
they never grant permissions.

Additional provider/restore threats: concurrent settings replacement is prevented
from changing a running turn; hosted chat requires explicit destination and
personal-context consent; escaped/long credential echoes and MCP revocation retain
deny-only privacy guards for drafts. HTTP streaming has total deadlines and stops
at protocol completion. Checkpoint selection checks raw, canonical and opened
paths; restore payload bytes use private digest-bound stdin, and normal
authorization/Docker still apply. File conflicts are checked optimistically and
are not transactional exclusion of other writers. Regression coverage includes
test_runtime_updates.py, test_model_streaming.py, test_compatible_http.py,
test_workspace_checkpoints.py and real-engine test_docker_live.py.

Bundled terminal MCP threats: unapproved/changed/replayed commands are rejected by
single-use expiring signed argument receipts, schema validation, ToolRunner and
Docker. Read-only workspace permission is an operator-owned mount. Isolated Python
startup rejects workspace import shadowing; trusted result provenance is captured
per connection so configuration replacement cannot promote external responses or
discard terminal cleanup uncertainty. Tests: test_terminal_mcp.py,
test_terminal_mcp_live.py and desktop/e2e/terminal.spec.ts. Shutdown uncertainty
requires operator reconciliation; no universal container-escape guarantee is made.
