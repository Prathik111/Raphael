# Conversation runtime

Current [memory and Obsidian](MEMORY_AND_OBSIDIAN.md) integration includes
conversation-scoped working notes, approval-gated long-term statements and selected
note excerpts, authenticated management and refreshed bounded context projection.
Old runtime memory projections are not replayed or copied into compaction summaries.

The desktop production composition in `interface/serve.py` uses
`agent/orchestrator/conversation.py`. It replaces the one-shot JSON plan as the
default chat path. `SingleAgent`, the planner, DAG executor and legacy multi-agent
manager remain available to existing workflow callers; they are not silently
upgraded by this change.

Provider settings now support OpenAI-compatible Chat Completions in addition to
native Ollama. Running turns and descendants retain configuration snapshots.
Automatic/manual discovery, provider consent, ephemeral live drafts and selected
file checkpoints are specified in [PROVIDER_CONFIGURATION.md](PROVIDER_CONFIGURATION.md).

## Reasoning and execution

Each turn reconstructs an ordered transcript, asks the model for the next action,
executes validated proposals through ToolRunner, then feeds observed results back
to the model. Native function calls are preferred. Settings can force one-action
JSON output for models with unreliable native tools. Automatic mode starts with
schema-constrained actions for the evaluated `qwen3.5:0.8b` Ollama model. Explicit
Native mode remains selectable. The prompt describes only exposed tool behavior,
and tool-free JSON requests constrain the action to an answer. In Automatic mode,
native requests switch to JSON once after unsupported or malformed native tooling
or a server HTTP 500. Repeated provider-rejected native tool output also switches
to a fresh JSON action after the bounded native repair attempts. The failed
inference never executes proposals. JSON output
normally uses a compact action grammar. When Auto prefers JSON over native tools
and exposes a single tool, it retains that tool's full schema for generation.
ToolRunner validates arguments in either case. `compact_json=False` also selects
strict generation schemas. Malformed or truncated output receives a bounded
correction, and switching protocols requires a fresh action.
The canonical validator accepts a bounded, reference-free JSON Schema 2020-12
subset for built-ins and MCP tools. References (including local references), regex
keywords, legacy dependencies and dialect overrides fail closed before authorization;
schemas using these forms must be simplified. Nested constraints and closed-object
rules are enforced even when compact generation grammar is used.
Native messages retain call/result identities. JSON-only providers receive tool
observations as explicitly untrusted text.

Limits default to 16 reasoning rounds, 32 proposed tools, 64 shared model requests,
131,072 shared tokens and 900 seconds per turn. Root finishing request/token/time
headroom cannot be consumed by children. Stage limits, bounded repairs, telemetry
and budget limitations are specified in [RUNTIME_INFERENCE.md](RUNTIME_INFERENCE.md).
The last reasoning round is reserved for an answer. Three consecutive errors,
repeated requests or unchanged retrieval results also switch to tool-free
synthesis; another tool proposal then fails without execution. Unknown work
prevents subsequent dispatch in the same batch as well as later rounds. Exactly
two independent delegate proposals may start concurrently; larger batches run
sequentially so queued work cannot start after uncertainty is observed.
Child deadlines cannot exceed the parent. The saved Ollama request timeout also
remains an upper bound. Ollama roles share one in-process slot per loopback port;
waiting and response polling honor cancellation. A local inference server can
continue computing after the client abandons a request, but its late response
cannot start tools. This is not token streaming.

All executable calls still pass schema validation, policy, exact-action approval,
durable replay reservation and ToolRunner. Privacy checks run before transcript
arguments are recorded and again at the execution boundary. Unknown/out-of-scope
calls are recorded with redacted arguments. Production rejects messages containing
detected credentials before creating tasks. Known-pattern scanning and configured
MCP credential guards do not constitute a universal secret detector.

Failed actions remain unresolved by semantic tool/argument identity. A successful
write to another target cannot erase a failed write. Public search/fetch and other
explicitly pure retrieval tools may recover with an alternative query. A model's
success claim cannot override an unresolved action or unknown termination.

Successful built-in read observations can be reused within the same turn with an
explicit cached/not-fresh label. This returns previously authorized evidence and
does not execute another operation or bypass the durable ledger. Explicit trusted
observation tools can reauthorize and allocate fresh durable reads after
invalidation; unknown predecessors still require reconciliation. External MCP
actions receive no such exception. Cached messages
point to the original transcript record instead of duplicating its data; loading
historical sources preserves the original observation timestamp. Research novelty
is tracked by individual URL/content/type so reordering or subsets are not fresh
progress. Repeated failed,
mutating and external MCP operations are not re-executed. Successful non-read work
invalidates earlier local read/verification snapshots; a fresh authorized
observation is required rather than accepting an obsolete snapshot.
Mutating action failures and termination uncertainty remain failures. Optional
search/fetch failures can be superseded only by a supported, evidence-reviewed
answer that accounts for retrieval limitations; errors remain in the transcript.

The default main-agent catalog defers filesystem/git/terminal definitions until
`agent.tools` discovery. This reduces unrelated local exploration, without
authorizing discovered tools or preventing legitimate file tasks. Explicit child
allow-lists remain their scope. Tool-call messages record the calls and observed
results rather than speculative model narration; old tool-planning narration is
excluded from model context. Final answers still render as ordinary chat messages.
Connected MCP tools whose names indicate observation and strongly match the
current task are offered on the first model round. Other MCP tools remain
discoverable through `agent.tools`. Ranking uses bounded name, description and
capability terms; it is not a semantic understanding guarantee. Offering a schema
does not grant a tool call; ToolRunner and exact-action approval remain mandatory.
The tool catalog returns matched tools and category names instead of an arbitrary
first eight on an unhelpful query.

## Durable conversations and recovery

Schema migration 4 adds conversations, ordered messages, task-to-session mappings
and context summaries. Attaching a turn atomically claims an idle conversation,
maps the task and appends the user message. The database lock covers the complete
transaction. Only one turn can run in a conversation; separate conversations can
run through the bounded dispatcher. Existing task prompts/replies are imported
once as separate conversations. No existing result is rewritten as verified.

The authenticated HTTP interface adds:

| Request | Meaning |
| --- | --- |
| `POST /tasks` with `goal`, optional `session_id` | Create a turn in a new or existing conversation |
| `GET /conversations` | Root conversations and their current active task |
| `GET /conversations/{id}/messages` | Ordered complete transcript |
| `POST /conversations/{id}/reconcile` with `confirmed_stopped: true` | Record operator inspection of uncertain work and release the conversation |

The desktop renders every user/assistant message and expandable tool observations,
polls active transcripts, restores conversations, shows observed website domains
and reports active/configured subagents. Polling is message-level (750 ms while
active, 4 seconds while idle); token-by-token generation and push events remain
future work. Transcript reads currently return the whole conversation; pagination
and retention controls remain future work.

Stopping requests cancellation; it does not assert that arbitrary work terminated.
Tool timeout/cancellation and descendant uncertainty set a trusted
`termination_unknown` result flag. The turn fails and its session remains locked
until explicit operator reconciliation. This flag propagates from child to parent
and cannot be cleared by a later successful action. Restart marks interrupted
turns failed, repairs dangling tool-result records with an unknown-outcome
observation and never replays side effects automatically. Conversations with
interrupted tool proposals or uncertain ledger entries remain locked. This is
conservative: even a completed pre-crash proposal may require inspection.
Reconciliation records an attestation, not proof or retroactive success; the
operator must check descendant and remote work too. Legacy API instances created
without a conversation store retain their earlier cancellation contract.

## Context and roles

The context limit uses the smaller of configured and provider-advertised windows.
Every model stage preflights its complete assembled envelope, including system,
history, tools/fallback schema and output. Initial character estimates calibrate
with provider usage. Large observations are excerpted, with original sequence IDs
available to the scoped `agent.history` tool. Old settled history is summarized
without splitting tool-call/result batches; original records remain durable.
Summaries and recalled personalization/memory remain untrusted context. Very
large individual batches or oversized tool catalogs can exhaust the context
budget and fail rather than truncate executable arguments.

Research observations are projected as complete compact JSON: up to five sources
per result, bounded title/excerpt text, evidence types and short source handles.
Long opaque index URLs remain in the full transcript instead of consuming model
context. `[source:ID]` citations expand only to observed URLs; invented handles
are rejected. A readable `source:ID` passed to web.fetch resolves within the same
conversation, then passes privacy/schema/policy/exact-action approval as its actual
URL. References confer no permission and cannot make an index headline readable.
Evidence review prioritizes the sources actually cited. Full observations and
additional sources remain accessible through transcript record IDs/agent.history.
JSON-mode generation selects a primary and optional secondary citation through
scalar observed-ID enums; the runtime adds actual source links. Legacy citation
lists are still accepted with a combined maximum of five unique references.
This avoids asking small models to reproduce
opaque URLs. Citation repairs stop after two failures and use brief corrections,
not repeated source payloads. Schema choices are bounded to recent references;
all references still resolve against the same sanitized conversation evidence.
Citation membership/cardinality and duplicate rendering are enforced by the runtime;
the generation grammar omits the uniqueness constraint that stalled a local-model
formatting probe. Reused evidence retains its original observation timestamp.
The system/task prefix stays stable across rounds; current date/time and round
metadata are supplied after conversation history to permit provider prefix reuse.
This is not a guarantee of model latency or successful completion.

Settings supports separate local Ollama models for subagents and evidence review;
blank means the main model. Routing pins each request to its selected provider,
so a failed main model does not silently become a role model. Hosted model
configuration and monetary billing budgets remain future work. Shared request/token
budgets are implemented as described in RUNTIME_INFERENCE.

## Research, verification and subagents

The model decides which information is missing and can iteratively search, fetch,
revise queries and synthesize an answer. Queries are actual subjects/search terms.
Valid concrete proposals proceed directly to final validation/authorization. Meta
instructions or unsupported dates trigger bounded typed query repair using the
original task and observed titles. Privacy is checked before repair, and final
arguments pass privacy/schema/policy/exact-action approval before execution. Repair
has at most two model calls and grants no permission. This reduces auxiliary work;
it is not a general semantic-relevance guarantee for weak models.
`web.search` retains the existing bounded DuckDuckGo/Google News adapters.
It preserves the proposed search terms (including quotes and short names), unwraps
DuckDuckGo tracking links without following them, rejects unsafe/malformed result
URLs and ends snippets at their actual HTML boundaries. Sources distinguish
`search_snippet`, `news_headline` and fetched `page_text`; headline references
include publisher URLs and a false fetchability flag. A Google News index URL is
real evidence of a headline, not a placeholder or article body; fetching one
returns a bounded explanatory failure without a network request. Fetched page text
cannot be overwritten by a repeated older snippet for the same URL.
`web.fetch` reads bounded public HTTPS HTML/plain text through DNS-pinned transport,
rejecting private addresses, redirects, credentials, nonstandard ports and bodies
over 1 MB. It exposes at most 24,000 text characters. Sites requiring JavaScript,
logins, redirects or paywall access may fail; Google News redirect links often
need an alternative direct source. Search quality still depends on the provider
and model. Network actions remain approval-gated.
Fetch failures now distinguish TLS certificate verification and HTTP access/status
errors from generic availability failures. TLS checks, public-address confinement,
proxy disabling and redirect rejection remain enforced. An expired certificate
does not trigger an insecure retry or unrelated filesystem exploration.

Answers after source retrieval in the current turn must cite observed URLs and
pass a bounded model review against source excerpts. The same sanitized
conversation-scoped evidence set drives citation choices, source-handle expansion,
raw-link validation and review. Historical observations carry timestamps and
previous-turn markers; they do not prove current facts. Follow-ups with historical
evidence are reviewed too, and cannot introduce unobserved raw citation URLs merely
because no new fetch occurred. Direct answers without research evidence do not
automatically receive a source review.
Review receives the original user task, current date, evidence types and observed
errors, and rejects unsupported premises such as invented listings, share prices,
dates or filings. The original task is also restated in each decision round.
`EVIDENCE_REVIEWED` means that check passed, not independently
proven facts. `agent.verify` independently checks a confined workspace file's
existence/nonempty content and optional expected text using the existing verifier
and persists a receipt. Results distinguish `ARTIFACT_CHECKED`,
`EVIDENCE_REVIEWED`, `EXECUTION_ONLY` and `NOT_APPLICABLE`; none is automatically
promoted to universal `PASSED`. General semantic outcome verification, browser
state checks and artifact-specific test execution are not implemented here.

`agent.tools` discovers tool schemas, including enabled MCP tools, and admits them
on the next model round. The connected community Filesystem preset's filename
search and allowed-directory listing are also offered on the first round of an
explicit root file lookup. Both follow the normal exact-action approval path.
Explicit root filename lookups can use the built-in `filesystem.search` tool
with folder IDs from **Settings → File search**. It requires exact-action approval
and returns observed paths, labeled spelling suggestions, and a partial-search
indicator. It needs no MCP server and never reads or executes file contents.
For a request such as `find seb file in my pc`, the model chooses the search
query and tool, receives the observation, and decides whether to refine the
search or answer. An explicit folder name limits the available built-in scopes.
If a model answers before using an available search tool, the runtime gives it
one chance to correct the omission, then fails the turn explicitly.
This requires a successful, current-turn file-search observation. An unrelated
tool call or a failed/denied search does not satisfy the requirement. The same
bounded repair/failure rule applies to explicit web-search requests, which need
a successful `web.search` observation. For other requests, the model still
decides whether web research is useful. These narrow retrieval checks do not
verify the general meaning or completeness of an answer.
Explicit host-folder lookups without an eligible built-in scope or connected
MCP receive setup instructions before inference.
MCP configuration discovery and community presets remain
inert until the operator enables the server. Every tool retains its independent
authorization and replay identity.

`agent.delegate` now runs a real independent model/observation loop in a child
session. The default researcher and workspace analyst have separate read/research
and confined-workspace allow-lists, their own
strict authorizer, the shared approval store and the shared durable ledger. It
cannot recursively delegate or acquire tools outside its scope. The parent must
provide necessary context explicitly; the child does not inherit the parent's
full transcript. Independent delegate batches can run two children concurrently;
ordinary tools run sequentially. Child reasoning is limited to eight rounds.
Dynamic team creation, persistent mailboxes and broad specialist catalogs are
not part of this implementation.

Children can be continued through `agent.delegate` using their session ID, with
the same parent/agent identity and original tool ceiling. Busy/uncertain sessions
cannot attach; root API/library paths cannot promote them. Children inherit the
parent isolation backend and shared inference budget. `agent.skills` loads active
scoped guidance without executing it; `agent.recall` retrieves conversation/scoped
memory. Optional operator artifact criteria independently gate completion. Opt-in
usage learning creates reviewable hints without adopting them automatically.

## Evaluation

`python -m ai_ecosystem.bench.agent_eval --model MODEL --tool-mode json`
uses a temporary database, real routing/authorization/ledger, the local clock and
a harmless lookup, isolated artifact write and synthetic research fixture. Nine
cases check actual tool feedback, follow-up memory, exact recovery sequence, file
properties, explicit web-search omission, implicit research selection and observed
citations. Only remember/follow-up share a session.
Reports include tool traces and inference stages/usage; failed cases give a nonzero
CLI exit status. It makes live local model requests, not live web requests or privileged
tool calls. `--output report.json` saves case-level replies and round/call/timing
metrics. Deterministic loop, boundary and API regressions are in
`tests/unit/test_conversation_loop.py`; fetch regressions are in
`tests/unit/test_web_fetch.py`. See CURRENT_STATUS for exact executed results.
