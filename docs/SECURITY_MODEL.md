# Security Model — Hardened Branch

## Security objective

Raphael must remain safe even when the model, tool output, files, research content, memory, or subagent is malicious or compromised. Security therefore cannot depend on the model behaving correctly.

## Authorization pipeline

```text
Model proposal
 -> typed plan/tool call
 -> capability analysis
 -> risk engine
 -> policy engine
 -> authorization
 -> explicit approval when required
 -> durable action identity
 -> ToolRunner
 -> sandbox/worker controls
 -> actual tool
 -> observed result
 -> independent verification
 -> audit
```

No stage may be skipped for convenience.

The built-in terminal MCP additionally requires an exact, expiring single-use
runtime-signed receipt on the owned stdio channel. It repeats validation and
ToolRunner authorization before Docker execution, uses isolated Python startup,
and preserves connection-owned result trust after configuration replacement.
Workspace read-only/write permissions are host-owned mounts; enabling never grants
blanket command execution. See [TERMINAL_MCP.md](TERMINAL_MCP.md).

The 2026-10-31 boundaries are specified in [RUNTIME_INFERENCE.md](RUNTIME_INFERENCE.md).
Inference journals contain hashes/counters/status, not prompt or response copies.
Fresh reads require host-owned observation metadata and new authorization, while
MCP/mutations retain replay reservation. Child scope ceilings also apply at root
entry points. Operator criteria cannot launch commands. Bounded file snapshots
compare two reads from the same validated handle alongside metadata and path
checks. This detects changes between reads even when a same-size rewrite restores
the modification time. It does not lock files against concurrent writers. Process supervision
now refuses arbitrary-code tools; terminal/Git require explicit local container
isolation. A real engine test remains necessary before any OS-confinement claim.

Canonical built-in and MCP argument validation enforces nested constraints and
closed objects before authorization. The supported schema subset rejects references,
regex rules, legacy dependencies and dialect overrides; property names are distinct
from schema keywords. Unsupported schemas fail closed instead of fetching a remote
reference or running an unbounded regular expression in the authorization path.

Production chat uses an iterative conversation loop rather than requiring a full
plan, but retains the same tool boundary. Tool arguments are privacy-checked
before transcript persistence; unknown/out-of-scope calls are redacted. Configured
MCP credential guards apply across proposed tool names, not only MCP calls.
ToolResult carries trusted termination uncertainty, including child results;
unknown work locks the conversation until explicit operator inspection. Restart
does not replay pending actions. Public page fetching pins validated public DNS
destinations, disables redirects/proxies and bounds content. These controls do not
create an OS sandbox or guarantee detection of all private data. See
[CONVERSATION_RUNTIME.md](CONVERSATION_RUNTIME.md) for the complete limits.

The desktop shutdown signal uses the stdin pipe inherited by its managed
backend. The launcher retains that process handle for bounded cleanup. The
local HTTP API has no shutdown route. A backend already listening on the
local port is reused only after authentication and remains independent of
the desktop's lifecycle.

Turn-local read reuse never re-executes an action or reuses an authorization to
start new work. Current scope/privacy checks precede reuse; local observations are
invalidated after later non-read work. Uncertain results prevent subsequent calls
in the same sequential batch. Query formulation occurs before final tool approval
and after privacy preflight; approvals bind the formed arguments. Public fetch TLS
failures remain closed and are reported separately from redirect/access failures.

## Capability risk

Risk is derived from what an operation can do, its arguments/target/scope and policy context. Do not reduce risk to a string match on the tool name or command text. New capabilities must receive an explicit risk treatment.

Critical actions must be approval-gated according to policy. A policy that both requires approval and unconditionally denies the same class is contradictory; implementation must make the intended decision explicit.

In the local production composition, network capabilities raise a tool to HIGH
risk. HIGH and CRITICAL actions enter the durable human approval queue for the
exact tool and arguments. Delegated agents use their own tool scopes and the
same approval store; approving delegation does not approve the child's tools.
Plain `agent.respond` text is output data, so path traversal and shell token
scans do not apply to its `text` field. This exception is tied to the registered
reply-only tool contract; it does not exempt terminal, filesystem, or network
tool arguments from risk assessment.

## Trust boundaries

### Model boundary
Assume model output is attacker-controlled. Prompt instructions do not constitute permission.

### Tool/MCP boundary
FastMCP or another tool protocol cannot bypass Raphael's registry, policy, authorization, runner, audit and verification layers.

MCP discovery is inert. Explicit operator enablement permits a server process or
connection; it is not model-generated authorization. Every discovered tool requires
per-action approval, ignores server risk hints, and passes bounded schema validation
and ToolRunner. Dynamic reconnect names retain stable registry-owned replay identity.
HTTP sockets use the validated literal IP while preserving TLS identity, and reject
redirects, proxy inheritance, and origin changes. Secret/environment-value checks
apply to metadata, argument egress and returned output. See `MCP.md`; local MCP
servers run with account access and are not a completed OS sandbox boundary.

Built-in filename search is separately configured by the operator. It binds
each allowed local folder to its directory identity and uses opaque scope IDs
in exact-action approvals. It skips hidden entries, links, Windows reparse
points and other volumes. It enumerates filenames only. The search is bounded,
and its results pass the existing credential and model-context egress checks.

### Memory boundary

The operator may enable automatic capture of allowlisted standalone preferences
and technical facts independently.
The runtime checks the current root user's message and credential guards before
writing an unverified record. It applies deterministic rules to admitted turns.
Model output, child turns, working notes, and vault content cannot use this path.
Other proposed long-term writes retain normal exact-action approval.

Working notes have host-derived conversation scope and bounded expiry. They cannot
be promoted automatically to global facts. User quotes outside the allowlist and
selected Obsidian note excerpts need normal approval before long-term storage.
Those records remain unverified.
Native vault access is read-only, root/configuration identity bound, handle-checked
and hidden/configuration/hardlink restricted. Retained invoking-turn privacy guards
apply before knowledge output events and survive provider/MCP changes. Runtime
memory projections refresh each turn and are excluded from compaction summaries;
forgetting does not erase historical chat/summary data. See MEMORY_AND_OBSIDIAN.md.
Memory can be poisoned. A `verified` field supplied by the memory producer is not an authoritative verification receipt. Promotion requires independent verification/receipt semantics.

### Data boundary
Data classes are centralized. Sensitive/secret information must not be sent to a model/provider or remote worker unless the applicable egress policy explicitly permits it.

### Desktop model configuration
Provider settings and model discovery use the authenticated runtime API. Native
Ollama remains loopback-only. OpenAI-compatible providers accept loopback HTTP or
HTTPS; hosted requests require explicit destination consent, and hosted conversation
generation conservatively requires personal-context consent. The chat API checks
that consent before accepting a new turn for a configured hosted model. Routing
and provider transport continue to enforce the classification. Provider profiles do
not admit explicitly SENSITIVE/SECRET requests remotely. Classification and
credential detection are defensive; arbitrary unstructured sensitive content is not
universally recognized. Compatible transport pins DNS, verifies TLS, disables
redirects/proxies and enforces total deadlines. Schema property names are treated
as metadata. Schema literals, tool arguments and configured credentials remain
subject to the egress checks. The Windows Groq field sends the
key to a write-only command in the main application window. Windows Credential
Manager keeps it for the current user on this computer. Model settings and
renderer storage carry references only. The background frame uses a separate
origin to isolate its scripts from the key field. The backend reads the saved
Groq key or falls back to a named environment variable. Other compatible keys
come from named backend environment variables. The authenticated settings API
returns only whether a Groq credential is available. Validated provider settings
and consent persist in the local runtime database. When a saved Groq credential
is unavailable at startup, the selected configuration stays visible and
inference stays disabled until it is usable. Provider updates and snapshots
preserve authorization. See PROVIDER_CONFIGURATION.md for exact limitations.

Live drafts retain deny-only credential guards after MCP revocation and buffer
recognized encoded credential lengths. Tool arguments remain buffered until full
validation. Missing privacy bounds suppress drafts, and abandoned callbacks cannot
publish. Drafts are ephemeral and unverified. Checkpoint restores use private stdin
bound to the exact approved action digest, normal ToolRunner policy and Docker;
they do not add a host write/execute bypass or a full transaction over other writers.

### Remote boundary
Remote APIs and nodes must use authenticated, appropriately secure transport. A remote bind must not silently fall back to plaintext HTTP.

## Secrets

Secrets are treated differently from ordinary data. Detection/sanitization is defensive, not a proof that no secret exists. Do not log, persist, embed in prompts, or route secrets merely because a sanitizer failed to recognize them.

## Sandbox

### What is implemented

The hardened Windows path supervises worker processes with Job Objects before untrusted handler execution, constrains resources, cleans up descendants, minimizes the worker environment, restricts supported filesystem/git tools to an allowed root, and makes terminal networking deny-by-default.

### What is NOT implemented

A Job Object is primarily a process/resource/lifetime mechanism. It does **not** by itself prevent a same-user process from opening arbitrary filesystem paths. Therefore arbitrary terminal/code execution is not yet a complete OS-level filesystem sandbox.

Likewise, Linux namespace/seccomp/cgroup isolation is not yet a completed production guarantee. Do not claim cross-platform arbitrary-code isolation until it is implemented and tested.

## Replay and idempotency

The semantic action identity is based on the task/tool/arguments rather than trusting a model-generated call ID. Durable reservation is required so process restart does not erase the replay boundary. Unknown/in-flight work must be reconciled rather than blindly repeated.

## Cancellation and timeout

Cancellation is a request, not magic process termination. For in-process Python threads, the runtime cannot safely kill an already-running thread. A timed-out/cancelled action must therefore not be reported as safely terminated unless the underlying execution boundary can establish termination.

## Audit

Security-relevant actions are recorded in an append-only/hash-chained audit mechanism. Audit evidence should allow reconstruction of actor, action, policy/risk decision, authorization/approval, execution outcome and verification status.

## Required security tests for changes

At minimum consider:

- prompt/tool injection
- path traversal and absolute-path escape
- command injection
- unauthorized capability use
- critical-policy contradictions
- replay after restart
- cancellation while side effects are active
- memory poisoning / fake verification
- secret leakage through logs/prompts/results
- prohibited data egress
- remote plaintext transport
- compromised subagent behavior
- sandbox escape attempts

## Security completion standard

A security fix is not complete because a unit test passes. For security boundaries, verify the actual external property where practical and document environment-specific limitations. Never convert a simulation or mock result into a claim of real OS/cloud security.
