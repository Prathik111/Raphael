# AI Ecosystem Desktop (Gate 20 shell)

React + TypeScript + Tauri 2 shell over the local Python agent runtime.

Backend architecture controls and limits are in [RUNTIME_INFERENCE](../docs/RUNTIME_INFERENCE.md).
Terminal/Git actions require an explicitly configured local Docker backend and an
installed immutable Linux image; process supervision alone now refuses those
actions. The runtime does not start Docker or pull images automatically. New
inference status, completion criteria, checkpoints and learning-feedback controls
are available in Settings. Native provider streams update an ephemeral unverified
live draft; the desktop polls these updates. See
[provider setup](../docs/PROVIDER_CONFIGURATION.md) for exact contracts and limits.

- UI talks to `http://127.0.0.1:8765` (see `src/api.ts`).
- The UI never executes tools, decides permissions, or persists credentials.
- Python runtime (`src/ai_ecosystem/interface/`) is authoritative.

Run (requires Node 20+ and a Rust toolchain):

```sh
npm install
npm run dev     # Vite dev server for the webview
npm run tauri dev
```

## Model provider settings

Open **Settings** from the sidebar to configure the Python runtime endpoint and the Ollama provider. Use **Test connection** beside the Ollama endpoint to check availability, or **Refresh** to reload installed model tags. Failed checks display an error; Save also verifies connectivity before applying settings. The selected model and generation parameters are applied by the runtime to Ollama's native `/api/chat` API. Only Ollama is selectable in this version; LM Studio, llama.cpp, and hosted-provider fallback are not enabled by the desktop settings.

Defaults: `http://127.0.0.1:11434`, temperature `0.7`, top-p `0.9`, top-k `40`, repeat penalty `1.1`, context `8192`, and max output `1024` tokens.

Settings also offers separate **Subagent model** and **Evidence review model**
choices; blank uses the main model. **Tool mode** selects automatic/native calls
or one-action JSON for models with unreliable native tooling. Small models still
need live evaluation; a successful connection test does not establish tool quality.

## Conversations

Chat retains every sent message and assistant reply in a durable conversation.
The desktop launcher checks for the conversation API before reusing a backend;
rebuild the desktop and restart it to load these changes.
Follow-ups reuse its history; New chat starts another conversation. Expand a tool
observation to inspect its result. The sidebar reports observed website domains
and running/configured subagents. Finalized messages and ephemeral native-stream
drafts are polled separately. Stop requests cancellation. If tool work may continue, the conversation
stays locked; inspect external and child work before choosing **Continue after
checking unresolved work**. That action records your inspection and does not
retroactively mark the failed turn successful. See
[Conversation runtime](../docs/CONVERSATION_RUNTIME.md) for contracts and limits.

Ollama accepts localhost/loopback endpoints. OpenAI-compatible providers support a
local or HTTPS API base, automatic discovery, manual Refresh and manual model IDs.
Hosted conversation requests require remote and personal-context consent. The API
key field is an environment-variable reference, not a credential value. Set that
variable in the backend environment and restart the backend. Endpoint changes clear
consent checkboxes. Changes take effect after **Save settings**. Discovery checks
listing availability, not task quality; manual IDs work without a listing endpoint.

## Backend startup from source

Install the project environment from the repository root with `uv sync` (or create `.venv` and install with `.venv/Scripts/python.exe -m pip install -e .`). The desktop prefers this environment before trying system Python commands, so activating it in the launching terminal is unnecessary. Restart the desktop after rebuilding for launcher changes to take effect. Startup failures show the log location (`%APPDATA%/AI Ecosystem/backend.log` on Windows). Installed builds still need an available Python runtime and dependencies; this change does not bundle Python.

## Slow Ollama responses

Settings includes **Request timeout (seconds)** (default 180, maximum 600) and **Thinking** (off by default). Raise the timeout for slow model loads; lower context/output length if generation is too slow. A successful connection test checks discovery, not inference speed. Timeout errors do not mean Ollama has stopped processing the request. Desktop result polling waits up to 15 minutes, then instructs you to check the conversation again without cancelling it.

## MCP tools

Open **Settings → MCP tools** to discover existing server configurations, choose a
community preset, or enter a local command/Streamable HTTP endpoint. Save, review,
then enable a server to discover its tools. Local commands run with your account's
access; package launchers may download software. Calls appear in an **Approve once /
Deny** panel, and successful external text results appear in chat. Discovery alone
never executes a server. OAuth-only hosted servers are not yet supported.

Run `uv sync` from the repository root and restart the backend/desktop after updating
to load the MCP SDK and new API routes. See [MCP documentation](../docs/MCP.md) for
configuration locations, supported schema limits, and the OS sandbox limitation.

## Memory and Obsidian

Settings → Memory configures short-term retention, enables saved knowledge,
shows working/saved records, and supports clear/forget/Markdown download. Connect
an existing local Obsidian vault for read-only search and notes; exact note excerpts
can enter long-term memory after approval. See
[memory setup and limits](../docs/MEMORY_AND_OBSIDIAN.md).

## Terminal MCP setup

Settings → MCP tools offers the bundled terminal with read-only or writable
workspace permissions and approval for each command. It requires the configured
Docker backend and an installed pinned Linux image. See
[terminal setup and limits](../docs/TERMINAL_MCP.md).
