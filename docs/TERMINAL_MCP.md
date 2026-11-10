# Approved terminal MCP

Raphael includes an owned stdio MCP server for Linux commands inside the configured
local Docker backend. No community terminal package or host shell is installed.

## Setup

1. Start Docker Desktop with its Linux engine. Install a trusted immutable image
   containing the programs your tasks need. Raphael never pulls images itself.
2. Start the backend with `AI_ECO_SANDBOX_BACKEND=docker` and
   `AI_ECO_SANDBOX_IMAGE` set to the installed image's `sha256:` ID or pinned
   `repository@sha256:` digest. Set these in the environment before starting the
   desktop/backend; restart an already running backend to apply them. The workspace
   is the backend's configured workspace directory, not every directory on the PC.
3. Open **Settings → MCP tools → Terminal (built in) → Configure**. Select the
   workspace permission and save the disabled server. Enable it after reviewing
   the permission. Enabling without the Docker backend fails closed.
4. Ask Raphael to perform a workspace terminal task. Review the command, working
   directory and timeout in the chat's approval panel; choose Approve once or Deny.

Read-only permission mounts the workspace read-only. Workspace-write permits
creating, changing and deleting workspace files after approval. Both modes block
network access, use a nonroot container user, drop capabilities, keep the container
root read-only, bound memory/processes/output and clean up named containers.
Writable temporary container storage is not persistent workspace access.
Permissions belong to this server; other existing tools retain their own policies.
Change permissions by disabling, editing and enabling again.

## Action and approval contract

The public MCP tool is `execute`, registered dynamically as
`mcp.<server>.<revision>.0_execute`. It accepts a nonempty argv `command`, an optional
workspace-relative `cwd`, and an optional `timeout_s` between 1 and 90 seconds.
Programs must exist in the selected Linux image. Shell syntax needs explicit
`["sh", "-c", "..."]` arguments and the same exact command approval. Host PowerShell,
arbitrary host mounts, networking, custom environments and caller-supplied stdin
are not exposed by this server.

Enabling is not a blanket execution grant. The outer ToolRunner performs schema,
privacy, scope, risk/policy, exact human approval and durable replay reservation.
The bundled connection then adds a private signed receipt bound to the task,
runtime call ID, exact argument digest, short expiry and single-use nonce.
Receipts and session keys are not model tool arguments, approval payloads or
persisted configuration. The key is injected into the owned server environment,
removed from its environment at startup and never forwarded to Docker commands.
Isolated Python startup (`-I`) prevents workspace imports shadowing trusted server
code. The server verifies the receipt and repeats schema validation through its own
ToolRunner before Docker execution. Unsigned, changed, expired and replayed
requests are denied. This channel is owned by Raphael; it is not an unauthenticated
general terminal server for arbitrary MCP clients.

The registry owns CRITICAL/arbitrary-code metadata and the canonical
`terminal.execute` action identity. Reconnects, server aliases and permission
changes do not reset replay protection for the same task/action/arguments.
Result trust is captured from the owned connection, not mutable current server
configuration. Container exit/output/cleanup results are returned as observations;
an exit code is not independent proof that the user's goal was achieved.

## Limits and failure handling

MCP deadlines/cancellation and forced server/process shutdown may interrupt result
delivery before cleanup can be established. These paths report uncertainty and keep
the conversation locked for operator inspection; reconnecting does not reconcile
or replay the action. Inspect actual files/processes/containers before using the
existing reconciliation control. This is not transactional rollback or universal
protection from container/kernel/Docker-daemon vulnerabilities. Do not mount a
workspace containing files you do not authorize the selected server to read.

Tests cover signed receipts, schema validation, permission selection, stable replay,
replacement during result delivery, startup import isolation and real stdio calls.
The real-engine tests are opt-in with `AI_ECO_TEST_DOCKER_IMAGE`; CI defines the
Docker job separately. See CURRENT_STATUS.md for executed results and unavailable
checks; CI configuration alone is not proof of a passing run.
