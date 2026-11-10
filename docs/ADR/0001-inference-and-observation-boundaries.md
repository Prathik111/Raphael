# ADR: Separate resource control, observation freshness and side-effect replay

Status: implemented; environment-specific validation is recorded in CURRENT_STATUS.

The conversation loop owns decisions, an inference service owns request/resource
lifecycle, and ToolRunner exclusively owns executable dispatch. Resource budgets
are shared through trusted cancellation context; child synthesis cannot consume
the root finishing allowance. Token estimates remain explicit estimates.

Side-effect replay and observation freshness are different contracts. Writes and
external MCP actions keep exact-action durable reservation. Explicit host-owned
observation tools may allocate fresh durable identities after current authorization,
but unknown prior work still blocks refresh. Mutation reservation is transactional
across connections. Model IDs and skill text never select either contract.

Child sessions persist a parent/identity/tool ceiling. They cannot become root
sessions by changing the endpoint used to continue them. Operator artifact criteria
are bounded independent checks, never executable model-generated tests.

Process lifetime supervision is insufficient for arbitrary-code filesystem safety.
The process provider therefore refuses it. An explicit local container provider
implements the supported command contracts without a host fallback. Git inspection
also requires containment because repository configuration can invoke programs.
These decisions deliberately favor unavailable execution over falsely advertised
containment. Real engine/OS verification remains required.
