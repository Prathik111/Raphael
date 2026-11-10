# Inference, observations and completion

Short-term working notes, approved long-term memory, refreshed context projection
and native read-only Obsidian tools are specified in
[MEMORY_AND_OBSIDIAN.md](MEMORY_AND_OBSIDIAN.md). Retained invoking-turn privacy
guards apply before knowledge output events; memory never grants permissions.

The production conversation runtime separates model invocation (`inference.py`),
context projection (`context.py`), evidence projection (`evidence.py`) and
operator-declared completion checks (`completion.py`). ToolRunner remains the
execution choke point. None of these components authorizes model proposals.

Provider integration now includes native Ollama and configured OpenAI-compatible
Chat Completions. See [PROVIDER_CONFIGURATION.md](PROVIDER_CONFIGURATION.md) for
discovery, explicit remote consent, live output, fallback and checkpoint controls.

## Inference lifecycle and budgets

Schema migration 5 adds content-free inference attempts, durable observation
identities and child-agent scope bindings. An attempt records its stage, request
hash, queue/elapsed time, status and token counters. Prompt/response bodies and raw
provider errors are not copied into this journal. It is diagnostic metadata, not
a complete prompt archive or a replay instruction. `GET /tasks/{id}/inference`
uses the normal HTTP authentication boundary and remains readable during work.

The whole parent/descendant tree shares 64 model requests and 131,072 tokens by
default. Two requests and up to 16,384 tokens (one third for smaller budgets) are
reserved for root synthesis/review; children cannot consume that allowance.
Provider-reported usage is used when present; missing sides are conservatively
estimated. Estimates are not exact tokenizer or billing guarantees, and an
already-running response can exceed its estimate. No new work is admitted after
the budget is exhausted. Undispatched queue reservations are released.

Normal/query/compaction/review/synthesis requests have separate default ceilings
of 120/30/30/30/60 seconds within the turn deadline. Finishing reserves at most
60 seconds or one quarter of the initial remaining time. Synthesis leaves part
of that time for review. Intermediate model timeouts force tool-free finishing;
an unavailable final model still fails honestly. Model inference may continue
after client abandonment; late responses cannot dispatch tools or replace the
durable timeout status. Startup marks interrupted attempts unknown, never replays
them. Local Ollama role providers share one in-process slot per loopback port;
other applications/processes are outside that admission limit.

## Request and context accounting

All model stages budget their complete assembled envelope, including system text,
history, native tools or fallback schema, and output. The initial UTF-8 character
estimate is calibrated conservatively with provider usage. JSON history is
projected before accounting. Output reservations may shrink; executable arguments
are never silently truncated. Compaction preserves complete recent call/result
batches and retains original records. Failed summarization uses a clearly marked,
bounded excerpt/reference fallback rather than retrying indefinitely.

Native tools remain preferred. Compact JSON decoding constrains action/tool names
and citation choices, leaving full argument validation to ToolRunner. Strict
tool-specific generation schemas remain available through `compact_json=False`.
Compact decoding is guidance, not a validation/permission bypass. Invalid or
truncated actions have two repair opportunities by default; none executes.

Canonical argument checks apply the full supported schema to built-ins and MCP
before authorization. Built-in contracts reject unknown fields. Schema structure/depth
and argument structure are bounded; references, regex rules, legacy dependencies
and dialect overrides are rejected to prevent validator network access or unbounded
regex execution. Community servers using those forms need simplified schemas.

Valid concrete search proposals pass directly to final schema/privacy/policy
checks. Meta instructions or unsupported years trigger bounded query repair.
This reduces auxiliary inference; it is not a guarantee of semantic relevance.
Answer review uses bounded excerpts and source references rather than opaque URLs;
final citations still expand only to actual observed URLs.

## Fresh observations

`Tool.observation_only` is host-owned registry metadata. A fresh authorized read
receives a runtime-generated durable identity, distinct from model call IDs.
Unknown/in-flight observations block automatic refresh. Known completed snapshots
can be reused in the same turn; later mutations invalidate local snapshots and
permit a new authorized observation. Mutation claims are atomic across database
connections. External MCP tools retain their usual exact-action replay boundary,
even if their metadata attempts to claim observation status.

## Context, skills and children

`agent.skills` searches/loads active global or current-task registry skills and
bounded workspace `.agents/skills/*/SKILL.md` documents. Loading returns untrusted
guidance; declared tools do not expand permissions or execute workflows.
`agent.recall` searches the current conversation and existing scoped memory.
It does not grant access to arbitrary other conversations.

`agent.delegate` can continue a child using its returned `session_id`. The parent
conversation and agent identity must match, the child must be idle/reconciled,
and its tool scope is intersected with the original persisted ceiling. Children
inherit the parent execution backend and shared inference budget. Direct root
API continuation of children is rejected. Nested delegation remains disabled;
general teams, persistent mailboxes and automatic model selection are not added.

## Completion and learning

`POST /tasks` accepts optional `success_criteria`, for example:

```json
{"goal":"Prepare report", "success_criteria":[
  {"kind":"artifact","path":"report.txt","contains":"expected","min_bytes":1}
]}
```

Only bounded workspace-file criteria are accepted; these cannot launch commands.
Criteria also accept `expected_sha256` and a bounded `json_schema`; unsupported
references/regex/dialects are rejected before persistence or validation.
Detected credentials are rejected before persistence. Windows/Linux checks verify the
opened handle, read at most 1 MB plus a sentinel byte, and compare snapshot
identity/metadata rather than trusting a pre-read size check. A failed/inconclusive
criterion prevents task success. Receipts describe the observed property, not
general semantic correctness or future state. Other platforms without the required
handle primitives fail closed. Model evidence review remains a separate weaker
label and can use the same model by default.

`AI_ECO_OBSERVATION_MODE` controls existing usage learning: `DISABLED` (default),
`SESSION_ONLY`, `LOCAL_PERSISTENCE`, or `LEARNING_ENABLED`. Feedback records names,
outcomes and model stages, never arguments/prompts/results. Enabled learning
generates deduplicated reviewable proposals; it never automatically adopts them
or changes security policy. `GET /learning/feedback` exposes operator status.

## Isolated execution

The process supervisor refuses arbitrary-code tools. Terminal and Git inspection
require `AI_ECO_SANDBOX_BACKEND=docker` plus `AI_ECO_SANDBOX_IMAGE` set to an
already-installed immutable `sha256:...` image ID (or repository digest). The image
must contain the requested executable, including Git when needed. The optional
`AI_ECO_SANDBOX_ENDPOINT` must be a local named pipe/Unix socket. No image pull,
daemon startup, host fallback, remote daemon, inherited Docker credentials,
privileged mode or Docker-socket mount is performed by the runtime.

Containers use an unprivileged user, dropped capabilities, no-new-privileges,
built-in seccomp, no network, read-only root and bounded temporary storage/process/
memory resources. The only host bind is the configured workspace; Git mounts it
read-only because repository configuration can execute programs. Terminal writes
remain confined to the mounted workspace and are not rolled back. Host filesystem
permissions must allow the configured unprivileged container to access that bind.
Cancellation/timeout removes the named container; failed cleanup reports unknown
termination and requires reconciliation. Docker/OS correctness is an external trust
boundary, not proven by mocked CLI tests. Native restricted-token/ACL and native
Linux namespace implementations remain unfinished. Local MCP servers are not
automatically moved into this backend.

For native Linux bind permissions, a nonroot backend's UID/GID is retained inside
the container; Windows or a root backend uses 65534. Cold image inspection/creation
has a thirty-second per-operation ceiling within the original command deadline.
Cleanup retries twice and accepts an explicit absent-object receipt only after
creation was confirmed; unresolved creation/cleanup remains uncertain. Private
operator stdin is capped at 1 MB, thread-scoped and digest-bound to authorization.

Captured container output is capped at 64,000 characters per stream, with an
explicit truncation marker and result flag. A completed process is not evidence
that task-specific completion criteria passed.
