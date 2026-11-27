## Update - 2026-11-13 - Agent reliability and honest results

The production loop now requires an observed successful `web.search` for an
explicit web-search request and an observed successful filename-search tool for
an explicit lookup with a configured built-in folder or connected Filesystem MCP.
An unrelated tool call, a denied search and a model claim do not meet this
requirement. The model gets one bounded repair opportunity when a suitable tool
was offered; otherwise the turn fails with a clear limitation. Requests that do
not explicitly demand web search still leave the research decision to the model.

Connected MCP observation-style tools with strong task relevance can be offered
on the first round. Registry-owned ranking also backs `agent.tools`; name-based
write/execute tools remain deferred. Exposure never grants permission or bypasses
ToolRunner. Automatic tool mode can switch from repeatedly rejected native tool
output to a fresh JSON action. The production status endpoint now reads the
actual subagent registry, and a confined workspace analyst joins the researcher
as a default specialist.

Settings now offers **Test agent** for the chosen model. Its authenticated,
operator-triggered check runs two synthetic date/lookup cases in a temporary
runtime and reports a score without changing saved settings. The desktop shows
the recorded verification level for a completed answer and identifies source
review as model assessment. The local evaluation suite has
nine synthetic cases, including explicit web search and model-selected implicit
research; these are narrow smoke checks, not proof of general task competence.

Validation: the full Python suite passed with 1,041 passes and 11 skips using a
normal temporary folder. Ruff and mypy passed. The desktop production build
passed, and all 11 Edge end-to-end tests passed when run serially. A first
Python run used a hidden temporary folder inside the checkout and produced
eight environment or expectation failures; those were resolved before the
passing full run. No live Groq or Ollama agent check was run. General semantic
verification, browser interaction and broader specialist orchestration remain
unimplemented.

---

## Update - 2026-11-13 - Model-selected filename search

The reported SEB lookup completed with zero tool calls. The desktop profile
had a connected Filesystem MCP and an empty built-in folder list. Downloads
was saved in the built-in list. The model now selects the filename query and
search tool and interprets its observation. If it answers a file request with
an available search tool before using that tool, the runtime gives one repair
opportunity. Repeating an unsupported answer fails the turn explicitly.
Search still requires exact-action approval and ToolRunner. Requests spanning
the PC cover only configured folders.
The 68 focused file-search and conversation tests passed, including approved
search, denied search, and a model that repeatedly ignores the offered tool.
The full Python suite passed with 1,031 passes and 11 skips.
No live Groq request was run for this change.

---

## Update - 2026-11-13 - Built-in filename search

Raphael can search filenames under operator-selected local directories from
**Settings → File search** without connecting an MCP server. Exact-action
approval binds the current folder identity, filename fragment and optional
extension. Results contain paths and separately labeled spelling suggestions.
The tool searches at most 10,000 entries to a depth of 16 and reports partial
results when it reaches its bounds. It skips hidden entries, links, reparse
points, hardlinks and other volumes. It does not open or execute file contents.

All 11 desktop browser tests and 78 focused Python tests passed. The existing
managed-backend test timed out at its 15-second readiness limit. An isolated
check reached the authenticated file-search settings route in 28.8 seconds
and confirmed clean shutdown. The rebuilt Windows executable was staged and
checked against its linked output. The chat test used a synthetic filename
and a simulated model with the normal approval and ToolRunner path.

---

## Update - 2026-11-12 - Save and review Filesystem folders

The affected profile had no persisted Filesystem configuration. The model
settings save could close the dialog while the separate Filesystem form still
held an unsaved draft. The model save is now labelled **Save model settings**.
**Save Filesystem folders** persists the disabled configuration and moves
focus to the existing connection review. The server starts only after
explicit enablement, and individual tool calls still require approval.

The production frontend build, all 10 desktop browser tests, and 103 focused
Python tests passed. The official Filesystem package exposed 16 tools over
Windows stdio and found a synthetic filename in a temporary allowed folder.
The live desktop profile was verified with the saved entry disabled, pending
operator review. The new Windows executable was linked and staged at the
release path, with a hash check against the linked output. The open desktop
still used the previous executable, so native UI verification requires a restart.

---

## Update - 2026-11-12 - Explain missing file-search access before inference

The reported file lookup had no configured MCP servers and no tool execution.
For explicit host-folder searches outside the workspace, Raphael now shows
Filesystem setup instructions when no MCP tools are connected. The turn
records the missing access as a failure without sending a model request.
An unscoped file lookup can also show those instructions if tool proposals are
rejected through the repair budget and no tool has started. Compatible-provider
responses that name an unoffered function use bounded repair in the same tool
mode. Rejection messages are redacted.

The 105 focused provider, conversation, and serving tests passed, including the
approval path with a simulated Filesystem MCP. The full Python suite passed
with 1,025 passed and 11 skipped. No real Filesystem server was enabled in the
desktop profile for this verification.

---

## Update - 2026-11-12 - Groq GPT-OSS tool requests

Groq returned HTTP 400 with `tool_use_failed` when GPT-OSS 20B generated a
function call during a JSON-action turn. Automatic mode now uses native
functions for GPT-OSS 20B and 120B with parallel calls disabled. Compatible
providers get valid function names on the wire. Returned names must match a
function offered for the request and map back to the runtime's canonical tool.

The runtime retries known provider-generated output rejections within the
existing repair budget and uses fixed, redacted messages. Schema property
names are treated as metadata for data classification. Actual tool arguments
and schema examples remain subject to egress checks.

Live Groq checks used synthetic inputs. The full application-shaped turn
completed after approval of a simulated Filesystem MCP search and reported the
fixture's observed path.

All 94 focused provider, conversation and inference tests passed. The full
suite reported 1,015 passes, 11 skips and one failure from a loopback fixture
that returned an unoffered tool name. The updated fixture passed separately
using an advertised wire name and checking the canonical result.

---

## Update - 2026-11-12 - Filesystem MCP setup and file lookups

The community Filesystem preset has an **Allowed folders** field for multiple
absolute paths. Saving leaves the server disabled. Enabling requires explicit
review, and every call still requires exact-action approval. On Windows the
launcher invokes npm's npx JavaScript entry point with Node, preserving folder
paths as separate arguments.

Connected search and allowed-directory tools are visible on the first round
of explicit root file lookups. Other tools stay available through the normal
tool catalog. The server searches within the configured folders, including
subfolders when requested by the search pattern.

The full Python suite passed 1,005 tests with 11 skips, and all 10 desktop
browser tests passed. An isolated run of the rebuilt `Raphael.exe` verified
the folder requirement, disabled save, and native shutdown. The installed
Windows npm entry point was checked without downloading a package. The
lookup and approval regression used a simulated Filesystem server. The
community package itself was not launched.

---

## Update - 2026-11-12 - Explain the Groq chat consent requirement

When Groq or another hosted compatible provider has a selected model and
chat-context permission is off, the chat view shows the required setting.
The task API refuses new chat turns before creating a task. Discovery still
uses the separate connection permission, and the selected model remains saved.
Settings places the explicit chat-context switch below Model ID.

Focused tests cover refusal before task creation, provider settings restored
with chat permission off, and successful chat after permission is granted.
The full Python suite passed 1,002 tests with 11 skips. All 73 focused backend
tests and 9 desktop browser tests passed. The desktop tests use a simulated
Groq provider.
The rebuilt `Raphael.exe` restored a saved Groq model in an isolated Windows
profile and returned HTTP 403 for a chat request with permission off. The test
confirmed that no task was created and the app closed normally. Live Groq
inference was not tested.

---

## Update - 2026-11-12 - Groq discovery and desktop shutdown

The Groq model list explains when connection permission is missing. The switch
and Refresh control are next to the dropdown. Automatic discovery loads the
list after consent. Refresh also works with automatic discovery off.

The desktop release and installer use `Raphael.exe`. Closing the window
starts shutdown of its managed backend in the background. The backend requests
cancellation, drains accepted work and closes its database when cleanup
finishes. An externally started backend retains its own lifecycle.

The 9 browser tests, 69 focused Python tests and 4 launcher tests passed.
Groq discovery was tested with a simulated catalog. The full Python run had
1,001 passes, 11 skips and an MCP stdio timeout. The timed-out test passed
on a separate run.

The final Windows build leaves only `Raphael.exe` in the release directory.
A native close test with temporary app data exited in 1.69 seconds. The
backend released its port and closed the database cleanly. Installer creation
and live Groq authentication were not run.

---

## Update - 2026-11-12 - Keep provider edits when reopening Settings

Closing Settings keeps the provider, model and connection choices available for
editing in the current app session. **Discard changes** restores the saved
configuration. **Save settings** applies the new provider to chat and persists
the selection. Discovery errors in Settings now follow the provider being
edited. The chat view reports errors for the active provider.

All nine desktop browser tests passed. The new regression reproduced the
reset before the fix and now verifies that Groq and its model survive closing
and reopening Settings while the active Ollama endpoint is offline.
All 60 focused backend and desktop API tests passed. The Windows release
build produced `ai-ecosystem-desktop.exe`. Native launch was not tested
because the running copy still owned the backend port.

---

## Update - 2026-11-12 - Restore the saved provider at startup

The runtime database now stores the last provider saved in Model Settings,
including its model IDs, generation options and connection consent. On startup
the backend restores that configuration before the desktop enables chat. The
desktop imports older saved browser settings once when the backend has no saved
selection.

Settings shows whether the backend can read a Groq key. The key stays in Windows
Credential Manager and the input opens blank. If the saved Groq configuration
cannot load its key, the provider and model remain selected and the app prompts
for the key before allowing chat.

The full Python suite passed 1,000 tests with 11 skips. The 60 focused backend
tests and lint checks passed after the final API compatibility change, and all
eight browser tests passed. The restart tests use fixture credentials and cover
an unavailable key and empty or stale browser storage.

The new Windows build was published as `Raphael.exe`. The running copy held
the original executable and backend port, so a native relaunch was not tested.
A presence-only check confirmed the current Windows account still has its
Groq entry. Live Groq authentication was not tested.

---

## Update - 2026-11-11 - Automatic Groq model selection list

Model Settings displays automatically discovered Groq IDs in a dedicated dropdown.
Raphael loads the list when Settings opens or the Groq key changes, provided
automatic discovery and connection consent are enabled. The dropdown writes the
selected ID to Model ID. A manually entered ID survives refresh and restart.

All seven desktop browser tests and 35 focused backend tests passed. The Groq
tests use simulated catalog responses and check the automatic retry after saving
a key, selecting a listed ID, and preserving a manual ID across refresh and reload.
The rebuilt Windows executable also loaded and selected a model from a simulated
catalog in an isolated profile. The two release executable filenames have matching
hashes. Live Groq verification was unavailable in the current Ollama profile.

---

## Update - 2026-11-11 - Groq key entry in Windows Settings

The Groq provider has a masked key field in Model Settings. Saving uses a
write-only native command and Windows Credential Manager. The field clears
after saving, and model settings continue to carry only the credential reference.
The background frame is isolated from the Settings page. The Python backend
reads the saved key before the environment fallback, and provider roles share
one credential snapshot. Save model settings to apply a replacement to chat.

The focused backend suite passed 46 tests. A Windows native round-trip and a
separate Python read check passed using temporary Credential Manager entries.
The final focused browser test passed, including field clearing, storage and
request checks, and background frame isolation. A broader browser run timed out
while compiling, and the full Python rerun was stopped after early failures
to finish release verification. No live Groq account was used.
The Windows x64 release was verified as `Raphael.exe` alongside the executable
held open by the running app.

---

## Update - 2026-11-11 - Groq model provider

Model Settings now exposes Groq with a fixed HTTPS destination and backend-only
`GROQ_API_KEY` reference. The provider uses the compatible transport for model
discovery, chat, streaming, and specialist model roles. Hosted chat requires
destination and personal-context consent. Auto tool mode uses validated JSON
actions. Settings keeps model IDs and the credential reference. Model settings
and discovered IDs reject credential values.

The focused backend suite passed 35 tests, including Groq model listing and
chat through a simulated transport. All seven browser tests passed. The rebuilt
Windows executable started its Python backend and saved Groq settings using a
synthetic key inherited from the environment. Groq's hosted service was not
contacted during verification.
The full Python rerun had 997 passes and 11 skips. One existing container
cleanup test expired before container creation under its 30 ms deadline.
The container tests and desktop credential scan passed in a separate run.

---

## Update - 2026-11-11 - Windows desktop backend startup

The previous Windows executable waited ten seconds for its first Python
candidate. In a clean profile, Python answered authenticated health after
12.2 seconds without a recorded managed process. The desktop now gives its
first candidate 45 seconds, checks authenticated health before recording it,
and stops a failed candidate before trying a fallback. It explicitly launches
the backend on the desktop's loopback port. The backend log records per-candidate
launch, readiness, timeout, and exit details.

All four launcher unit tests passed. The rebuilt Windows release started its
first Python candidate and passed authenticated health after 19.6 seconds with
a forced 12-second Python startup delay in a temporary profile. Settings also
responded, and an unauthenticated health request received HTTP 401. The smoke
test used explicit process cleanup after verifying startup.

---

## Update - 2026-11-10 - Full-project validation fixes

File verification now compares two bounded reads from the same checked handle.
The regression holds descriptor metadata constant while rewriting the file,
so it no longer depends on filesystem timestamp timing. Windows-only handle
and volume APIs now use platform guards recognized by the Linux type checker.

Settings displays a safe Ollama-specific message for unreachable endpoints and
invalid model lists. Unexpected HTTP server failures retain a generic response
and omit raw exception text and request URLs from error logs. Windows release
staging resolves the MSI and NSIS names from the Tauri product and version and
uses the repository-root `dist/` paths in the Inno Setup script.

Automatic mode uses JSON actions with the evaluated `qwen3.5:0.8b` model.
The prompt describes exposed tools only. When Auto selects JSON over native
tool calls, single-tool actions retain the full argument schema. Answer-only
schemas omit tool fields. Model-facing JSON history keeps observed data and
proposed arguments without internal call
IDs. When the local clock tool is available, the model uses its observation
instead of receiving an ambient timestamp in the action prompt. Explicit Native
mode remains available. Tool execution and evidence checks
retain their existing authorization and validation boundaries.

The Windows race probe missed **0 of 100** same-size rewrites after the fix,
versus 16 before it. An authenticated live probe discovered five local Ollama
models and returned the actionable message for a closed endpoint. The release
script built and staged the MSI, NSIS installer, and executable. Inno compilation
and clean-machine installation were not run. All six browser tests passed.
The final Windows backend run passed **999 tests** with four symlink-privilege
skips and included the live Docker and terminal MCP checks. The Linux container
run passed **993 tests** with ten skips for Windows-specific and opt-in Docker
cases. Ruff and whole-source mypy passed.

Live `qwen3.5:0.8b` passed **4 of 7** synthetic scenarios in Auto mode, up from
2 of 7 in the validation run. It passed clock use, initial and follow-up recall,
and reading a lookup result. Recovery, artifact creation, and research still
failed the evaluation. These runs are model-dependent and do not establish
reliable autonomous operation or public-web research quality.

---

## Update - 2026-11-10 - Automatic long-term facts

Settings → Memory now offers **Automatically save long-term facts**. The
setting defaults to off and is independent of automatic preferences. With
long-term memory and fact capture enabled at both submission and execution,
an admitted root turn can save an allowlisted standalone technical statement
before inference. The categories cover operating systems, languages being
learned, code editors, shells, databases, and development tools. The original
statement remains unverified and carries its conversation source. Existing
privacy guards apply, and automatic records are ineligible for cloud sync.

Facts use the existing long-term store and appear with an automatic-save label.
The newest automatic statement in a category replaces the previous value. A
durable sequence marker prevents queue races and restoration after Forget.
Topical recall uses complete phrases and explicit aliases. It preserves C# and
C++ and avoids interpreting ordinary uses of “go” as the programming language.
The legacy personalization context also excludes automatic facts from its
unconditional facts list. The approval flow covers quotes outside automatic
capture. [Memory and Obsidian](MEMORY_AND_OBSIDIAN.md)

The full backend suite passed 987 tests in 71.45 seconds. Four Windows symlink
tests and seven opt-in Docker cases were skipped. One upstream MCP SDK
deprecation warning remained. The focused memory, scope, recall, and queue suite
passed 85 tests. All five browser tests passed, including the setting and
saved-fact label with a mocked API. The desktop build, Ruff, mypy, and diff
whitespace checks passed. Live model adherence to recalled facts was not evaluated.

---

## Update - 2026-11-10 - Automatic personal preferences

Raphael now offers opt-in automatic saving for standalone user statements about
response length, tone, format, units, and supported programming languages. An
admitted root chat captures the preference before inference if automatic saving
and long-term memory are enabled both at submission and at execution. The
runtime matches the current user message against a fixed set of patterns and
checks current and retained credential guards. Each saved preference remains
unverified and uses the existing global long-term store with cloud sync disabled
for that record. It appears in new chat context regardless of keyword overlap.
Settings labels automatic preferences and supports forgetting them. The exact
approval path for broader memories remains available.

Each preference category keeps one active automatic record. A transaction
updates the record and a content-free sequence marker together. The marker
survives Forget and prevents older queued turns from restoring the value. Queue
rejection cannot capture a preference. Regression checks cover both cases,
opt-in, child exclusion, credential denial, and cross-chat recall.

Preference profiles and project-scoped storage already exist. Desktop chat
currently uses the `default` project. User-created projects, project chat
membership, shared instructions, and project file grouping remain unavailable.
See [Memory and Obsidian](MEMORY_AND_OBSIDIAN.md).

The full backend suite passed 974 tests in 72.70 seconds, with 11 skips and one
upstream MCP SDK deprecation warning. Four skips require Windows symlink
privileges and seven are opt-in Docker cases. The final focused memory and queue
checks passed all 16 tests. The frontend build, all 5 browser journeys, Ruff,
mypy, and diff whitespace checks passed. Browser verification used a mocked
local API. Backend regressions used temporary databases and a mock model for
queue admission and context behavior. Live model adherence to the preferences
was not evaluated. Read-only review found no remaining blockers after the queue
and ordering fixes.

---

## Update - 2026-11-06: Short/long-term memory and Obsidian

Production now distinguishes expiring conversation working notes from approved
long-term knowledge. `agent.note` stores at most twelve host-scoped keyed notes,
2,000 characters each, with default 24-hour/configurable 1–168-hour lifetime.
Working state survives restart/compaction but cannot cross sessions or promote
itself to global facts. Recent user context and bounded current/saved notes are
projected each turn; runtime memory projection records are excluded from durable
compaction summaries. Original chat/tool history and older summaries are retained.
Memory retrieval/conflict/cloud-list paths now honor retention without waiting
for an explicit purge. Expired working records are deleted lazily on session access.

Long-term exact user quotes remain HIGH-risk, approval-gated unverified statements.
Settings provides retention/enable controls, short-term clear, saved-memory viewing,
forgetting and explicit Markdown download. Native Obsidian status/search/read tools
operate on an explicitly connected read-only local vault. Root/configuration IDs,
directory identity, opened-handle checks and hardlink/hidden/ADS/traversal rejection
confine bounded note snapshots. Search supports short/Unicode tokens and reports
truncation. Root-only `obsidian.import` copies one approved exact excerpt into
unverified saved memory with note hash/source/timestamp. It never edits vault files
or automatically synchronizes later note changes.

Security review exposed and fixed retained-privacy and canonical-network-path
issues: knowledge checks now use invoking-turn deny guards before output events,
including after provider replacement or MCP revocation; descendants inherit these
deny-only filters. Canonical paths/Windows volume types reject remote vaults.
Missing MCP privacy guards fail closed. Context injection uses the turn's retained
filter before transcript writes. Documentation's obsolete Ollama-only provider
paragraph was reconciled with code.

Final verification: **966 passed, 11 skipped**, one upstream MCP SDK deprecation
warning, in **140.25 seconds**. Four skips require unavailable Windows symlink
privileges; seven existing opt-in real-Docker cases were not enabled in this run.
Coverage across the three new memory/vault/tool modules is **90% aggregate**:
layers 94%, vault 88%, knowledge tools 88% (not whole-project coverage). Tests cover
restart/expiry, session isolation, exact approval/root import, API authentication,
root replacement/hardlinks, secret suppression before events after revocation,
scan/context bounds and stale memory projection across compaction.
All **5 browser tests passed** in isolated headless Edge in **41.0 seconds**,
including preferences, forgetting, explicit read-only connection/disconnection,
plus existing provider/chat/terminal flows. A chat assertion initially failed
despite the rendered message appearing in the snapshot; its locator now targets
the message article and all journeys passed. Production frontend build, Ruff over
source/tests, mypy over **157 source files** and diff whitespace checks passed.
Independent read-only security/Python reviews found no remaining concrete blockers.

Validation used temporary databases, conversations and real local Markdown fixture
vaults. No user vault was selected/read, no Obsidian application/plugin automation
was tested, and no hosted inference/model-quality claims are added. Semantic/vector
retrieval, automatic factual promotion, vault writes and bidirectional sync remain
unimplemented. Forget/expiry does not scrub historical chats, and arbitrary
unstructured sensitive-data detection remains incomplete. No production database,
credential files, provider settings or live vault configuration were changed; no
commit/push was performed. Restart the updated app/backend and connect the chosen
vault under Settings → Memory. See [MEMORY_AND_OBSIDIAN.md](MEMORY_AND_OBSIDIAN.md).

---

## Update - 2026-11-02: Terminal MCP with operator permissions

Implemented an owned stdio terminal MCP, selectable under Settings → MCP tools.
Operators choose read-only or writable workspace mounts, save disabled settings,
then explicitly enable the server. The configured Docker backend and installed
immutable Linux image are required; no host-terminal fallback or image download
was added. Commands remain CRITICAL and require exact approval through the outer
ToolRunner, privacy/scope checks and durable action reservation. A private signed,
expiring, single-use receipt binds task/call/arguments across stdio. The server
revalidates through its own ToolRunner before Docker execution. Session keys do not
enter model schemas, settings or command-line arguments. Isolated Python startup
prevents importing workspace shadow modules. Permission is reported to the model.

The canonical terminal.execute identity survives reconnects and aliases; the new
permission field is excluded from generic MCP target hashes so existing external
server identities do not change. Result trust is captured per owned connection;
configuration replacement cannot promote an external response or discard terminal
cleanup uncertainty. String command output and trusted container cleanup status
are preserved. Cancellation requests cleanup; transport/process interruption that
cannot establish termination retains the normal reconciliation lock. General
external MCP subprocesses retain their existing separate account trust boundary.

Validation: full backend suite **941 passed, 10 skipped**, one upstream MCP SDK
deprecation warning, in **183.71 seconds**. Three skips require Windows symlink
privileges; five existing real-Docker and two new terminal real-Docker cases were
not run without a responsive engine/image test configuration. Final targeted
approval/MCP regressions **42 passed, 2 skipped**. Real stdio startup/unsigned-call
rejection and malicious workspace import shadowing were exercised successfully.
Unit coverage of the new terminal module measured **88%** (41 focused tests).
All **4 browser tests passed** in isolated headless Edge, including terminal
permission save and explicit enablement. Frontend build, Ruff over source/tests,
mypy over **154 source files**, and diff whitespace checks passed. Independent
read-only code/Python reviews found no remaining concrete blockers after fixes.

Docker Desktop was stopped initially and was started for validation, but its Linux
engine continued to time out. New real-engine read-only/write terminal execution
was therefore **not validated locally** in this update. CI now includes these
opt-in real-engine cases; that workflow was not executed on GitHub. No production
database, credentials, provider settings or MCP configuration were changed. The
feature is available after restarting the updated backend/desktop and configuring
and enabling it; it was not silently enabled in the running app. No commit/push
was performed. See [TERMINAL_MCP.md](TERMINAL_MCP.md) for setup, permission semantics
and remaining container/shutdown limitations.

---

## Update - 2026-10-31: Provider integration and operational fixes

Implemented the newly reproduced router/skill bugs and integrated provider features:

- Provider updates atomically replace the registry; dispatched turns and children
  retain their model/options snapshots. Skill descriptions and loads both use
  bounded, handle-validated reads. An equal-clock FIFO scheduler regression now
  uses a transactionally assigned, persisted enqueue order.
- OpenAI-compatible Chat Completions supports automatic model-list discovery,
  manual Refresh and manual IDs. Backend environment-variable references supply
  credentials; values are not frontend settings. Hosted chat requires explicit
  remote and personal-context consent. Transport pins DNS, verifies TLS, disables
  redirects/proxies, bounds bodies and enforces total deadlines. The frontend clears
  consent when an endpoint changes. Discovery checks listing, not model competence.
- Native NDJSON/SSE text feeds an ephemeral unverified live draft; structured
  actions/tool fragments remain buffered until completion. Privacy windows account
  for encoded model/MCP credentials, retain deny-only guards after revocation and
  suppress drafts when bounds are unavailable. Completed/cancelled requests cannot
  publish late drafts. Configured fallback models recover from provider failures or
  exhausted malformed-output repairs within shared budgets and existing scopes.
- Approved exact user quotes can become unverified GLOBAL memory for future
  conversations. Compaction prioritizes middle user decisions over routine chatter.
  Optional SearXNG JSON search preserves queries and engine-ranked observed URLs;
  the existing search path remains the default unless an endpoint is configured.
- Settings exposes completion/usage/learning/checkpoint controls. Completion checks
  additionally support file hashes and bounded JSON structure. Selected small text
  files can be checkpointed and explicitly restored through normal tool approval,
  Docker, private digest-bound stdin and post-restore verification. Protected paths
  and Windows aliases are rejected. These are optimistic selected-file restores,
  not arbitrary undo or a transaction excluding concurrent writers.
- CI now defines actual Docker/browser checks and a manually triggered live-model
  quality gate. Frontend development dependencies were patched to Vite 6.4.5 and
  the audited source-map release; npm reported zero vulnerabilities afterward.

Final verification: backend run **928 passed, 3 skipped**, one upstream MCP
SDK deprecation warning, in **126.27 seconds**. The skips require Windows symlink
privileges. The run included five real Docker tests: nonroot/read-only-root/capability
and network denial, a started process timing out with cleanup, bounded output,
successful selected-file restore and refusal of a newer conflicting edit. Earlier
cold-start/cleanup failures led to bounded startup and idempotent cleanup fixes;
uncertain cleanup still fails closed. A real loopback HTTP test verified model
discovery, native-call parsing and streamed text using synthetic credentials.
Focused coverage: **66 passed, 1 skipped**, **82% aggregate statement coverage**
across compatible provider/checkpoints/context/router/container/skill modules;
the two new provider/checkpoint modules each measured 82%. This is not whole-project
coverage. Independent code/Python reviews reported no remaining concrete blockers.

Browser checks: **3 passed** in isolated headless Edge, covering discovery/manual
IDs, listing failure and both sides of normal chat. The production frontend build,
Ruff across source/tests, mypy across all **153 source files**, and diff whitespace
checks passed. Npm dependency audit reported **zero vulnerabilities** after the
development-server updates. A Windows source-encoding defect exposed by the broad
scan was corrected to UTF-8 before the final passing run.

The local Qwen JSON smoke run still passed **0/3** clock/recovery/research cases;
an additional installed Granite native-tool run also passed **0/3**. The model/protocol
configurations differ; these are observed failure reports, not a controlled timing
comparison. The runtime rejected bad arguments instead of executing them, but
local model task quality remains unestablished. Automatic recovery and new provider
options do not turn those scores into successes. No hosted paid API, live SearXNG
deployment or successful public-web
end-to-end task has been validated in this update. CI workflow files were added,
not executed on GitHub. No production database/credential file or selected app model
was changed, and no commit/push was performed. See
[PROVIDER_CONFIGURATION.md](PROVIDER_CONFIGURATION.md) for setup and exact limits.

---

## Update - 2026-10-31: Inference control and architecture integration

Implemented the review's concrete runtime gaps: a shared inference service with
content-free durable stage telemetry, complete-envelope context preflight and
calibration, root-owned finishing request/token/time headroom, compact JSON
guidance with unchanged runtime validation, bounded malformed-output repairs and
tool-free recovery after intermediate inference timeout. Query repair now runs
only for malformed/meta/unsupported-date proposals rather than every search.

Fresh trusted reads have runtime-owned durable identities and current authorization;
unknown observations still block refresh. A regression exposed a concurrent write
reservation race, now fixed with a cross-connection atomic claim. Scoped skills,
conversation/memory recall, child continuation with persisted ceilings and backend
inheritance, operator file-completion criteria and opt-in usage feedback are wired
into production. Root API/library paths reject child promotion. File checks use
bounded handle-validated snapshots on Windows/Linux.

Arbitrary terminal/Git execution now fails closed under the process supervisor.
An explicitly configured local Docker provider uses an installed immutable image,
workspace-only mount (read-only for Git), nonroot/capability/seccomp/network controls,
bounded output and named-container cleanup with honest uncertainty. Local MCP
servers remain outside that container boundary. No production model settings or
credentials were changed.

Canonical full-schema validation now also applies to built-ins before authorization,
including nested constraints and unknown-field rejection. Unsupported references,
regex rules, legacy dependencies, alternate dialects and malformed legacy type
strings fail closed; ordinary property names remain supported. Zero-day memory
retention now expires exactly at creation. Legacy Windows tests use spawn-safe
fixtures and causal event ordering; terminal handler unit tests explicitly use a
trusted test harness, separate from production isolation checks.

Final verification (2026-10-31): **878 passed, 3 skipped**, one upstream MCP SDK
deprecation warning, in 129.94 seconds. The three skips require unavailable Windows
symlink privileges. Ruff across source/tests, mypy across all
151 source files, and `git diff --check` passed. Scoped coverage checks: **124
passed, 1 skipped**, **89% aggregate statement coverage across the seven new core
modules** (not whole-project coverage; Docker provider 78%). The development extra
now includes coverage tooling. Independent code/Python reviews found no remaining
concrete blockers. Runs used dedicated temporary databases/workspaces; an earlier
managed-temp permission failure was resolved with a dedicated writable test root.

A live synthetic research case completed with observed-source citation and evidence
review (96.61 seconds); this was not a public-web quality test or a causal performance
comparison. A later local `qwen3.5:0.8b` smoke run passed **0/3** clock/recovery/research
checks: date formatting, fictional-fixture refusal and invalid tool selection still
failed. That run preceded final canonical schema tightening; live model quality was
not revalidated afterward. The architecture prevents invalid execution and bounds
failure; reliable model reasoning is not established. No successful live public-web
end-to-end run was demonstrated in this change. Docker CLI exists but its local
Linux engine was unavailable, so real container confinement has not been validated.
Hosted providers, monetary budgets, token streaming, general specialist teams and
general semantic completion verification remain roadmap work. No commit/push was
performed and existing unrelated desktop changes were preserved.
See [RUNTIME_INFERENCE.md](RUNTIME_INFERENCE.md) and the
[boundary decision](ADR/0001-inference-and-observation-boundaries.md).

---

## Update - 2026-10-30: Research drift, repeated calls and source handling

The reported conversation drifted from an IPO-valuation task into stock-price
assumptions, guessed local documents and repeated ledger-blocked reads. The new
conversation path had bypassed the existing task-grounded query formulator; every
proposed search now uses that bounded typed step again before final validation and
approval. Whether search is needed is still the agent's decision. The adapter
preserves actual query text, including quotes/short names, instead of stripping
tokens. DuckDuckGo tracking links are unwrapped without fetching them, snippets
stop at their real HTML boundary, and malformed/private/credential URLs are skipped.

Additional runtime changes:

- Default main-agent local filesystem/git/terminal tools require catalog discovery
  before exposure. Legitimate file tasks still work; path confinement is unchanged.
- Successful built-in read observations are reused with an explicit not-fresh
  label, without replaying execution or approvals. Other repeated actions are not
  executed. Cached messages reference the original transcript record instead of
  duplicating its payload; historical source loading preserves the original root
  observation timestamp. Local snapshots are invalidated after later non-read work.
- Three consecutive failed/repeated/unchanged observations force tool-free
  synthesis. The last round is also reserved for synthesis. Uncertain work blocks
  later calls in the same batch; only two delegates may start in parallel.
  Reordered/subset research results count progress by individual URL/content/type,
  not by their grouping. Runtime round/time metadata follows history instead of
  changing the system prefix on every model request.
- Tool-call narration is excluded from new transcripts/model context rather than
  presenting speculative listing/price/document claims as established facts.
  Final answer review now receives the original task, date, evidence types and
  retrieval errors. Optional web failures need not discard a supported qualified
  answer; mutation failures and termination uncertainty remain failures.
- Sources distinguish snippets, news headlines and fetched page text. News-index
  links are labeled unreadable references rather than placeholders. Fetched text
  is retained over older snippets. Compact complete-JSON observations use short
  handles that expand to actual observed URLs before approval/final citations;
  full original URLs/content stay in the transcript. This reduces opaque-URL
  context pressure without inventing sources or bypassing policy.
- Fetch errors distinguish certificate verification and HTTP status/access from
  generic availability errors. TLS verification, DNS pinning, public-only targets,
  proxy disabling and redirect rejection remain enforced. Deadline expiry is
  reported separately from an operator cancellation request.

Verification:

- Final selected query/loop/evidence/search/fetch/stack/transport/Ollama/desktop API
  regressions: **115 passed**, including the final cache-record and original
  timestamp assertions. Ruff and targeted mypy (seven changed runtime/research/
  persistence files) passed. These include unchanged replay boundaries, unknown-work batch
  stopping, post-mutation cache invalidation, source-quality retention, legitimate
  catalog/file use, task-grounded query correction, reference expansion before
  authorization and citation validation (including URL parentheses).
- Historical citations use the same sanitized evidence set as fresh citations,
  including review and timestamps; a follow-up cannot bypass checks by skipping
  new retrieval. Cached observations preserve their original observation time.
  JSON answer citations use primary/optional-secondary scalar observed-ID choices,
  with duplicate rendering handled
  by the runtime rather than a decoder uniqueness constraint. A small formatting
  request with that constraint timed out at 20 seconds; the simplified array and
  scalar probes completed in about six seconds. This is a formatting diagnostic,
  not proof of successful research or a general speed benchmark.
- Broader run before the final query/reference integration: **797 passed,
  20 failed, 2 skipped**. Failures remain in legacy planner expectations, Windows
  process/spawn tests, MCP fixture cleanup, memory retention and DAG/scheduler
  timing. The whole suite is not declared green. The detailed report is retained
  as a task artifact; no production database/credentials were used by live checks.
- Live public query `Claude IPO valuation` returned five relevant news-headline
  references; DuckDuckGo still presented a challenge in this environment. A direct
  Anthropic news-page fetch failed on an expired TLS certificate; it was not
  retried insecurely. An additional Bing RSS diagnostic timed out, so no unproven
  fallback was added.
- A live small query-formulation call using local `qwen3.5:0.8b` converted the
  incorrect proposed stock-price query to `What is the IPO valuation of Claude AI?`
  from the original lower-case user request. Full-turn live trials with
  `qwen3.5:0.8b` and the already-installed `granite4.1:3b-q3_K_S` still reached their
  180-second test deadlines after relevant searches, with zero local-file calls.
  A final Qwen trial with a 480-second turn budget also failed after two relevant
  searches/ten returned sources, without any local-file calls. An installed
  Dolphin trial hit the saved per-request timeout. No successful full research
  answer was produced by these trials.
  The final research answer is therefore **not validated as successful**. Neither
  a good query nor passing mocked regressions proves end-to-end answer quality.
  Saved model settings were not changed. Whole-source mypy still reports four
  legacy errors in planner and Windows sandbox code; the complete checks are not
  green.

See [CONVERSATION_RUNTIME.md](CONVERSATION_RUNTIME.md) for precise cache/reference
and progress contracts. Restart the backend to load these changes; historical
messages remain audit data. No claim of verified financial facts or general model
accuracy follows from source retrieval or a model-based review.

---

## Update - 2026-10-29: Durable conversation agent architecture

The production desktop path now uses ConversationAgent rather than a mandatory
whole-task JSON plan. It repeatedly reasons over durable user/assistant/tool
messages, executes proposals only through ToolRunner, and feeds results back into
the next decision. Native tool history and a constrained one-action JSON fallback
are implemented; malformed/truncated proposals execute nothing. Automatic mode
can switch once to JSON after native-tool rejection/malformed output or HTTP 500.

Implemented alongside this change:

- Schema-4 persistent sessions and complete chat transcripts, atomic serialized
  turns, legacy prompt/reply import, restart reconciliation without side-effect
  replay, expandable tool observations and Stop/reconciliation controls.
- Real model-driven scoped child loops with shared approvals/replay ledger,
  parent deadlines/cancellation, depth/round limits and two-child delegate batches.
- Model-directed iterative search, bounded public page fetching, source domains,
  cited answer review, workspace file-property verification receipts and honest
  evidence labels instead of unconditional verification success.
- Context reservations, observation excerpts/history retrieval, settled-history
  compaction, separate local subagent/review model settings and evaluation CLI.
- Pre-transcript privacy checks, independent failed-action tracking, and structured
  child/tool uncertainty that locks the conversation until operator inspection.
  Desktop startup compatibility now requires the conversation API too.

Verification against the working change:

- Final focused selection: **117 passed** across conversation, production stack,
  Ollama, fetch, persistence, hardening, packaging, desktop API and deadline tests.
  This includes real authenticated two-turn HTTP round trips, schema-reference
  rebasing, protocol fallback, child reasoning, cancellation/restart locks, privacy,
  context pairing, separate review routing and persisted artifact receipts.
- Ruff over `src tests`, mypy over 14 changed boundary/model/runtime files, the
  desktop production build, `cargo check --offline` and diff whitespace checks
  passed. Whole-source mypy still has seven errors in legacy query/planner,
  web-search inference and Windows sandbox typing; it is not green.
- Broader suite before the last small protocol/receipt regressions: **776 passed,
  20 failed, 2 skipped**. Failures cover legacy planner expectations, Windows
  spawn/process tests, memory retention and DAG/scheduler timing. One Git fixture
  also fails because the isolated test folder was inside this repository. A retry
  using the shared Windows pytest folder failed during setup with access denied;
  the project-owned-folder results supersede that run. The complete suite is not
  declared green and those subsystems have not all been repaired by this refactor.
- Live `qwen3.5:0.8b` synthetic golden evaluation: **4/5 in JSON mode**, versus
  **1/5 in automatic/native mode**. JSON passed clock use, remembering a name,
  follow-up recall and tool-result use. The recovery case returned the right code
  but skipped the requested failing first call, so the evaluation correctly failed
  it. Automatic/native output remains unreliable with this model even when
  request-level fallback works. Reports are under `docs/evaluations/`; use JSON
  mode with this tested model and evaluate other models separately.
- Interactive browser verification was **not available**: the computer/browser
  tool failed to initialize. The desktop compiled and HTTP integration was tested;
  the new UI was not visually certified. Live public search/fetch, community MCP
  software and hosted providers were not exercised in this change.

Limits: message polling rather than token streaming; approximate context token
counting; model evidence review is not independent factual proof; file checks are
narrow rather than general semantic outcome verification; local Ollama settings
only; no broad autonomous specialist team or full OS sandbox. Legacy SingleAgent,
DAG and multi-agent workflow APIs remain available with their older contracts.
See [CONVERSATION_RUNTIME.md](CONVERSATION_RUNTIME.md) for interfaces and remaining
work. Rebuild/restart the desktop and backend to load the new runtime and routes.

---

## Update - 2026-10-28: Centered chat and runtime MCP host

Responses and the composer now share one centered column inside the area beside the sidebar. An isolated browser preview measured identical left edges (405 px) and widths (740 px) at a 1280-pixel viewport, and community preset configuration/save/review was checked in the UI without launching community software.

MCP Settings discovers supported workspace/Cursor/VS Code/Claude/Codex configuration files as inert suggestions and provides Fetch, Memory, Filesystem and custom configurations. Explicit enablement starts an SDK stdio or Streamable HTTP session, discovers tools and registers them for planning. Previously enabled configurations reconnect on restart. Calls require exact-action approval through ToolRunner; pending approvals remain visible across navigation/reload. Valid MCP plans are retained instead of being replaced by conversational fallback, and successful text results appear as external tool responses in chat.

Security properties include bounded non-regex/non-reference schemas with no dialect switches; pre-audit deny guards for egress/known credential values; missing-guard revocation failure; metadata/output sanitization; no direct MCP invocation API; origin-pinned HTTP sockets with validated DNS results; and durable semantic replay identity across reconnects. The trusted Tool.action_identity field separates this identity from reconnect-specific names. MCP subprocesses run with account access and are not an OS sandbox. See MCP.md for protocol support, limits and limitations.

Verification:

- Final selected MCP/transport/domain/desktop/runtime tests: 59 passed. Additional registry/domain selection: 51 passed, 8 deselected. Earlier provider/runtime/hardening selection: 103 passed.
- Real local SDK transport tests: 2 passed for persistent stdio and Streamable HTTP, including repeated calls and a tool named list. Cold Windows imports required a longer fixture startup allowance; an earlier 15-second run timed out. No third-party community package was launched.
- Desktop production build, cargo check --offline, Ruff, targeted MCP mypy (6 files), and final diff whitespace check passed. Whole-source mypy still reports the two unchanged security/sandbox.py typing errors recorded earlier.
- Broader suite before final review fixes: 717 passed, 20 failed, 2 skipped. Failures included existing planner, memory and Windows sandbox/terminal cases, plus a new false positive from scanning downloaded dependency fixtures in .uv-cache. The source scan now excludes that generated cache, matching its existing environment/dependency exclusions, and its focused rerun passed. The whole suite was not repeated after final fixes and is not declared green.

Limitations: tools only (no MCP resources/prompts/sampling), no hosted OAuth/custom authentication headers, no live marketplace index or list-change subscriptions, and no OS-level isolation guarantee. Tool discovery/execution is covered by deterministic and local SDK tests; live Ollama selection of a community MCP tool and third-party hosted integrations were not exercised. Restart the backend/desktop to load new dependencies and MCP routes.

---

## Update - 2026-10-28: Local Ollama inference timeout

The understanding phase inherited the generic 30-second model request default. Ollama now uses a configurable provider timeout (180 seconds by default, range 1-600) when the caller has not explicitly supplied a deadline; explicit positive finite request timeouts remain upper bounds, including subsecond timeouts. Settings exposes Request timeout and Thinking. Thinking defaults off through Ollama's top-level `think` field. Each request also respects the smaller of the saved output limit and the runtime request's token budget. Existing saved settings receive defaults for these new fields.

Desktop result polling now waits up to 15 minutes rather than 90 seconds, so a slow local request does not immediately outlive the UI wait. This is a polling limit, not a task deadline: the final message states that work may continue. Socket timeouts, including URL-wrapped ones, become typed model timeout errors with an actionable Settings hint. No automatic inference retry was added, and a timeout does not prove Ollama stopped generating. Connectivity tests only establish discovery reachability, not inference performance.

Verification: timeout/payload regression tests, runtime/desktop/model-layer checks, Ruff and the desktop production build passed (67 focused tests). A live minimal 16-token request to local `qwen3.5:0.8b` returned nonempty content in 0.92 seconds with thinking off. The exact `request_structured` understanding path for a harmless greeting returned a valid TaskSpec in 36.03 seconds, exceeding the previous 30-second limit. This does not establish cold-load performance or all task completion. Earlier full-suite and mypy failures remain unresolved; those checks were not repeated for this follow-up.

---

## Update - 2026-10-28: Backend startup and Ollama connection testing

Source desktop launches now prefer the checkout's `.venv/Scripts/python.exe` on Windows (`.venv/bin/python` elsewhere) before system Python commands. This fixes source launches where Python is installed only in the project's environment. Startup failures now include the backend log location. System launch fallbacks and authenticated loopback API requirements remain unchanged; packaged Python distribution is still not implemented.

Settings includes a **Test connection** button alongside Refresh, using the authenticated Ollama model-list route. Failed discovery/tests show the endpoint error beside the provider controls; outside Settings, connection failures appear above chat. Save checks connectivity before applying or persisting provider settings. Automatic probes use the applied endpoint when Settings is closed and ignore outdated responses. An offline provider with saved settings is detected on startup or the next connection check; there is no continuous availability monitor.

Verification: three standalone Rust launcher regression tests passed; `cargo check --offline`, desktop `npm run build`, Ruff, and 39 focused provider/runtime/desktop Python tests passed. A temporary backend launched through the project interpreter and returned HTTP 200 on the authenticated Settings route; its process tree was stopped afterward. Runtime tests now stub discovery and clear both endpoint/model environment naming schemes so tests cannot use an ambient Ollama instance. Full-suite and mypy failures from the restoration verification below remain unresolved; the full suite was not repeated for this follow-up. Interactive desktop clicking and real model generation were not tested.

---

## Update — 2026-10-28: Restore desktop model Settings on main

Restored the provider/settings implementation from `origin/feat/ollama-provider-settings` onto `main` after the styling-only revert. Settings now includes automatic installed-model discovery, Refresh, Ollama provider/model selection, endpoint configuration, and temperature, top-p, top-k, repeat penalty, context length, and output length. Authenticated runtime routes apply these options to the active native Ollama provider. The desktop startup compatibility checks from that branch are included so an older managed backend does not silently omit the settings routes.

Only Ollama is selectable. Endpoints are restricted to localhost/loopback because the router treats this provider as local; provider HTTP requests disable environment proxies and redirects. Unsaved form choices do not control chat readiness, and numeric inputs accept default settings. Browser development mode can connect to an explicitly unauthenticated development backend; normal backend authentication remains enforced server-side. Saved non-secret configuration is restored from renderer storage; live inference against an installed Ollama model was not tested.

Verification: `.venv/Scripts/python.exe -m pytest tests/unit/test_ollama_provider.py tests/unit/test_serve_stack.py tests/unit/test_desktop_api.py -q` passed (38 tests); `npm run build`, `cargo check --offline`, and `.venv/Scripts/python.exe -m ruff check src tests` passed. Mypy reports two errors in unchanged `security/sandbox.py` (Windows `os.killpg` and multiprocessing context typing). Final full-suite run with an isolated user-owned temporary folder: 689 passed, 19 failed, 2 skipped, 2 pytest-cache permission warnings. Failures are in unchanged planner/orchestration, DAG timing, sandbox/terminal process execution, memory retention, and scheduler tests. The broader suite is not green. An earlier retry using the shared temporary folder failed at fixture setup because of Windows ownership permissions; isolated-folder results supersede that run. Live Ollama inference and interactive desktop use were not run.

---

## Update — 2026-10-25: Ollama provider configuration

The `feat/ollama-provider-settings` branch adds a single Ollama provider path to the desktop Settings page and runtime API. The desktop can check a loopback Ollama endpoint, list installed model tags, select a model, and save temperature, top-p, top-k, repeat penalty, context length, and output-token limit. The runtime applies these settings to Ollama's native `/api/chat` request and no longer automatically selects LM Studio or llama.cpp as fallback providers. Ollama settings are validated server-side; endpoints must use localhost or loopback IP addresses.

A regression test module was added at `tests/unit/test_ollama_provider.py`. CI for commit `a0ac923dc0f5fe7b3e9ea8e86c2ce90f261411fb` reports Ruff, mypy, desktop production build, and Windows sandbox regression checks passing. Python tests report 701 passed, 3 skipped, and 2 failures in unchanged planner/orchestration tests: `tests/integration/test_single_agent.py::test_18_respond_step_becomes_task_reply` and `tests/unit/test_agent_runtime_regressions.py::test_conversational_goal_uses_direct_response_without_planner_json`. The suite is not fully green.

---

# Current Status — 2026-09-11

## Snapshot

This status describes commit `e7d2c9480dea19f7e3e6cac381cfee48ecd3af9f` on `fix/hardened-security-v2`, PR #3 into `main`.

The documentation commit immediately before this file update established the agent-context documentation layer. The security hardening series' previous code head was `8a0e7aad2505c81b7d4627a7255ebe4e22f658ef`; the latest code change there exported `DataClass`, `DataPolicy`, `EgressDecision`, and `require_egress` from the security package.

## What is substantially implemented

The repository contains a broad PACE-style agent foundation: durable core state, events, model abstraction/routing, tool registry/runner, FastMCP integration, risk/policy/authorization, structured planning, DAG execution, verification, recovery, research, scoped memory, personality/personalization, a single-agent orchestrator, system observation, learning foundations, skills, multi-agent coordination, desktop/UI scaffolding, cloud abstractions, synchronization, scheduler, interfaces, benchmarks, audit, and packaging helpers.

The security branch additionally hardens:

- Windows worker startup/process supervision
- worker environment isolation
- spawn-safe tool registration
- terminal network denial by default
- root confinement for supported filesystem/git operations
- capability-aware risk
- critical-action approval semantics
- durable semantic action identity
- cancellation/deadline propagation
- cryptographic memory verification receipts
- centralized data classification/egress policy
- privacy-aware model routing
- TLS requirements for remote API exposure
- security regression tests

## What must NOT be assumed

The old `BUILD_PLAN.md` reports a historical 44/44 completion and a historical 604/604 test result from 2026-09-03. Those records describe the prior milestone and are useful history, but they are **not evidence that the current hardened head has been fully tested**.

The current branch also contains implementation breadth that exceeds what has been proven against real external infrastructure. Mock-backed providers, simulated hardware/cloud paths, and operator-built packaging steps must be treated as such.

## Highest-priority unresolved issue

### True OS-level sandbox for arbitrary terminal/code execution

The current Windows hardening uses Job Objects for process/resource/lifetime supervision and tool-level root/network restrictions. Job Objects do not themselves prevent same-user filesystem access outside the workspace. Therefore arbitrary terminal code is not yet fully filesystem-isolated.

A production-grade solution needs an actual OS security boundary, such as a restricted identity/token with appropriate filesystem ACLs and process/network restrictions on Windows, and an appropriate namespace/seccomp/cgroup/container strategy on Linux. The implementation must be empirically tested before the guarantee is documented.

## Other remaining hardening work

1. Run and record the complete CI/security matrix against the current hardened head.
2. Add/strengthen Windows and Linux escape regression tests around the actual OS boundary.
3. Tighten network policy to capability/destination rather than relying only on blanket deny.
4. Continue replay/recovery adversarial testing under crashes and uncertain termination.
5. Continue memory poisoning, secret leakage and data-egress tests.
6. Reconcile stale `BUILD_PLAN.md`/`STRUCTURE.md` language that still describes earlier placeholder states.
7. Separate historical gate completion from current release readiness; release readiness is not established yet.

## Known classes of bugs already discovered during development

The project has previously found and fixed real defects including import cycles, database cursor atomicity races, a scoped-runner authorization gap when `agent_id` was absent, Windows multiprocessing/spawn hazards from non-pickleable handlers, parent environment mutation risks, executor timeout/cancellation honesty problems, replay identity weaknesses, self-asserted memory verification, and contradictory critical-policy semantics.

These are part of the project's engineering history and should guide future testing: security boundaries must be attacked, not merely exercised on the happy path.

## Verification policy for this status file

When updating this file, record exact commands/results when available. Never replace `not run` with `passed`, and never infer real security from static code inspection alone.
## Web search tool (2026-10-29)

The production composition root now registers `web.search`, a bounded public
DuckDuckGo HTML adapter used by the existing research pipeline. It runs only
through `ToolRunner` (network capability, MEDIUM risk, policy/approval still
apply), caps queries/results/response size, treats returned pages as untrusted
research data, and returns generic errors without leaking network details.
Focused parser, limit, and failure tests pass. The existing standalone
research test module currently has a pre-existing import-cycle collection
failure when run in isolation.
## Production subagent delegation (2026-10-29)

The production composition root now registers a guarded `agent.delegate` tool
and provisions a scoped research specialist. Delegation is HIGH risk and
approval-gated. Each child receives a bounded plan, runs through its own
allow-listed `ToolRunner`, and returns untrusted observed data to the parent;
the child cannot grant permissions or inherit the parent scope. The existing
multi-agent lifecycle, coordination, and adversarial tests pass (46 tests).
This is intentionally a first specialist: broader specialist catalogs,
automatic decomposition, and supervisor retries remain future work.
## Tool failure reporting (2026-10-29)

Failed task summaries now include the first few safe tool-level errors in
addition to the aggregate `command_results` verification note. This makes
network/search and other tool failures actionable without exposing raw
arguments or provider internals.

The persisted task `error` field now also carries the observed tool failure,
which is the field the desktop displays first. Successful `web.search` results
are rendered in the chat as attributed, unverified source snippets. A running
backend must be restarted to load these changes; previously saved task results
retain their original error text. DuckDuckGo's HTML endpoint returned an HTTP
202 challenge in a live check, so the bounded search adapter now falls back to
Bing RSS and rejects responses with no usable sources. The reported public
query returned two sources in a live check. Four focused tests passed. A broader
single-agent run had one unrelated existing direct-response fixture failure.

## HIGH risk approval routing (2026-10-29)

The production local policy now routes HIGH risk actions into the existing
approval queue, including `web.search`, instead of denying them with
`risk HIGH requires approval`. Scoped subagents in the production stack share
the approval store and retain their own tool allow-lists. The desktop's
existing pending-approval poll can therefore show these exact action requests.
The focused production approval regression passed. A running backend must be
restarted to use the new policy.

## Search answer and source display (2026-10-29)

Search queries now remove common request framing, and the adapter requires
relevance overlap before returning a source. The fallback uses a bounded Google
News RSS feed with publisher metadata after DuckDuckGo HTML challenges. A
separate local model completion synthesizes an answer from untrusted snippets;
source links are appended from observed tool output, not generated by the model.
The task result records source titles, URLs, and publisher domains, which the
desktop displays for the selected chat. These are snippets and unverified
links, not independent fact checks or full-page reading. The exact reported
query returned five relevant publisher domains in a live check; four focused
tests and the desktop build passed.

## Model-directed knowledge gap research (2026-10-29)

The understanding model now records whether the current task has a material
knowledge gap, describes that gap, and proposes a focused query. When it marks
research necessary, Raphael searches through the existing ToolRunner approval
path, attaches bounded attributed snippets to planning context, and continues
the original task. This no longer depends on action words or an explicit user
request to search. The model's decision does not authorize the tool call.
Research source metadata is persisted for the selected-chat publisher list.
One new integration test confirms an implicit research decision and focused
query. The model can still misjudge the need for research, and malformed
understanding output currently falls back to no research.
The research collector's recovery imports are delayed to avoid a module import
cycle; the focused planner, research, and integration suite passed with
50 tests and one pre-existing direct-response fixture test deselected.

## Truncated search plans (2026-10-29)

When Ollama returns incomplete planner JSON after repair attempts, a narrowly
recognized explicit web-search request can use a fixed, validated search plan
with the request framing removed from the query. If the understanding phase
already gathered sources, the planner instead requests a direct answer from
that context. Other action requests continue to fail closed. This fallback
does not determine whether research is needed for implicit questions; the
understanding model still does that. Two focused regression tests and Ruff
passed. A running backend needs a restart to load the change.

## Plain replies and current date (2026-10-29)

The risk engine no longer interprets `agent.respond` text as a filesystem path
or shell command. This removes false HIGH risk approvals for punctuation in a
plain answer; executable tool arguments still receive the existing checks.
Production registers a LOW risk `system.date` tool reading the local system
clock. The planner routes direct date questions to this tool and the agent
returns the observed date, rather than accepting a model guess. Two focused
regression tests and Ruff passed. The backend must restart to load the change.

## Date request routing and research queries (2026-10-29)

Understanding and planning now share a standalone date-request classifier,
covering apostrophe-free `todays date`, polite requests, and punctuation. Even
if the model proposes research for these requests, the agent uses `system.date`
and creates no web-search approval. Compound requests such as scheduling and
historical-date questions retain normal planning. The understanding prompt
requires actual search topics; queries containing context-extraction instructions
fall back to the original task wording. This is a guard for known malformed
queries, not a general semantic query-quality guarantee. Twelve focused
regressions and Ruff passed; no live model or network call was required.

## Task-grounded query formulation (2026-10-29)

The earlier date-specific guard did not address general query quality. Primary
research and planner-generated searches now formulate a typed search query in
a dedicated model call, using the original user task and its information gap.
The intermediate `research_query` or planned query instruction is not forwarded
as search terms. The output must preserve task acronyms and avoid invented
years or known context-extraction language; invalid output gets one correction
attempt, then fails before search rather than forwarding instructions. This
adds up to two model calls per search. Existing approvals apply to the final
query. Broader semantic relevance still depends on model quality.
Verification: 56 selected planner/query/integration tests passed, with one
previously known direct-response fixture test excluded; Ruff passed. A live
`qwen3.5:0.8b` check produced `What is Claude IPO valuation?` from the original
task after an earlier trial exposed unsupported year/topic substitutions.
The agent-harness-construction skill guided the narrower input contract and
bounded correction behavior. The backend must restart to load the change.
