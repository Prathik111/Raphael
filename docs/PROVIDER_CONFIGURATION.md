# Model providers, discovery and runtime controls

Settings supports native local Ollama, Groq, and OpenAI-compatible Chat Completions APIs.
The compatible API base includes its version path, for example
`http://127.0.0.1:1234/v1` or `https://api.openai.com/v1`.
Discovery uses `GET {base}/models`; generation uses `POST {base}/chat/completions`.
This implements Chat Completions compatibility, not the OpenAI Responses API.

## Credentials and consent

In the Windows app, select **Groq** in Model Settings, enter your Groq API key,
and select **Save key**. The native desktop bridge saves it to Windows Credential
Manager and clears the field. Enable **Allow connections to Groq** to populate
the **Discovered Groq models** dropdown automatically. Saving a new key reloads
the list when automatic discovery is enabled. The connection switch is beside
the dropdown and the empty list explains how to load models. After allowing
connections, **Refresh** beside the list can load models with automatic discovery
off, and **Test connection** can check the connection. Select or enter a chat model,
enable **Allow chat context to be sent to Groq** below Model ID, and select
**Save settings** to use Groq for chat.
The backend uses the stored credential first and can also read `GROQ_API_KEY`
from its environment when there is no stored key. Use that environment variable
for non-Windows or remote backends. The Groq preset fixes the destination to
`https://api.groq.com/openai/v1`.
Settings shows **Groq API key configured** when the backend can read a usable
credential format. The field stays blank on reopen, and **Test connection**
checks whether Groq accepts the credential.
Automatic tool mode uses native function calls for Groq's GPT-OSS 20B and 120B,
with parallel calls off. Other Groq models use JSON actions in Automatic mode.
OpenAI-compatible native requests use provider-safe function names. Raphael
maps accepted names back to the tools offered for the turn and applies normal
runtime validation and authorization. If the provider returns a function that
was not offered, Raphael uses its bounded output repair in the same tool mode.
The Groq catalog can include models that serve other endpoints, so saving
requires an explicit chat model ID. [Groq API documentation](https://console.groq.com/docs/openai)

The compatible settings field `api_key_env` names a backend environment variable
(default `OPENAI_API_KEY`). Set the variable in the backend process environment
before launching/restarting it. Leave the reference empty for a keyless local
server. Enter Groq keys only in the dedicated masked Windows field. The HTTP
settings API and renderer storage contain credential references. The native
bridge has no command that returns the saved Groq key.

## Startup and saved settings

**Save settings** writes the selected provider, model IDs, options and consent
to the backend's runtime database. The Windows executable uses the same
per-user database across restarts and rebuilds. The runtime loads that selection
before accepting chat. Older desktop profiles can import their saved selection
once when the database has no model settings.

Provider and model edits are still available when you reopen Settings during
the same app session. **Discard changes** restores the saved provider and model options.
Use **Save settings** to switch chat to the provider in the form. A Groq key
entered into the masked field needs to be saved before closing Settings.

If the saved Groq key is unavailable at startup, Raphael keeps the provider and
model visible and prompts for a key. Save the key and then save model settings
to resume chat. The key remains in Windows Credential Manager for the same
Windows user. The authenticated settings response exposes its availability as a
boolean and never includes its value.

## Provider transport

HTTP is allowed only on loopback. Remote origins require HTTPS and explicit
`allow_remote`; conversation generation additionally requires `allow_personal`.
The connection permission allows model discovery. If chat-context consent is
off for the selected hosted model, the composer shows the required setting
and the task API rejects new chat requests before creating a turn. The
provider selection and discovery remain available while chat is paused.
Unstructured conversation, file and recalled-memory context is conservatively
treated as PERSONAL. Explicitly classified SENSITIVE/SECRET requests are not
admitted remotely; this is not universal detection of sensitive free text. Configured
credentials are blocked in prompts/results, including recognized JSON-escaped
representations. Pattern detection is defensive, not universal secret detection.
Changing the endpoint in the desktop clears remote/personal consent checkboxes.

Transport pins validated DNS addresses, preserves TLS identity, disables proxies
and redirects, caps bodies and imposes an overall async deadline. Private LAN
servers, custom authentication headers and OAuth are not supported by this provider.

## Automatic and manual discovery

Automatic discovery runs at startup and after provider/endpoint changes when
enabled. Refresh performs manual discovery. Both use authenticated
`POST /settings/model/discover` with provider settings; they do not start servers,
download models or perform inference. Test connection currently checks this same
discovery contract, not task competence or generation speed. An unreachable
Ollama endpoint or malformed model list returns a plain, actionable message.
Settings shows discovery errors for the provider being edited. Chat shows
connection errors for the active provider. Unexpected probe exceptions still
return a generic error.

The model field also accepts a manually entered ID. Refresh preserves it even if
the server does not list it. Compatible settings can be saved when `/models` is
unsupported; the first generation request then establishes whether that ID works.
Discovery cannot establish tool capability or context limits from IDs alone.

**Test agent** sends two harmless, synthetic requests to the selected model and
checks whether it uses a date tool and a lookup tool, then answers from their
observations. The authenticated `POST /settings/model/agent-check` route does not
change the saved provider or use personal files, web content or conversation data.
It is triggered only by the operator's button; hosted providers may charge for
the requests. Passing 2/2 is a narrow tool-use smoke result, not a guarantee of
research quality or task success. Only one readiness check runs at a time.
The desktop displays the score alongside the model ID. Listing/discovery remains
a separate connection check.

Subagent, evidence-review and fallback model IDs are independently configurable
within the selected endpoint. Fallback switches after provider failure or exhausted
malformed/truncated-output repairs, once per configured model, within the existing
shared budgets. It cannot change tool authority or replay an executed action.
Provider updates are atomic; running turns and their descendants retain their
provider/options snapshot. This is bounded recovery, not a learned model ranking.

Compatible APIs can select JSON-object, JSON-schema or prompt-only output guidance.
Server support varies; runtime validation always remains mandatory. Generation
uses `max_completion_tokens` for Groq and `max_tokens` for other compatible APIs,
along with temperature and Top P. APIs requiring different
reasoning-specific parameters need an adapter. Ollama-only Top K/repeat/thinking
options are not forwarded as arbitrary vendor extensions.

For known HTTP 400 output rejections, the runtime uses its bounded output
repair budget. The UI reports a fixed explanation. Provider error bodies and
failed generations stay out of the chat and logs. Authentication and access
errors use their own fixed messages.

## Live output and observability

Ollama NDJSON and compatible SSE text can update an ephemeral live draft. Tool
arguments stay buffered until the completed response passes normal validation.
Structured JSON/review calls are not shown as drafts. Text is held back for
configured credential representations, and retained deny-only MCP privacy guards
survive revocation for the turn. Unknown guard bounds disable drafts. Late and
cancelled callbacks cannot publish. Drafts are unverified, are not transcript or
journal records, and disappear when the request ends. The desktop polls
`GET /tasks/{id}/draft`; it is not an HTTP SSE subscription.

Settings exposes inference attempts/usage and learning feedback. File completion
checks can be configured there; APIs also accept expected SHA-256 and a bounded
reference-free, non-regex JSON schema. These prove declared properties, not general
semantic correctness. A separately selected review model is still model judgment.

## Memory and context

The current short-term/long-term layers, management controls, Markdown export and
read-only Obsidian integration are specified in [MEMORY_AND_OBSIDIAN.md](MEMORY_AND_OBSIDIAN.md).

`agent.remember` proposes an exact quote from the current root user message.
It requires human approval through ToolRunner. Accepted facts become unverified,
locally stored GLOBAL memory and can be recalled in later conversations. They are
not automatically cloud-synced; approved hosted inference is still subject to the
provider's personal-context consent. Skills,
preferences and memories never authorize work. Automatic factual promotion and
general self-learning are not implemented.

Compaction prioritizes up to sixteen recent user decision records, including
middle-of-history decisions, before ordinary chatter. Excerpts remain incomplete
and original records remain available; this is not a guarantee of perfect recall.
Skill files use bounded handle-validated reads for both discovery descriptions and
loads. Scheduler ties use a persisted host-owned enqueue order, not random IDs.

## Selected-file checkpoints

`POST /tasks` accepts optional `checkpoint_paths` (at most sixteen relative files,
each at most 64 KiB of UTF-8 text). The desktop has corresponding file controls.
Snapshots live in the local execution-context store and are not inserted into model
context or returned by the listing API. Credential/database/repository paths,
Windows path aliases and protected canonical/opened targets are rejected; detected
credential content is not backed up. Existing task retention also retains snapshots.

`GET /tasks/{id}/checkpoints` lists metadata. Explicit
`POST /tasks/{task}/checkpoints/{checkpoint}/restore` creates a separate operator
task, waits for normal terminal approval and executes fixed restoration code only
through ToolRunner and the configured Docker backend. Private stdin is bound to
the approved action's digest; payload bytes are not command arguments or shared
staging files. Changed-since-seal files are refused. Completion is independently
checked, and uncertain work retains its conversation lock.

Stop other work editing the selected file before restoring. Checks are optimistic,
not a filesystem transaction against concurrent external writers. Restore covers
selected regular file bytes and mode; it does not restore ownership, ACLs,
timestamps, directories or arbitrary workspace/command history.

Docker uses the backend's nonroot Linux UID for bind permissions; Windows or a root
backend uses UID/GID 65534. Root execution, extra host mounts and host fallback are
not enabled. Configure an installed immutable image containing Python for restores
and Git for Git tools. No image is downloaded or daemon started by the runtime.

## Search and verification

Optional [terminal MCP](TERMINAL_MCP.md) configuration in Settings offers read-only
or writable workspace access and approval for each command. It uses the installed
Docker image and does not add host-terminal or network permissions.

Set `AI_ECO_SEARCH_ENDPOINT` to an operator-configured SearXNG base URL with JSON
enabled to use its `/search?q=...&format=json` endpoint. Queries are preserved and
engine-ranked public source URLs are returned as observed snippets. A configured
provider failure is explicit; it does not silently switch to another provider.
Without this option, existing HTML/news fallback search remains available with its
documented reliability limits. Neither server discovery nor startup is automatic.

CI includes real Docker and provider-settings browser checks. A separately
triggered `Live agent quality gate` workflow downloads its selected local test
model on the CI runner and requires all seven synthetic tasks to pass. It preserves
failures as artifacts; branch protection and release publication are not configured
by these files. Local results and unexecuted checks are recorded in CURRENT_STATUS.

Protocol references: [OpenAI models listing](https://developers.openai.com/api/reference/resources/models/methods/list)
and [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create).
