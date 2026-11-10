# Short-term memory, long-term memory and Obsidian

Raphael separates conversation working context from saved knowledge. All memory
and vault content is untrusted data. It never authorizes tools, changes policy or
establishes a verified fact by itself.

## Short-term working memory

The durable conversation transcript and compaction summary retain chat history.
In addition, `agent.note` saves up to twelve keyed working notes in the current
conversation. Use stable keys such as `goal`, `decisions` and `next` to update a
note. Each note is at most 2,000 characters, defaults to a 24-hour lifetime, and
can survive a backend restart and conversation compaction. Settings permits
retention between one and 168 hours, disabling the layer, or clearing this chat's
working notes. Shorter retention applies to existing notes during retrieval.
Expired notes are removed lazily when that conversation's working store is read;
there is no background purge guarantee for unopened conversations.

The runtime automatically projects recent user context and a bounded selection of
working notes into each turn. The model can maintain notes as work progresses;
Raphael does not invent or automatically promote model-generated notes to global
facts. `agent.recall` can retrieve matching working notes after compaction.
Runtime-owned memory projections are excluded from persistent conversation
summaries and refreshed each turn, rather than replaying prior injected memory as
current. Original chat messages, prior summaries and historical tool arguments
remain durable; expiry/clear is not deletion of the chat transcript.

Working notes use bounded records in SQLite's existing metadata table, keyed by a
host-derived conversation ID. Models cannot specify another conversation in the
tool's arguments. A child uses its own session and persisted tool ceiling; it does
not gain parent/global write access from a memory tool. Shared inference/context
budgets still apply. Prompt projection is valid bounded JSON, not sliced memory
records that can silently lose their provenance/trust labels.

## Personal preferences and long-term saved knowledge

Personal memory is a use of the global long-term store. The separate preference
profile holds structured defaults, while personal memories hold user statements.
Enable **Automatically save personal preferences** under Settings → Memory,
then choose **Save memory preferences**. The setting starts off and requires
long-term memory. It applies to new root chat submissions.

The runtime recognizes a limited set of standalone statements covering response
length, tone, format, units, and programming language. Examples include
“I prefer concise answers.”, “I prefer metric units.”, and “My preferred
programming language is Python.” An admitted turn saves the exact statement
before inference if capture was enabled at submission and remains enabled.
The latest statement in each category replaces the previous automatic record.
A durable sequence marker prevents older queued statements from restoring a
preference after it is forgotten.
Saved preferences are available across chats even when the new question shares
no keywords. Settings labels these records and provides the same Forget control
as other saved memories. Turning off capture stops future automatic saves.

The operator setting authorizes only this deterministic handling of the current
root user's submitted text. The model cannot select arbitrary facts for this
path. The runtime checks credential guards, stores unverified preference data,
and excludes the records from automatic cloud sync. Broader saved statements
continue through the approval path below.

**Automatically save long-term facts** is a separate setting under Settings →
Memory. Enable it and choose **Save memory preferences**. It accepts standalone
statements such as “I use Windows 11.”, “I’m learning Python.”, and “I use
PostgreSQL.” Eligible categories cover operating systems, programming languages
being learned, code editors, shells, databases, and development tools. Each
category accepts a fixed list of values. The newest automatic record in a category
replaces its previous value, and Forget prevents older admitted turns from
restoring it. As with preferences, capture requires opt-in at submission and
execution and occurs only after the root turn enters the queue.

These records retain the original statement as unverified long-term context.
The runtime matches the category and value to related questions across chats.
Settings labels automatically saved facts and lets the operator forget them.
Sensitive statements, temporary requests, quotes from other sources, and inferred
facts fall outside automatic capture.

`agent.remember` proposes an exact quote from the current root user's message.
Normal HIGH-risk approval through ToolRunner is required. Accepted statements are
unverified GLOBAL memory in the existing scoped MemoryStore, with source and
timestamps; they persist across conversations/restarts until forgotten or expired.
They are not automatically cloud-synced. Native context retrieval is keyword-based,
not vector/semantic search, and only a bounded selection is injected. There is no
automatic factual promotion, unlimited/perfect recall or autonomous consolidation.

Settings → Memory shows up to fifty saved global memories, supports forgetting
individual records and downloading one as Markdown for manual use in Obsidian.
Disabling long-term memory stops automatic saved-memory context and model writes;
the operator can still view/forget stored records. Forgetting does not delete the
original chat or an Obsidian source note, erase prior summaries, or make an ongoing
turn unobserve data it already received. Start a new turn/chat for fresh projection.
Memory lifetime is enforced during retrieval/conflict matching/cloud listing, not
only when an explicit purge happens.

## Obsidian vault connection

Under Settings → Memory → Obsidian, enter the absolute folder of an existing local
vault and choose **Connect read-only vault**. No plugin, Obsidian API key, package
download or Obsidian process startup is required. This adapter reads Markdown files
directly. There is no automatic home-directory scan or vault selection. Disconnect
revokes future reads; previously observed chat content remains historical data.

Discover tools with `agent.tools` when the task needs notes, then:

- `obsidian.status` returns the current enabled state and opaque vault identity.
- `obsidian.search` searches note names/text and returns at most ten excerpts with
  paths, hashes and observation timestamps. It reports scan/result truncation.
- `obsidian.read` reads a vault-relative UTF-8 Markdown note up to 64 KiB, preserving
  frontmatter, tags and `[[wikilinks]]` as text. Nothing embedded in a note executes.
- `obsidian.import` proposes one exact excerpt (at most 2,000 characters) for
  long-term memory. It requires operator approval and a root conversation. The
  saved unverified snapshot records its note hash, source identity and observation
  timestamp. Later note edits are not synchronized automatically; reread the note
  for current information.

The connection is read-only: it does not create, edit, rename or delete vault
notes. Markdown download is a separate explicit operator action; place the file
into the desired vault yourself. Vault edits/automatic bidirectional sync and
Obsidian application/plugin automation are not implemented.

## Boundaries and limits

Vault configuration is authenticated operator state, persisted in SQLite metadata.
Model arguments cannot choose the root. Each request binds an opaque configuration
identity; reconfiguration/disconnect invalidates it. The saved directory identity
is checked at access and within bounded file snapshots. Raw/canonical/opened paths
must remain confined to the selected root. Hidden files/folders (including
`.obsidian`), non-Markdown files, traversal, Windows device names/ADS/path aliases
and hardlinked notes are refused. Symlink targets escaping the vault are refused.
Resolved network/UNC paths and remote/unknown Windows volumes are unsupported.
Bounded handle checks currently rely on Windows handles or Linux `/proc` and fail
closed where unavailable. They do not make the filesystem transactional against
arbitrary concurrent external writers or constitute a universal OS sandbox.

Search bounds enumeration to 1,000 entries, 256 entries per directory, depth
twelve, and 200 examined Markdown files per request; files too large/private or
inaccessible are skipped. No whole-vault content index or embedding is persisted.
The selected vault must be a folder whose Markdown content the operator permits
Raphael to access. Heuristic secret detection is not universal sensitive-text
classification. Hosted inference still requires destination/personal-context
consent; this feature does not add stronger per-note hosted-data classification.

Knowledge arguments/results check current and retained invoking-turn credential
guards before ToolRunner output events, including after provider switches or MCP
revocation. Missing privacy guards fail closed. Guard context is host-owned,
inherited as deny-only knowledge by children, and grants no permissions. Stored
memory remains part of the existing local SQLite/backup trust boundary; this
feature does not add database encryption.

## Operator interfaces

Authenticated routes: `GET /memory?session_id=...`, `POST /settings/memory`,
`POST /memory/clear` (session_id), `POST /memory/forget` (memory_id), and
`GET/POST /settings/obsidian`. They manage configuration and local memory records.
There is deliberately no direct API route for executing vault read/import tools;
agent operations pass normal schema/privacy/scope/policy and ToolRunner controls.

The storage and preference layers also support a project scope. Desktop chat
currently supplies a single `default` project. The user-facing project workspace,
project membership for chats, shared project instructions and file grouping are
roadmap work.

See CURRENT_STATUS.md for executed tests, coverage and external-integration limits.
