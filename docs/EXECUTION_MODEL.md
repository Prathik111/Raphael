# Execution Model

## Production conversation lifecycle

Each turn refreshes bounded recent/working/saved-memory context. Working notes
persist per conversation until expiry/clear; model notes cannot create global
facts. Runtime memory projection records are excluded from durable compaction
summaries. Vault read/search/import use registered scoped tools; only approved
exact excerpts become unverified long-term snapshots. Operator configuration
never authorizes model-selected roots. See MEMORY_AND_OBSIDIAN.md.

The optional built-in terminal MCP uses the same exact approval and durable
`terminal.execute` identity as direct argv execution. Its owned stdio server
verifies a private signed receipt and invokes Docker through ToolRunner with a
read-only or writable workspace mount. Transport/cleanup uncertainty retains the
normal conversation lock. See [TERMINAL_MCP.md](TERMINAL_MCP.md) for setup and limits.

The desktop now uses `goal + durable transcript -> next model action -> schema /
privacy / authorization / approval -> ToolRunner + durable ledger -> observed
result -> next model action -> evidence review / answer`. The model can refine
its approach after each result; it does not generate a mandatory whole-task DAG.
See [CONVERSATION_RUNTIME.md](CONVERSATION_RUNTIME.md) for limits, tool protocols,
child scope, context management, receipt labels and API contracts.

Tool uncertainty is structured and propagates from descendant to parent. A failed
or interrupted turn with uncertain work stays locked until explicit operator
reconciliation. Startup never automatically retries its side effects. A successful
call to another target cannot hide a failed action. Transcript writes precede
execution, but private/out-of-scope tool arguments are redacted before recording.
Repeated read requests reuse explicitly dated-in-context observations rather than
re-executing ledger-reserved actions. No-progress detection reserves tool-free
synthesis, and uncertainty blocks later calls within the same batch. These are
orchestration controls; they grant no tool permission. Search queries now retain
the legacy bounded, task-grounded formulation step on the conversation path.

The production inference/request/observation contracts are further specified in
[RUNTIME_INFERENCE.md](RUNTIME_INFERENCE.md). Model stages share parent/child
resource accounting with root-only finishing headroom. Fresh trusted observations
are distinct from side-effect replay; new reads reauthorize, uncertain reads do not
automatically retry. Write reservation is atomic across DB connections. Optional
operator artifact criteria must pass before success. Arbitrary command and Git
inspection execution require an explicitly configured isolated container; process
supervision is not accepted as a filesystem boundary.

Provider settings update atomically and each turn/descendant keeps a snapshot.
Generation can show an ephemeral unverified draft; partial tool calls never run.
Selected-file checkpoints are explicit task inputs. Restore creates a separate
operator task, requires ordinary terminal approval, uses the configured container,
checks the sealed content hash and verifies restored bytes before completion.
Late/uncertain restore work retains the conversation lock. This does not undo an
arbitrary command or establish isolation from concurrent external writers.

## Legacy plan/DAG execution lifecycle

```text
Goal
 -> understand/context
 -> structured plan
 -> validate plan
 -> build TaskGraph
 -> capability/risk analysis
 -> policy/authorization
 -> approval if required
 -> reserve durable action identity
 -> execute via ToolRunner
 -> observe external state
 -> verify
 -> recover/replan/escalate if needed
 -> persist/audit/memory
```

## Plan contract

A plan is a typed set of steps. Each step has an identity, description, dependencies, tool requirements and completion/verification information. The validator rejects malformed plans, unknown tools and invalid dependencies before graph execution.

Never convert free-form model text directly into a shell command and execute it.

## DAG execution

`TaskGraph` represents dependencies. `ParallelExecutor` submits only ready work and can execute independent nodes concurrently. The executor delegates actual tool invocation to `ToolRunner`.

Failure policy can stop dependent/unstarted work while allowing explicitly independent work to continue when configured. State transitions must represent what actually happened.

## Step deadlines

Each step can have a timeout/deadline represented through a child cancellation token. The token can be shared with cooperative handlers and sandbox workers. A deadline does not prove termination for arbitrary in-process Python code.

## Durable action identity

An action is semantically identified from stable task/tool/argument information. The purpose is to prevent replay and duplicate side effects across retries/restarts. Model-generated IDs may be useful correlation IDs but must not be the sole idempotency key.

## Tool execution

Registered tools expose metadata and schemas. The runner is the mandatory choke point for authorization and execution. Filesystem/git operations apply root confinement; terminal operations have stricter execution policy and network defaults.

## Verification

Verification occurs after execution and evaluates observable facts. Appropriate strategies can inspect artifacts, filesystem state, command/test results, or other domain-specific evidence. The verifier can return a negative or inconclusive result; the orchestrator must not turn uncertainty into `COMPLETED`.

## Recovery

Failures are classified before retry/replan. Retries are bounded and should not automatically repeat permission/security failures. If execution may still be active, recovery must account for that uncertainty before starting conflicting work.

## Crash/restart behavior

Persisted execution context, graph state and action records allow the runtime to reconstruct what was known before a crash. On restart, unknown/in-flight operations require reconciliation; the system must not assume that process death means the external side effect was rolled back.

Closing the desktop requests cancellation through the managed backend's private
pipe. Accepted workers and requests have a bounded window to finish cleanup.
When that window expires, the launcher can terminate its managed process tree.
Any uncertain tool or descendant work still requires reconciliation.

## Execution state truthfulness

Use these distinctions consistently:

- completed: desired operation executed and accepted by verification
- failed: operation completed/terminated with a known failure
- cancelled: cancellation requested and work did not proceed, or the execution boundary can prove termination
- timed out: deadline exceeded; do not imply underlying work was killed unless proven
- inconclusive: available evidence cannot establish success/failure
- recovering: runtime is actively reconciling/retrying/replanning

## Adding a new executable operation

Implement it as a registered capability, define its input/output contract, assign risk/capabilities, route it through policy/authorization and `ToolRunner`, establish an execution boundary, add verification, add adversarial tests, and document the trust assumptions.
