# TOAS Capabilities

Status: CURRENT
Normative Scope: implemented operator/runtime behavior
Task Link: `516` (doc-truth model guardrails)

## Purpose

This document describes what TOAS can do now from an operator perspective.

It focuses on current behavior and constraints, not implementation chronology.

## Core Operating Model

TOAS is built around:
- a configured transcript working file (`.toas/session.md` default via `session.transcript_path`)
- `.toas/events.jsonl` as default append-only durable canonical state (legacy root `events.jsonl` fallback when present)
- `toas step` as one-layer consequence resolution

Key model properties:
- no hidden autonomous loop
- branching by explicit parentage and lineage selection
- durable separation between message events and non-message records

Terminology guardrails (current usage):
- `cli`: operator command surface (`toas ...`) and argument/dispatch handling.
- `runtime`: semantic execution ownership (frontier resolution, runtime_step consequences, policy application).
- `host`: session-owned stdio transport process (`toas host ...`) used for persistent local interaction lanes.
- `daemon`: optional RPC transport/service process (`toas daemon ...`) for runtime requests.
- `async`: execution mode/lifecycle shape (`step --async`, `watch`, `cancel`), independent of whether transport is host- or daemon-routed.
- Extended glossary: `docs/terminology.md`.

## Durable Record Surfaces

Message-event surface:
- `id`, `parent`, `role`, `content`, `metadata`
- optional provenance for source classification (`user_authored`, `llm_generated`, `user_correction`, `adopted`)

Non-message durable surfaces:
- control records (`jump`, `head`, `anchor`)
- tool records (`tool_request`, `tool_result`)
- model-call records (`llm_call`)
- operator command records (`command_request`, `command_result`)
- config override records (`config_override`)

## Automatic Hot-Journal Rollover

TOAS automatically manages the physical `.toas/events.jsonl` hot journal with
`storage.hot_journal_limit_mb` (default `4`, measured in decimal MB). Set it
to `0` to disable automatic rollover; it is available in project config under
`[storage]` and as `/config set storage.hot_journal_limit_mb <nonnegative-int>`.

At the end of a fully durable step, TOAS compares the hot file against an
effective threshold. On overflow it seals the whole hot file as the next
zero-padded segment, for example `.toas/segments/000001-events.jsonl`, and
creates a hot journal for future appends. When the step has an active branch,
the new journal starts with copies of its message prefix and attached policy
and state records. Sealed segments are immutable. The combined logical history
omits the marked copies and retains the original records in source order.

The threshold includes a transient anti-thrashing floor for the active
transcript. When the newest successful `llm_call` supplies usage,
TOAS uses:

```text
max(configured hot-journal bytes + carried prefix bytes,
    16 × (request input tokens + generated response tokens))
```

The factor allows for ordinary event JSON framing such as IDs, metadata,
timestamps, parentage, and fields. It is not an implicit tool-output retention
allowance: model-excluded full tool results belong in explicitly managed
external files. The floor is not persisted; a later successful small
seed/handoff successor replaces the previous large round-trip measurement, so
the configured size can again cause a seal.

Journal rollover is storage lifecycle only. It does not compact, alter, or
select the working transcript and does not invoke `:ToasContinue`; continuation
remains an explicit operator-controlled transcript operation.

## Step And Frontier Resolution

`toas step` resolves one frontier layer at a time.

Observed resolution behavior:
- non-callable user tail: eligible for model generation
- callable tail (user or assistant): eligible for execution
- execution and generation are intentionally separate consequences

Projection behavior:
- stdout emits newly produced consequences only
- result-style outputs project as `## RESULT` blocks
- historical content is not re-echoed during ordinary step output

## Command And Transcript Surfaces

Primary CLI surfaces include:
- session creation: `toas new [slug] [--edit] [--lf]` prints the new dated file path without changing the default session. Pass that path as `--session <path>` to `step` or `offline run`, or use `--edit` in Vim, gVim, Neovim, or VimR.
- stepping: `toas step [--session <path>]`, `toas step N --offline`, `toas offline [run|resume|status]`, `toas step --async`, `toas watch <run_id> [--offset <n>] [--follow]`, `toas cancel <run_id>`
- replay harness: `toas replay-script <script_path> [--output <path>] [--dry-run]`
- lineage/inspection: `toas heads`, `toas head`, `toas jump`, `toas transcript`, `toas llm-input`, `toas history`, `toas ancestry`, `toas diff`, `toas graph`, `toas reasoning [message_ref]`, `toas spill telemetry [events_path] [--json]`, `toas index rebuild`, `toas stitch [events_path] [--output <path> | --in-place] [--no-backup]`, `toas scrub [events_path] [--needle-file <path>] [--needle-env <VAR>] [--needle-stdin] [--focus-head <head_id>] [--export-restep <path>] [--drop-malformed] [--apply | --output <path>] [--force] [--no-backup]`
  `toas history` is the bounded root-to-head lineage view; `toas heads` is the compact leaf-set view over the selected history graph.
- intent inspection: `toas intents`, `toas outline [path] [--stdin] [--depth <N|all>] [--json] [--turns]`. The outline folds observed assistant intention tails into source-line-linked turn ranges (default depth 2). When no intention tails are available, it falls back to individual turn summaries. `--turns` always shows individual turns. It is a read-only projection of the supplied transcript, including unsaved editor content via `--stdin`.
- prompt surfaces: `toas prompts [prefix]` browses assets and
  `toas prompt <ref> [--mode <direct|mimic>] [--constraint <name> ...]` renders an asset
- continuation: `toas session continue [--handoff <message_id>]` and Vim
  `:ToasContinue [--handoff <message_id>]`. See the
  [continuation guide](compaction-projections.md#continue-from-a-recorded-handoff).
- session host lifecycle: `toas host serve [--owner-pid <pid>] [--session <path>]`, `toas host stop [--workdir <path>] [--owner-kind <editor|shell>] [--owner-id <id>]`
- parallel control plane: `toas board [--json] [--workdir <path>] [--local]` shows attention, active, ready and idle surfaces alongside an explicit `Scope:` line (`observer` object in `--json`) naming which process supplied live runs (`local CLI + journal`, `daemon RPC + journal`, or `session host + journal`). It joins hot journal `surface_bind` aliases, optional `coordination_state` records, and durable `run` lifecycle records (checking `host_pid` liveness to distinguish live cross-process runs from orphaned starts after an unexpected exit) with the observed process's in-memory run table. When attached to the owning host or daemon, the active slot holder carries `[host slot]` (`holding_host_slot=true`) while queued runs render as `waiting <duration>` (`execution_state="waiting"`) naming what they are waiting for without triggering false `idle` stall warnings; when projecting unattached journal runs from `events.jsonl` across multiple active surfaces on the same live `host_pid`, the board flags that those runs are serialized in that host and require attaching to the host for live slot ownership. When a `toas daemon` endpoint is active and neither `--local` nor `TOAS_RPC_MODE=off` is set, `toas board` queries the daemon's run table; otherwise it runs locally. Async editor hosts (`toas lsp`, Vim), `toas offline run`, and multi-turn CLI `toas step N` runs record `session_path` and `host_pid` in `events.jsonl` so any terminal or editor board on the workspace can observe them. Each host permits one active run per normalized `session_path`.
- daemon RPC transport: `toas daemon start|stop|status`
- backend lifecycle: `toas backend start|stop|restart|status`. The [owning process](runtime-ownership.md#daemon-host-and-transport) holds the managed backend handle. A fresh local CLI cannot rediscover it.

### Inspect a workspace over MCP

Configure a trusted local MCP client to launch a stdio server with this command
and argument list. Use an absolute workspace path, or omit `--workdir` to pin
the server's starting directory.

```json
{"command":"toas","args":["mcp","serve","--workdir","/path/to/workspace"]}
```

Launch grants the client access to the board, every eligible saved transcript,
their contents, paths, run details, recorded claims, and bounded policy-gated
tool dispatch in the pinned workspace. Trust the workspace, its daemon and local
writers. The server assumes the workspace layout stays stable during each read.
Closing stdin stops the server, cancels active server-owned runs, and terminates
active child processes.

The server uses [MCP 2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)
with one UTF-8 JSON-RPC message per line. After `initialize` and
`notifications/initialized`, clients can read resources (`resources/list` +
`resources/read`) and call tools (`tools/list` + `tools/call`). Each resource
read returns one text item. Repeat the read after saving an edit, or list again
to discover new files. There are no subscriptions or resource templates. A
missing or unadvertised URI returns `-32002`.

| Example URI | Text content |
| --- | --- |
| `toas://board` | JSON from the same observer selection as `toas board --json` |
| `toas://session/.toas/session.md` | Saved UTF-8 Markdown including original line endings |
| `toas://outline/.toas/session.md` | JSON from `toas outline .toas/session.md --json` |
| `toas://claims/.toas/session.md` | JSON with the recorded branch and its active claims |

Discovery includes regular, single-link `.md` files directly under `.toas/`
with parseable TOAS main turns. For a second transcript, choose its own listed
URI, for example `toas://claims/.toas/other.md`. Use the exact advertised
percent-encoded spelling. The server selects from this directory's entries,
rejecting symlinks, traversal, other directories and arbitrary file paths.
Empty templates, unsaved editor buffers and custom locations outside this
directory are outside discovery.

The claims view aligns saved main turns against the hot journal, including
successor boundaries. `head` identifies the last agreed message or is null
when none matches. `aligned_turns` counts the agreed prefix out of
`total_turns`. `complete` means every saved main turn agrees.
`ambiguous` means equally good matches disagree on message identity.
`claims` maps claim IDs to `text` and `authority` from recorded deltas on the
agreed lineage, including inherited claims. An unstepped edit can shorten
the prefix. A draft with no match has an empty map.

Check `observer` on each board. A reachable daemon contributes its live runs.
Local fallback sees journal runs and reports its visibility limits. All board observers and MCP claims read the published hot journal without repairing
staged rollover files. A pending carryover remains invisible until recovery.

### Dispatch bounded work over MCP

`toas mcp serve` exposes three workspace-pinned, policy-gated tools alongside
the read-only resources:

| Tool | Role | Notes |
| --- | --- | --- |
| `toas_offline_run` | Submit one bounded local model run (`task`, optional `session_path`, optional `max_turns` in `1..8`, default `4`) | Requires valid `.toas/policy.py` (or workspace-confined `runtime.policy_module`) before execution |
| `toas_run_status` | Poll live or durable journal state for a `run_id` | Returns run status, live worker turn count when available, assistant summary and any pending Layer-3 human-review `block` payload |
| `toas_cancel` | Cancel an active run owned by the current `toas mcp serve` session | Refuses to cancel unowned runs started by CLI, daemon, or other processes |

Admission and execution fail closed when human authority would otherwise be
bypassed:

- **Workspace policy is mandatory**: `.toas/policy.py` (or a regular,
  non-symlink, single-link `runtime.policy_module` inside the pinned workspace)
  must exist and load cleanly. Missing, unreadable, symlinked, or escaping
  policies fail closed and write a durable `block` (`block_kind="authorization"`,
  `decision.error_kind="policy_unavailable"`) to `events.jsonl` and `toas://board` without invoking the model.
- **No implicit human authority**: MCP runs execute with `policy_gated=True` and
  pinned workdir confinement. Explicit human mechanisms (`$ ...`, `USER /run`,
  slash commands, `/approve`, `/decision allow`, `/shell allow`, `/env use|set`,
  `/state`, `/step N`), session shell grants, transcript environment overrides,
  writes to `.toas/` outside `.toas/scratch/`, `toas_offline_resume`, and
  automatic continuation are disabled or rejected.
- **Explicit human review on block**: When a model tool call is denied by
  workspace policy, the run pauses (`status="blocked"`), emits a durable Layer-3
  block record observable via `toas_run_status` and `toas://board`, and leaves
  resolution to an explicit human `toas offline resume <block_id> ...` decision
  on the CLI. Resuming a policy-gated block preserves `policy_gated=True` and
  `pinned_workdir` confinement across subsequent turns, authorizing only the
  single explicitly approved command decision when `--reply allow` is used.
  Keep polling the same run ID and reading `toas://board` on the original
  connection. Both views follow the journal after resume. A second pause
  supplies its own block ID. The CLI owns the continuation and the MCP
  worker's turn count applies only to its own attempt.
- **Bounds and clean teardown**: `session_path`, when given, must name a clean,
  unblocked, non-symlink `.toas/<name>.md` file (otherwise a fresh
  `.toas/mcp-<run_id>.md` file is created). Closing stdin triggers server
  shutdown, cancelling active server-owned runs and killing active child
  process groups before recording `cancelled`.

Session command surfaces include:
- `/help`
- `/prompt` (canonical selector)
- `/prompts` (compat alias)
- `/concept-graph` emits an assistant summary of concepts and relationships
  and records a Markdown artifact
- `/compact [--verbose]` emits an assistant handoff for adoption before
  explicit continuation. The verbose form also emits the prompt.
  [Compaction and continuation](compaction-projections.md)
- `/model`, `/endpoint`
- `/env show`, `/env list`, `/env profiles`, `/env use PROFILE [--scope session|workspace|user]`,
  `/env unuse PROFILE [--scope session|workspace|user]`,
  `/env set KEY VALUE`, `/env unset KEY`, and
  `/env path prepend|append DIRECTORY` for subprocesses on this transcript,
  layered over `[[shell.environment.profiles]]` and `[shell.environment] active`.
  [Session environments and continuation](compaction-projections.md#session-environments)
- `/config` (`show`, `set`, `unset`, `restore`, `load`, `save`, `endpoint`, `target`, and `secret` subcommands)
- `/intent` (`list`, `current`, `set`, `status`, `note`)
- `/coordination declare <procedure> <step> <surface> <status> <summary>` and
  `/coordination show [procedure]` for explicit, append-only coordinator-state
  assertions and read-only cohort/exception inspection. Each current row
  shows its declared needs, blockers, and evidence references when present.
- `/extract [--verbose] [--shape <auto|yaml|shell|json|python|mixed|diff|original>] [index]` previews or
  materializes assistant candidates. `auto` and `shell` render compact shell
  shorthand where its fields fit. Candidates with additional arguments or
  execution/result controls use YAML, preserving `cwd`, `env`, `timeout_s`,
  spill limits, and per-call continuation flags in the executable proposal.
  `json`, `python`, `mixed`, `yaml`, and `diff` flip staged tool-call views
  (including lossy `replace_block` -> `apply_patch` unified-diff conversions
  with explicit `[WARN]` lines naming any dropped or approximated fields), and
  `original` restores the exact durable pre-conversion staged assistant turn
  from `events.jsonl`. `toas flip-view [view]` and Vim `:ToasFlipView [view]`
  expose the same view-flipping seam in-place (cycling views when called with
  no arguments). With `--line N`, Vim's cursor or an LSP code action, the edit
  targets only that main turn. A channel or a turn split by a channel cannot
  be rewritten there. Without `--line` the CLI uses the flippable frontier or
  the latest assistant turn. A single editable retry can switch between
  JSON, Python and YAML while keeping its pending work intact.
  After a shell allowlist denial, the user turn (including an
  unchanged auto-staged command or YAML block) cycles through `run`,
  `grant-session`, `grant-workspace`, and `edit`; `.toas/policy.py` executable
  grant denials cycle through `run`, `bounded`, and `edit`. Choose `bounded`
  explicitly to retain assistant limits. The edit view exposes the first selected
  operation for direct user execution and keeps the remaining references
  within the selected range. Flipping an unchanged edit back to `run` or
  `bounded` restores the full selection. Changes to the edit require a
  new step or manual revision.
- `/stage bravo.p1` emits a user `/run bravo.p1` reference. Run it to execute
  that plan against the current workspace. A control run projects its results
  under `## TOAS:USER` so the model can see the refreshed observation.
  Use the turn handle from the assistant heading or the prefix of a result
  such as `bravo.p1.o1`. Unstamped turns use the configured namespace and
  count substantive turns, skipping results and controls. Duplicate handles
  require a unique stamp. A bare `/run bravo` selects all plans in the turn.
  Omitting the handle keeps the latest prior assistant as the source.
  `pN` selects one plan, `pN.oM` selects one operation and `oM` abbreviates
  `p1.oM`. Negative indices count from the end. Adding `..` selects the rest
  of the assistant proposal, including later plans. A failed selection produces
  one editable operation, including in a multi-operation `json exec` fence.
  Remaining references cover only the unexecuted part of the selection.
  Shell calls use direct user authority. Use `/run bravo.p1 --bounded` to
  authorize commands for this run while keeping assistant workspace and
  timeout limits. The editable retry is user-authored. Each remaining
  reference retains `--bounded` when selected, including after another failure.
- On a user `/run` turn, use `toas flip-view`, Vim `:ToasFlipView` or the LSP
  code actions to cycle through `json`, `python`, `mixed`, `yaml`, `diff` and
  the original reference. Choose `run` or `bounded` explicitly to change
  authority. The visible `Editing /run ... (view)` heading retains
  the selector and authority. Keep it with the edited plan when stepping.
  Edits cycle through the materialized views. Returning to a reference is
  available while the plan matches the source. Replace the whole body with
  the desired `/run` command to discard edits and start over.

Session/transcript selection precedence for `step` surfaces (normative):
1. explicit request/session override (`--session`, RPC payload `session_path`/`session`)
2. host default session path (`toas host serve --session ...`)
3. durable selected surface mapping (`surface_select` + `surface_bind`)
4. effective config transcript path (`session.transcript_path`, including durable config overrides)
5. fallback default `.toas/session.md`

Both `step` and `step_async` RPC requests accept the session path or host
default above. Supply a path for a bound surface. Only `step_async` accepts
unsaved `session_text`.

An async start chooses its transcript once in the requested workspace. The host
uses that path for duplicate checks, the board, every turn and recovery.
Selecting another surface affects later starts. Unsaved editor text supplies the
content for the chosen path. A channel command that writes to the transcript,
such as `/abridge`, writes to the transcript being stepped.

A host or daemon accepts concurrent runs on distinct surfaces and executes one
step at a time per process. On the live control-plane board, the run holding the
host execution slot renders as `running` with `[host slot]`, while queued runs
render as `waiting` naming the blocking surface/run or request without emitting
false `idle` stall warnings. Watch, stream and cancel remain available.
Cancelling a waiting run records cancellation before any transcript or tool work
starts, while cancelling the slot holder lets a waiting run proceed. Synchronous
reads can wait for the active step. A competing synchronous step or session
continuation returns a busy error before execution. Retry after the active step
finishes. Relative or omitted workdirs use the host's starting directory.

With `toas step --async N` or Vim `:ToasStep N` for N greater than one,
exhausting the budget with work pending puts the surface under attention
as `turn_limit (N turn(s))`. The successful run record carries the executed
turn count in `turn_limit` alongside the recovery data. A single step or a
run that reaches quiescence shows ready after successful delivery.
Inspect `toas recover <run_id>` and adopt the transcript before stepping
again. Vim checks adoption on board jumps and steps. Use `:ToasRecover`
on a stale buffer.

Transcript lane semantics:
- `TOAS:USER` and `TOAS:ASSISTANT` are message lanes.
- `TOAS:CONTROL` is an operator-command lane for slash-command/frontier control work (for example `/help`, `/config`, `/prompt`) and is durable in history.
- `TOAS:CONTROL` content is excluded from LLM input projection; it is visible for operator mechanics/history but not treated as user/assistant model-turn content.
- `TOAS:CONTROL /run` carries user authority (same as `USER /run`, bypassing `.toas/policy.py` for shell/executable tools) and renders the assistant-authored plan's `### RESULT` under `## TOAS:USER` so adopting it exposes an uninterrupted `assistant proposal -> user RESULT` exchange in `toas llm-input`. Ordinary `TOAS:CONTROL` commands render acknowledgements/results under `## TOAS:CONTROL`.
- Non-executable `TOAS:CONTROL` turns project a blank `## TOAS:USER` turn.
- inert regions (`[[inert]]...[[/inert]]`, ```inert ... ```) dud command/call extraction in control lane the same way they do in user lane.

Inline transcript subchannels:
- An open `## TOAS:CHANNEL <kind>` block (`sidebar`, `help`, `meta`, optional `id=<name>`) with scoped `### TOAS:USER` / `### TOAS:ASSISTANT` inner turns (or unadorned initial preamble) claims the transcript frontier for both `toas llm-input` and `toas step` (sync and async).
- `sidebar` projects only the channel's own turns; `help` prepends the progressive-disclosure `channel/help-reference_v1` system seed with zero main-thread turns; `meta` prepends `channel/meta-observer_v1` plus the authored main prefix through the channel opening encapsulated in an XML-escaped `<transcript>` block.
- An unfenced slash command such as `/help config` in an open channel's
  `### TOAS:USER` turn runs through the operator command registry. The
  consequence renders as a scoped `### RESULT`, and the command request
  references the channel's durable USER turn.
- Channel turns persist on channel-scoped graph lineages (`channel` / `channel_kind` metadata) without polluting main-thread `llm-input` or `list_heads`; closed channels (`## /TOAS:CHANNEL`) are ignored by main-thread `toas step`, `toas llm-input`, and directive extraction.
- Explicit `id=<name>` channels whose prior turns exist only in sealed rollover segments refuse continuation before inference rather than silently colliding under `n0`.

Transcript/history projection guardrails:
- `step` is transcript-first: the operator-edited working transcript remains the
  authoritative frontier input for progression.
- `toas transcript` is intentionally asymmetric with `step`: it reconstructs a
  usable transcript projection from durable history when the working transcript
  is absent, stale, or intentionally discarded.
- future reviews should not treat that asymmetry alone as drift; the important
  fidelity seam is whether durable message content round-trips coherently
  between transcript reconciliation and later transcript reprojection.
- history-backed transcript reprojection and fresh step-time transcript-shaped
  projection share transcript marker/escaping primitives, but they do not need
  to share one top-level renderer because fresh projection may include
  transient/result material that is not just durable message history rendered
  again.

Callable action schema supports canonical fields and legacy aliases:
- canonical fields: `operation`, `params`, optional `intent`
- legacy aliases: `tool_name`, `args`/`arguments`, `intention`
- shell payload guard: reject mixed `argv` + `command`/`cmd` in one call

Native function responses are harvested into this same editable action lane.
OpenAI-compatible JSON and streaming responses retain call ids, names, argument
JSON, and call order; Gemini's normalized calls use the same ingress. A
call-only response does not require assistant prose, and reasoning stays separate.
Generation stages the requests as an editable `json exec` fence with a delimiter
longer than any backtick run in its body (set `extraction.native_call_view = "python"`
to opt into a tool-dependent `python exec toolset=toas` view that extracts
multiline bodies—using `trailing_newline=false` on the inert block header when a
body does not end with `\n` and `diff` syntax for `apply_patch`—into sized
`inert` `<lang> block_id=` fences referenced with `ref(...)`, alongside an
auxiliary read-only `diff inert preview=replace_block` fence for multiline
`replace_block` edits). That preview stays inert during `toas step` and never
silently overrides authoritative `block_id=` operands, so edit `block_id=`
operands or `diff inert block_id=` (`apply_patch`) directly. Set `extraction.native_call_view = "mixed"` to stage
file writes as `<lang> write path=...` and replacements as an inert search
block plus `<lang> replace path=... search=...`. The raw write/replace body
can omit its final newline with `trailing_newline=false`; this is independent
of the replacement tool's `ensure_trailing_newline` file setting. Calls that
cannot be represented with exact typed arguments (including raw payloads with
nested callable YAML or literal carriage returns) use an active JSON fence.
Other tools also use JSON. A later ordinary step executes the adopted fences
in source order under assistant capability policy and records one request
batch. Plain `json` fences remain
inert, and historical staged YAML and authored callable YAML still work. When native calls win a mixed response, competing text stays visible in an inert
block. Malformed accepted native batches stage no requests, and incomplete
native streams fail generation.
Original text and native calls remain in `llm_call.response`, including minimal
trace mode. With native schemas active on a supported chat target, TOAS projects
native tool results directly from the working transcript's `### RESULT` (or
`## RESULT`) turns using the provider protocol (`role: tool` on OpenAI Chat
Completions, `function_call`/`function_call_output` on OpenAI Responses, and
`functionCall`/`functionResponse` retaining provider correlation fields on
Gemini REST). Within the original attempt, explicit result tags take precedence
over position. A named run uses the full source address, so `bravo.p2.o1`
and `bravo.p3.o1` identify different calls. Unqualified runs number results
within the step, including a preceding grant. Untagged results follow
transcript order. Keep the tags when dropping a result from the middle
of an attempt so the later results stay with their calls. Operators can
edit result bodies or supply results by hand.
TOAS resolves an initial `/run` against the adopted assistant plans.
For example, three calls in one JSON fence use `p1.o2` for the second call.
Three separate mixed-view fences use `p2` for that call.

The original call and its outcome stay together. TOAS fills the remaining
provider slots with `Not selected for this run.` outside the chosen range,
`Not executed (stopped at earlier failure).` for the selected tail after
a visible failure, and `No result in the working transcript.` when the
transcript leaves the cause unknown. A later retry, grant, `/run` or
independent USER command and its results appear afterward in ordinary text.
This includes a successful
retry with identical arguments and any promoted remainder. Inspect both
with `toas llm-input --envelope` after adoption. Batches with no `### RESULT` turns, mutated assistant
plans, unadvertised tools, or non-native lanes stay in ordinary text projection.
Full model-call trace shows the actual request messages. With text actions enabled, literal XML in response text has its own
harvester. Malformed `<tool_call><function=<lang> exec ...>` misfires
(outside protected fences and `[[inert]]` spans) normalize into executable
Markdown fences at generation time while keeping raw model text in
`llm_call.response`, and existing assistant misfires can be diagnosed on step
or repaired into a runnable fence via `/extract`.

### Choose which model actions may stage

In ordinary conversation, `capability_advertisement.lane` selects what a new
prompt teaches and which native schemas the request offers. Set
`extraction.model_tool_acceptance` independently for the next model reply.

| Acceptance | Native calls | Text actions |
| --- | --- | --- |
| `both` (default) | Stage even if unsolicited | Stage only when no native calls arrived |
| `native` | Stage even if unsolicited | Keep inert |
| `text` | Record and ignore | Stage through ordinary text extraction |
| `none` | Record and ignore | Keep inert |

Text includes raw and fenced YAML, JSON and toolset calls, XML, executable
and file-operation fences, including healed proposals and loose command
fallback. The normal extraction rules apply within the winning lane. When
native calls win, even a malformed batch excludes the accompanying text.
Suppression appears in the assistant turn. Ordinary prose remains readable.

To inspect native suggestions without staging actions, use this configuration
with a compatible chat target and visible tools.

```toml
[capability_advertisement]
lane = "native"
native_tools = ["read_file"]

[extraction]
model_tool_acceptance = "none"
```

For a text-only backend use `lane = "text-callable"` and
`model_tool_acceptance = "text"`. Use `lane = "none"` and
`model_tool_acceptance = "native"` to accept unsolicited calls without offering
schemas. Existing `prompt.ingress`, `native_tools` and `native_echo` combinations
still govern advertisement when `lane` is absent. A rejected request keeps
its shape. Change settings and step again to try a different lane.

Use `/config show extraction.model_tool_acceptance --sources` to inspect the
effective setting. A target can override the endpoint, which can override the
global value. `toas step --preview-request` shows the planned settings.
`--preview-response` shows the raw response and, when different, the projected
frontier. The journal records `llm_call.payload.tool_acceptance` with mode and
source and `native_tool_advertisement.request_fields` with the provider fields.
An empty object means no native fields. Gemini REST sends
`toolConfig.functionCallingConfig.mode = "NONE"` when schemas are absent.
Neither that mode nor an ignored native batch qualifies a result for native
correlation. A matching text action retains text provenance.

Acceptance applies to newly generated conversation turns. Direct operator
commands, explicit edits and already staged plans use ordinary execution
policy. State packets, inline channels and delegated workers have their own
response contracts.

When CLI `stdout` is redirected, piped, or captured (`not sys.stdout.isatty()`),
synchronous `toas step` suppresses raw live model output (`TOAS_STREAM_STDOUT=1`)
just like shell progress so captured output contains only the single canonical
adoptable turn (including ordinary replies, unsolicited native calls under
`lane = "none"`, channel replies, and state steps). Interactive terminals
(`sys.stdout.isatty()`) with `TOAS_STREAM_STDOUT=1` retain live provisional
deltas when `model_tool_acceptance = "both"` and no native tool schemas are
advertised; native advertisement and restricted acceptance defer direct terminal
stdout until arbitration. Provider SSE streaming (`runtime.streaming_mode =
"enabled"`) and typed async/editor callbacks (`on_llm_answer_delta` /
`on_projection_delta`, `:ToasStep`, `toas lsp`) remain active and reconcile
replacement projections cleanly.

## Tooling And Execution Capabilities

Built-in tool layer includes bounded model-addressable capabilities such as:
- shell execution (`exec` direct-argv with unadvertised `shell` alias, plus `shell_script`, bounded by grants/policy)
  - Use `argv: [git, log, --oneline, "-10"]` with `cwd: nested-repo` for a
    single inspection. A leading `cd` in `argv` fails validation. For a command
    chain, use `shell_script` with an authorized script. A retry adopted into
    a USER turn runs with direct user authority.
- file and search/edit helpers (`read_file`, `search`, `find`, `replace_block`, `apply_patch`, `write_file`, `replace_range`)
- structure and echo helpers (`get_structure`, `code_survey`, `echo_block`)
- read-only `env` inspection with `action: list` for profile names and selection
  scopes or `action: show` for effective settings before executable bindings.
  The model view omits values and paths, follows active visibility and requires
  a resolved execution scope. See [session environments](compaction-projections.md#session-environments).
- capability introspection (`capability_help`) for compact topic/tool detail during active runs
- procedure invocation (`procedure`) for reusable named multi-step repo workflows
- executable Markdown fences (`bash exec`, `python exec`, `replace`, with `cwd=`, `stdin=`, `out=`, `err=`, `append_out=`, `append_err=`, `timeout_s=`, `continue_on_error=`, and `max_lines`/`max_bytes`/`max_line_length` bounds)
  - plain single-token `<language>` fences (` ```bash `, ` ```python `, ` ```json `, ` ```yaml `, ` ```rust `, ` ```sql `, etc.) can also activate via a leading comment directive matching `^(?:#|//|--)\s*toas:\s+<directive>` on line 1 (or line 2 when line 1 is a `#!` shebang); the directive line is stripped before execution, materialization, or toolset parsing, while `inert`, `toas-output`, and passive metadata (`block_id=`, `source=`, `search`, etc.) stay inert and conflicting header+body markers fail closed
- A single valid top-level `yaml staged` fence in a `USER` turn is a deferred
  plan. Stepping promotes it to an editable `yaml` fence in the next `USER`
  turn without inference or executing its tools. Any active actions in the
  same turn run first; failure leaves the remainder staged. The next explicit
  step on the adopted promoted turn executes the plan. `python staged
  toolset=...` recovery fences promote the same way, preserving referenced inert
  blocks. Staged fences in `ASSISTANT` turns and inert user turns stay inert.
- In interactive chat, `continue_on_error: true` lets later calls in the same
  plan run after a failure. Recovery uses the results of that attempt. If a
  later failure stopped the plan, correct it first. Other failed calls remain
  visible in `markdown staged inert` blocks. Each successful retry promotes
  the next edit for adoption. Keep the staged blocks with the retry when
  appending it to the session. Completed calls stay in the results, and
  unattempted work follows the corrections in its original order. A separate
  authored plan keeps its own execution boundary. Offline assistant feedback
  follows `runtime.command_error_recovery`.
- configurable shell runtime (`[runtime] shell_runtime = [...]`) for shell scripts and user commands requiring shell syntax
- Quoted heredocs such as `cat <<'EOF'` and tab-stripping `<<-'EOF'` treat the body as literal data during assistant shell-command grant checks. The introducing command and commands outside the body still require grants. Terminators must match exactly (except leading tabs for `<<-`). Unquoted heredocs containing command substitutions or trailing backslashes require an explicit operator override or a quoted delimiter.

### Watch newly produced output for secrets

Set `TOAS_OUTPUT_WATCH` in the process executing the step. For a local shell
session, this example watches the current value of `SERVICE_TOKEN` and a
token format. The JSON contains references and patterns only.

```sh
export TOAS_RPC_MODE=off
export TOAS_OUTPUT_WATCH='{"refs":["env:SERVICE_TOKEN"],"patterns":{"service":"svc_[A-Za-z0-9]{24}"}}'
```

For daemon or host execution, set the variable and referenced environment
values before starting that process. Restart it after changing its environment.
Unset `TOAS_OUTPUT_WATCH` to disable the watcher. The executing process resolves
references in memory for each plan. A keyring reference uses
`keyring:service:username` and requires the Python `keyring` provider.

The default `"mode":"elide"` replaces literal matches and full, nonempty
Python regex matches with `[REDACTED]`. Use trusted patterns that match the
entire token. TOAS merges overlapping matches and reports the rule names.
Literal values must contain at least eight characters. For a short identifying
substring stored in the local keyring, use `"canaries":["keyring:service:prefix"]`.
A canary always blocks the whole result because the suffix may also be secret.
`"mode":"block"` applies that behavior to all rules. Missing references,
short values, malformed JSON and invalid rules withhold output and report a
configuration error.

The watcher checks captured tool output before result rendering, automatic
scratch storage and journal append. It checks command result text and freshly
expanded state file references. Watched shell streams buffer until completion
so a match split across progress chunks cannot leak. A blocked result records
the failure without staging the completed call for retry. The command may
already have changed files. Explicit `out=` and `err=` destinations, including
`out=scratch`, receive raw captured text. Treat these as private files.

The boundary covers new output text. Authored input, tool requests, prior
history, model credentials and explicit writes retain their usual semantics.
Use a separate rule for transformed or encoded text. Matching is per text
field and cannot join fragments across separate outputs.

### Script output attribution

Active script fences (`bash exec`, `python exec`, PowerShell and explicit
interpreters) accept two independent controls:

- `streams=separate` (default) retains distinct stdout and stderr.
  `streams=combined` connects both process streams to one pipe, retaining their
  write order subject to the child process's own buffering. The result retains
  one whole-script exit status. Use `out=` to capture the raw merged stream;
  `err=` is invalid in combined mode.
- `sections=auto` (default) recognizes a complete output line of the form
  `::toas:section <label>`. The nonempty label applies to subsequent lines until
  the next header in the same captured stream. `sections=off` keeps such
  lines verbatim. Output without headers retains its ordinary projection.
- `sections=xtrace` (for `bash exec` / `shell_script`) enables POSIX `set -x`
  with `PS4='+::toas:xtrace: '` without mutating stored scripts. Because
  POSIX `xtrace` writes to `stderr`, `sections=xtrace` implies `streams=combined`
  when `streams` is omitted and fails pre-execution with `streams=separate` or
  explicit `out=`/`err=` redirection. Nested `++...::toas:xtrace: ` traces and zero-output commands are omitted by
  default, silent `cd` updates tracked workspace-relative cwd, ordinary
  non-empty commands render inline prefixed by `$ <command>`, and immediately
  preceding assignment traces are shown as context (shell traces cannot
  distinguish inline environment prefixes from standalone assignments).
  Setting `show_silent=true` on the fence or `shell_script` call (or
  `shell.show_silent = true` in config) renders meaningful zero-output
  orienting commands (such as `mkdir`, `cd`, `touch`) inline as `$ <command>`
  in the outer fence in trace order while filtering shell control-flow/test
  noise (`for`/`select`/`case` headers, `[`/`[[`/`test`/`((...))`,
  `true`/`false`/`:`, `break`/`continue`/`return`) and never placing silent
  commands inside inner `kind=file` or `::toas:section` blocks.
  Live progress displays trace commands with `$ ` and indents nested traces.
  The captured combined stream retains its original trace markers. Recognized
  file readers (`cat`, `head`, `tail`, `sed -n`) render as nested
  `kind=file` inert blocks with `path=`, `line_start=`/`line_end=` (when
  bounded), inferred language, and `block_id=`. An ordinary two-stage pipeline
  from `cat <file>` into `head` (positive line count), `tail -n +N`, or
  `sed -n` with a contiguous line range also retains that file identity.
  Transformations, byte slices, redirections, and `|&` remain ordinary output.
  Explicit `::toas:section <label>`
  headers continue to work inside `xtrace` streams.
- Persistent role defaults live at `shell.user_sections` and
  `shell.assistant_sections` (`auto | off | xtrace`, both defaulting to `auto`
  so existing `streams=separate` workflows remain unaffected), plus
  `shell.show_silent` (`false` by default; applies when `sections=xtrace` is
  active and is ignored when `sections` resolves to `auto` or `off`). When
  `xtrace` comes from a role default and a fence specifies `out=` or `err=`,
  `xtrace` is automatically suppressed so redirected files retain raw output.

For example, a single stateful script can label its reads:

````markdown
```bash exec streams=combined
cd project
printf '%s\n' '::toas:section Configuration'
cat config.toml
printf '%s\n' '::toas:section Changes'
git status --short
```
````

The result has a dynamically sized outer inert `toas-output` fence holding
labeled inner blocks. Inner `block_id` values identify individual sections
and can be used with `stdin=` or block references. Spilled block references
retrieve the complete scratch payload, and a missing payload cannot be
substituted by its preview. Bounds such as `max_lines`
and `max_bytes` apply independently to each block. `max_blocks=20` is the
per-stream default; lower or raise it per fence. At the cap the final block
keeps remaining header lines as raw text, retaining the remaining output under
its own spill bounds. Redirection to files always saves raw captured text,
including authored headers. These are explicit report boundaries and do not
represent per-command exit statuses.

Imported file-like payloads (`read_file`, `$ cat`/`head`/`tail`/`sed -n` shorthand, `sections=xtrace` readers, and state-step file/slice expansion) project uniformly as `<lang> toas-output kind=file source=<source> potency=inert path=<workspace-relative-path> [line_start=<N> line_end=<M>] block_id=<id>` (with `line_start=`/`line_end=` for source bounds, distinct from spill preview headers which emit `lines=<range> of <total> mode=<mode>` on `.toas/scratch/<id>.txt`).

User-intent shell execution is distinct:
- explicit tail `$ ...` shorthand executes as user intent
- user-intent shell lane is recorded durably (`tool_request` / `tool_result` shape) but not constrained by bounded model shell policy
- multiline user execution is supported via tail-armed structured command forms

Shell-lane unification boundary:
- live async streaming/watch semantics are shared across user-intent and callable shell execution paths
- synchronous CLI suppresses live shell progress when stdout is captured or piped, so the complete stdout consequence can be adopted even by editors that merge stderr; interactive terminal and typed streaming retain live progress
- policy remains intentionally different:
  - callable `shell`/`shell_script` are bounded by grants/workspace validation
  - user-intent `$ ...` remains unbounded by that callable-policy layer
- `watch` mode semantics stay protocol-first:
  - `poll`: return output/events available now
  - `follow`: wait for progression until timeout/terminal
  - `toas watch RUN --follow` labels provisional text with `[progress]` and its
    rendered replacement with `[final transcript]`. A fresh completed watch
    prints the rendered result alone.

Shell grant policy:
- A transcript `/shell` command defaults to session scope. Its emitted
  declaration takes effect when adopted into the working transcript.
- Dedicated USER and CONTROL turns can carry declarations. TOAS folds them
  in transcript order and uses the resulting policy for inspection and bounded
  shell execution. CONTROL declarations stay out of model input.
- Standalone `--control` mutations use session history. Global, user, and
  workspace grants use their respective configuration files.
- Layers apply from built-in defaults, packaged baseline defaults (`asset:defaults.toml`), and opt-in packaged endpoint provider profiles (`asset:provider_profiles.toml:<name>`) through global, user, workspace, session, and
  transient policy.
- Windows and MSYS paths (`C:\...`, `C:/...`, `/c/...`, and UNC `\\server\share\...`, quoted when containing spaces or parentheses such as `"C:\Program Files (x86)\...\tool.exe"`) are parsed with literal backslashes on Windows in `/shell` / `Shell policy:` / `/workspace` / `/cd` controls, and match across backslash, forward-slash, and MSYS drive spellings.
- On Windows, bounded `shell` argv can launch a granted executable spelled as
  `/c/...`. TOAS converts the executable path for the native process launch
  and records the submitted argv in the journal.

### Branch-local model selection

Stepping `/model select TARGET` emits a `Model selection: target=TARGET`
acknowledgment. Selecting `ENDPOINT MODEL` also records `endpoint=...` and the
full API `model=...` so an automatically created target is recoverable after
an earlier transcript edit. Adopt the acknowledgment with the selection. A
complete declaration in a dedicated USER or CONTROL turn (including a copied
success result) is editable branch-local selection authority. Keep it when
correcting earlier dialogue to preserve the effective route without rerunning
the selection. A pending slash command, fenced example, or assistant text
does not select a route. Remove the declaration when branching away from a
selection, or step `/config unset llm.target` to relinquish a session choice.

Older success results can be retained alongside their original selection
commands. TOAS recovers a legacy discovery basename from the recorded exact
selection when available. If the exact route cannot be determined, repeat
`/model select ENDPOINT MODEL` using the full API model ID.

### Endpoint configuration across scopes

Use named TOML tables for endpoints. A higher-precedence file can override just
one field while inheriting the URL, credentials, and other configured routes:

```toml
[llm.endpoints.gateway]
base_url = "http://localhost:8080/v1"
api_key_ref = "GATEWAY_KEY"

[llm.endpoints.gateway.generation]
effort = "low"
```

From a USER or CONTROL turn, set a field with
`/config set llm.endpoints.gateway.generation.effort high`. Add `--scope user`
or `--scope workspace` to write to that file; session is the default. Inspect
winning values with `/config show llm.endpoints.gateway --sources` and remove
one scoped override with `/config unset llm.endpoints.gateway.generation.effort`.
`/config endpoint set gateway.generation.effort high` uses the same field
validation. `/config set llm.endpoints '{"gateway":{"notes":"local gateway"}}'`
applies a keyed JSON delta. `/models refresh gateway` records only the refreshed
model catalog fields for that endpoint in the session.

Use `/config endpoint remove gateway` to hide an inherited endpoint for the
session, or declare the following tombstone in a config file at the desired
scope:

```toml
[llm.endpoints.gateway]
__op__ = "unset"
```

Legacy `[[llm.endpoints]]` arrays still load as full catalog snapshots, including
historical journal updates. A scoped edit to such a file converts it to keyed
tables with `llm.endpoints.__replace__ = true`, preserving its previous snapshot
meaning. `/config save` also emits keyed tables with that full-snapshot marker;
ordinary new configuration files can omit the marker to inherit other endpoints.

## One-shot executable decisions

Run `toas decision --state-dir inbox start 1` to adopt a blocked assistant
`exec` (also spelled `shell`) and publish its review. Retry delivery with
`toas decision --state-dir inbox publish ID`. Reply with
`toas decision --state-dir inbox reply ID allow` or `deny`, then use
`toas decision --state-dir inbox adopt ID` and `toas step`. A USER turn can
also explicitly select a recorded operation with `/decision allow ID`.

The inbox and the offline packet's `decision.launch` show the selected
operation, working directory, resolved executable, profile names, matched
bindings, session keys and effective changes relative to the host. The
review hides environment values. Direct approval packets omit the raw
transcript tail. Authored text, tool requests, arguments and program output
can still contain sensitive data.

An approval attempts the selected operation once. TOAS compares the
prepared child environment and policy-visible overrides, including inherited
variables, unsets and PATH, using a salted digest in the denial record.
Only automatically injected `TOAS_HEAD_MESSAGE_ID` and `TOAS_TURN_ID`
vary with turn adoption. Explicit assignments to those keys are checked.
Changing the host or transport can change inherited settings. An adopted
reply also requires the original blocked assistant turn in the submitted
branch. `--force` cannot waive these checks.

If the launch changed or the record lacks evidence, submit the intended
assistant operation again and start a fresh decision. Review the new ID.
Reusing a failed or previously applied approval cannot launch it again.

## Offline Block and Resume

`toas offline run` drives bounded steps and adopts the resulting transcript.
Completing cleanly as quiescent (`succeeded` in `events.jsonl`) or reaching
`--max-turns` without errors or blocks (`turn_limit`) exits 0; execution,
generation, or interruption failures exit non-zero. When execution needs an
operator decision, it records a block, emits a JSON packet to stdout unless
`--quiet` is set, and exits 2. Use `--sink PATH` to save the packet locally or
`--notify-cmd COMMAND` to deliver it on the command's stdin.

`toas offline status` lists pending blocks. To deliver a reply from a fresh
process, run `toas offline resume BLOCK_ID --reply allow` or use `deny`
for an executable grant. The first accepted reply consumes that block.
Subsequent replies naming that block exit 1 with an already-resolved error.
`--expire-after SECONDS` sets an expiry at run time. Resuming an expired
block or one with an edited paused transcript requires `--force`.

## Runtime Modes And Transport

`TOAS_RPC_MODE` controls local vs daemon-routed behavior:
- `off`: CLI-local execution path
- `auto` (default): prefer daemon endpoint when present, fallback local on RPC errors
- `on`: force RPC attempt first for routed commands, with explicit fallback paths

Transport/runtime surfaces:
- daemon-backed async run/watch/cancel
- Unix socket and Windows transport support
- [`toas lsp`](helix-lsp.md) serves live Markdown buffers over stdio with concurrent per-URI runs, per-workspace `toas host` isolation, document-targeted `toas.step`, `toas.stepHere`, `toas.recover`, `toas.boardStep`, `toas.cancel` and `toas.continue`, `toas.board` (`workspace/executeCommand`), `toas/controlPlaneSnapshot` + `toas/controlPlaneChanged` for thin editor UIs (including the VS Code / Antigravity **TOAS Control Plane** sidebar TreeView), turn navigation, branching at the cursor and staged view changes. Hints and hover follow the aligned transcript prefix. After a prompt edit, an unchanged reply can show a labeled earlier-submission candidate from the same surface. Ambiguous answers offer recovery commands in hover.
  With multiple open documents or detached runs, commands require the target URI.
  Editor rollover validates the saved transcript and binds the successor to its
  matching recorded handoff, even after another transcript advances.
- Vim, gVim, Neovim, and VimR persistent channel editor integration (`vim/plugin/toas.vim`: `:ToasStep`, `:ToasStepAsync`, `:ToasWatch`, `:ToasCancel`, `:ToasContinue`, `:ToasBoard`, `:ToasChannelFolds`) as transport optimization, supporting concurrent per-buffer runs, disk-first background completion, and a non-disruptive read-only `:ToasBoard` control-plane vsplit. `toas edit` and `toas new --edit` inject the invoking installation’s bundled plugin and command when the selected editor is `vim`, `gvim`, `nvim`, or `vimr` (adding `--nvim` and `--cur-env` for `vimr`). `:ToasRecover [run_id]` reattaches a paused watcher or restores a completed step in the current buffer.
- `:ToasOutline [depth]` toggles a read-only, syntax-highlighted vertical sidebar over the current transcript. Use `<CR>` or `o` to jump to the selected source turn, `+`/`-` to change depth (`1`, `2`, `3`, `all`), `t` to switch turn/outline views, `r` to refresh, `gf`/`Ctrl-]` for file navigation, and `q` to close. It refreshes and synchronizes cursor position in normal mode, pausing automatic updates while editing or streaming. Outline and recovery checks use the persistent host or daemon when available. Older or unavailable transports fall back to the CLI. No journal write is required.
- bounded offline stepping (`toas step N --offline`) with `runtime.command_error_recovery` (`"offline"` default, `"enabled"`, `"disabled"`), permission-pause handoff via local decision inbox/waiter, and Layer-3 block-and-resume (`toas offline [run|resume|status]`) with durable block/resolution/notification records, `--notify-cmd` hooks, `--expire-after` expiry, and `--force` override for expired blocks or edited paused transcripts
- Skill delegation (`delegate_skill`) starts a separate inference conversation using the active model route and curated context. It defaults to read-only tools. Set `write_enabled: true` and list `allowed_tools` explicitly for bounded edits or `exec`, subject to parent workspace grants, shell grants and skill policy. Workers run under independent `max_turns`, `max_tokens` (output-token budget narrowed against skill frontmatter and parent `generation.max_tokens` without escalation), and in-flight `timeout_s` budgets, and propagate parent async-run cancellation to active requests and subprocesses (`completed`, `blocked`, `failed`, `cancelled`, `timed_out`) without silent retries or parent transcript corruption. By default work happens in the current workspace. To isolate edits, provision a separate worktree (for example `jj workspace add <path>`), authorize its directory through the parent workspace policy, and specify `workspace: <path>` in the call. The worker returns the execution workspace, touched file-tool paths, worker-declared outputs (including shell artifact paths), and optional `.toas/delegations/<run_id>.jsonl` trace. Review the handoff in that workspace before integrating. Worker subprocesses retain the parent executable policy and cannot invoke the TOAS CLI through ordinary inherited execution. Initial inference messages omit parent turns; filesystem readable scope is independent.
- route-specific native tool and prompt configuration in `toas.toml`, using sparse endpoint and target tables. For example:

  ```toml
  [llm.wire.native_lanes.endpoints.openai]
  lane = "native"
  native_tools = ["read_file", "echo"]
  ingress = "native"

  [llm.wire.native_lanes.targets.openai-reasoning]
  native_call_view = "python"
  model_tool_acceptance = "native"

  [llm.wire.native_lanes.targets.openai-text]
  lane = "text-callable"
  native_tools = []
  ingress = "text-callable"
  model_tool_acceptance = "text"
  ```

  The route IDs refer to the endpoint and target catalog. Unspecified values inherit the operator configuration, then the selected endpoint, then the selected target. The effective `lane` takes precedence over `ingress` when rendering a new prompt; the provider function tool selection remains constrained by the operator's visible-tool policy. Set `native_call_view` to `json`, `python`, or `mixed` for newly staged native calls. Existing transcript content remains authored; use `/prompt` or `toas prompt` to render a new seed for the selected lane if needed. Inspect the configured tables with `/config show llm.wire.native_lanes --flat`.
- configurable outbound HTTP `User-Agent` (`llm.wire.user_agent`, `llm.wire.user_agents`, `TOAS_LLM_USER_AGENT`, and opt-in provider profiles such as `opencode-go`)

Async primary-surface ownership and cutover controls:
- `step` (sync):
  - ownership-first local by default
  - `--stdin` and `--control` always execute locally (never daemon-routed)
- `step --async`, `watch`, `cancel`:
  - local-first lifecycle surfaces in current architecture
  - In default `local` mode, `toas step --async` provisions or reuses a detached
    local session host (`toas host serve --endpoint ... --detached`, recorded in
    `.toas/session-host.json` while refusing shell attach if an active
    editor-owned host holds the workspace) so the run survives the launching CLI
    process, records its live `host_pid` in `events.jsonl`, and remains
    reachable for fresh `toas watch <run_id>` and `toas cancel <run_id>`
    commands (with durable journal fallback once the host exits after idle
    timeout, or explicit orphaned-run diagnostics if the host died mid-run). Use
    `toas host stop` to stop a shell host explicitly.
  - rationale: the default async path uses the local host. RPC remains an explicit transport choice.
  - backend mode selector:
    - `TOAS_ASYNC_BACKEND_MODE` (env) overrides config
    - `runtime.async_backend_mode` (config) fallback
    - default `local`
  - diagnostics:
    - async command status lines include `backend=<mode>`
    - when active session-host state is resolved, diagnostics include `host=<host_id>`
  - strict local cutover guard:
    - `TOAS_ASYNC_LOCAL_STRICT_GUARD=1` enforces explicit "local backend not implemented yet" exits when backend mode resolves to `local`
    - default unset/off allows the current local runtime path; explicit RPC opt-back remains available through backend mode selection

### Vim live shell time limits

During an async run over the persistent channel, both user and assistant
shell commands support these normal-mode mappings and commands.

| Default mapping | Vim command | Effect |
| --- | --- | --- |
| `<leader>t` | `:ToasDoubleTimeLimit [run_id]` | Doubles the time remaining when the action is accepted. Each press uses the latest deadline. |
| `<leader>T` | `:ToasRemoveTimeLimit [run_id]` | Removes the time limit from the running shell command. It can finish on its own or be cancelled with `:ToasCancel` (`<leader>x`). |

The commands use the active run when you omit `run_id`. Vim reports the updated
time remaining, the absence of a time limit, or the run's terminal status. If
the command already timed out, Vim reports that and preserves its timeout result.

## Background step recovery

### After losing the editor host

Keep the buffer and its RUN marker. From the workspace root run
`toas board --local --json`. Match the transcript path and `run.run_id`
against the marker. The board shows the current row per surface. Use the
marker ID for an older run. Check each transcript independently.

- **Delivery stopped.** In Vim, `:ToasWatchHealth` can show
  `transport=lost terminal=0` with a stale producer sample. If the owning
  host still has the run, try `:ToasRecover` in that buffer to reattach.
  A fresh process cannot replay the live stream.
- **Completed.** A sibling can be `ready` with `run.status=succeeded`
  on the same board. Check `toas recover <run_id>` for that sibling.
  Compare the submitted command and result. If the buffer still holds
  the command, use `:ToasRecover <run_id>` there before stepping.
  Board readiness describes the run. The recovery comparison tells you
  whether the buffer already contains the result.
- **Outcome unknown.** An `orphaned` row under attention means the board
  found an unfinished run and its recorded process is gone. The start
  remains in the journal. A partial answer or a running marker can
  outlive the host. Try `toas recover <run_id>` with the interrupted ID.
  If it finds no completed transcript, keep the partial text and inspect
  the command's effects before deciding to retry.
  Check the target file, process or external service directly. A shell
  append can survive host exit even when both tool records are absent.
  `toas history` shows one lineage and may display only the sibling.
  If the command already took effect, reconcile the buffer with that
  evidence before continuing. Repeating the original command can apply
  the effect twice.

### Comparing and exporting a completed step

For a successful background run with a completed transcript, recovery data
in the terminal `run` record includes the session path, submitted text and
rendered outcome. Usually TOAS stores the input once and the appended
result as a suffix.
A consumed directive can require a separate completed transcript. This
retains unsaved text and result-only projections at the cost of repeating
the submitted prefix across runs. Newlines are normalized to LF and secret
setting lines use the usual redaction. Legacy runs, cancelled or failed runs,
and runs without a completed transcript have no recovery payload.

- Open a transcript in Vim and use `:ToasRecover [run_id]` or choose
  **TOAS: Recover completed step** in an LSP client. A matching input or an
  empty saved RUN region with the correct ID can be replaced in memory.
  An already present result is left alone. Divergent edits, a partial stream
  or text below a saved marker require manual review.
- The editor checks the hot journal for the latest recoverable run on that
  surface. A reopened transcript can still contain an executable command.
  Vim checks the live buffer before writing or truncating it for
  `:ToasStep`, `:ToasStepAsync` or `:ToasStepHere`. If the input matches a
  completed run, use `:ToasRecover` before continuing. A failed comparison
  stops the step. For `:ToasStepHere`, a draft below the cursor can hide
  a match, so Vim also checks the submitted prefix when the full buffer
  diverges. An ordinary CLI step always takes its input from the
  submitted transcript and may repeat a command on a stale file.
- From the workspace root use `toas recover <run_id>` to print the completed
  transcript, or `toas recover --session .toas/a.md` for the latest available
  run on that path. These scan logical history, including archived segments.
  To compare unsaved or divergent text, redirect the export to a new file
  and review it before merging. Recovery itself writes neither the session
  nor the journal.
- `--json` reports `available` without comparison text, `none` for a missing match,
  or `ready`, `adopted` or `diverged` when comparing a session. Use
  `--json --stdin --session <path>` to compare live text against the hot
  journal. The response includes the completed transcript when available.

## Prompt And Generation Surfaces

Prompt system capabilities:
- file-backed prompt library with versioned assets
- first-class composed template assets (for example under `session-start/templates/*`) rendered through the same `toas prompt`/`/prompt` surface
- short prompt ref aliases (`code-fences`, `default`, `state-swe`, `state-triage`) accepted by `/prompt`, `toas prompt`, and `session.bootstrap_prompt_ref`
- prompt browsing and explicit rendering
- dynamic capability-advertisement prompts
- profile-based capability advertisement controls via config (`capability_advertisement.profile`, `capability_advertisement.hidden_tools`)
- config-driven proactive prompt guidance constraints (`prompt.constraints`) applied to `/prompt` renders and bootstrap seed composition

Prompt-guidance starter recipes (operator presets):
- weak-model repo-work starter:
  - `/config set prompt.constraints tools-guidance-core,tools-guidance-repo-work`
  - use for first discovery/edit/test pass with bounded repo-local operations
- edit-heavy pass:
  - `/config set prompt.constraints tools-guidance-full`
  - use when indentation-sensitive replacements or multi-file edit planning is likely
- revert to minimal/no proactive guidance:
  - `/config unset prompt.constraints`

Generation/runtime capabilities:
- OpenAI-compatible (`openai` Chat Completions and `openai-responses` `/v1/responses`, including `reasoning.encrypted_content` / opaque `reasoning` item capture and correlated `function_call` / `function_call_output` round-tripping under the `native` lane) and Gemini REST backend integration (including Gemini REST `part.thoughtSignature`, provider `functionCall.id`, and `modelVersion` preservation plus correlated `functionCall`/`functionResponse` round-tripping under the `native` lane)
- tool advertisement lane (`capability_advertisement.lane`: `text-callable`, `native`, or `none`) governing both seed prompt teaching and advertised tool schemas
- config-backed generation policy controls (thinking mode, `generation.thinking_budget_tokens` mapped to `generationConfig.thinkingConfig.thinkingBudget` on `gemini-rest` and omitted as `thinking.budget_tokens` on `openai` Chat Completions and `openai-responses` while preserving `chat_template_kwargs.enable_thinking = false` when `thinking_mode = "disabled"` on `openai` and explicit `[llm.effort_mappings]` paths such as `thinking.effort`, scalar effort level, `llama-server` cache hints `id_slot`/`cache_prompt`, `storage.reasoning_retention` = `full`|`presence`|`none`, `llm.reasoning_roundtrip` = `off`|`same_route`, and `llm.wire.continuation.strategy` = `off`|`session`|`branch`|`literal:<id>` paired with per-endpoint `llm.wire.continuation.carriers` `header:<name>`/`body:<field>` mappings; Gemini REST allows `header:<name>` only)
- bounded retry behavior with transient/permanent error classification
- per-attempt `llm_call` durability and metadata (including continuation audit metadata and normalized `usage.cached_tokens` across OpenAI-compatible and Gemini responses)
  - optional stream-projection lanes under runtime policy:
  - thinking stream projection (`runtime.thinking_stream_mode`)
  - prompt-processing progress projection (`runtime.prompt_progress_mode`)

#### Per-model reasoning effort

Set `generation.effort` globally, on an endpoint, or on a named target. The
most specific value wins. `unset` omits the wire field. By default
`low`, `medium`, and `high` are sent as `reasoning_effort` on `openai` and
`reasoning.effort` on `openai-responses`. Configure an
exact endpoint ID and model ID pair in `toas.toml` when a provider accepts
different values or uses a different field.

```toml
[llm.effort_mappings.local."model-id"]
path = "reasoning_effort"
values = { low = "low", high = "high", xhigh = "xhigh", off = "off" }
```

The keys are logical effort levels. Their values are the strings, integers,
or booleans to send. A dotted path writes a nested provider field. A mapping
with `path = ""` and no values suppresses effort for that model. With a
nonempty path, any set effort missing from `values` fails generation before
contacting the provider. `xhigh` and `off` require a mapping. Wire translation
is supported for OpenAI-compatible providers (`openai` and `openai-responses`). Higher config layers replace
the entire mapping for a matching endpoint and model.
`/config show target <name>` reports the effective effort and its wire outcome.

Context assembly lens workflow:
- durable lens management: `/lens list|set|remove|reset`
- packet quality triage: `/lens packet`, `/lens doctor`
- folded packet inspection:
  - baseline folded view: `/lens packet --folded`
  - explicit expansion by source handles: `/lens packet --folded --expand n42,n43`
  - compare folded vs expanded budget counters in output (`text_budget_chars`, `depth_counts`, `hidden_refs`) before deciding whether to refine lens artifacts

Settled claims:
- Step `/claim set <id> "<text>"` in a `TOAS:CONTROL` turn to pin an
  operator-confirmed claim for ordinary model calls on that branch. Use the same
  ID to correct it, `/claim promote <id>` to promote an active model-proposed
  claim to `operator` authority, and `/claim retire <id>` to retire any active
  claim. IDs start with an ASCII alphanumeric character and may also contain
  `.`, `_`, and `-`.
- Models can emit `model`-attributed proposals via the `claim` tool
  (`action`: `set` or `retire`, `claim_id`, `text` for `set`). Model calls
  always record `authority = "model"` and cannot overwrite, retire, or promote
  `operator`-confirmed claims.
- The journal appends each applied mutation as a `claim_delta` related to the
  adopted control or model-call frontier message. Branches that share that
  message inherit the delta, and automatic journal rollover retains the active
  branch's deltas.
- `prompt.settled_claims` (`off`, `operator` default, or `all`) governs which
  claim tiers appear in ordinary generation and `toas llm-input --envelope`.
  When `all` is selected, operator-confirmed claims and unconfirmed
  model-proposed claims render in separate clearly labeled blocks after the
  latest user content (or in a following user message after native tool
  results). The core `llm-input` view and transcript remain as authored.

LLM-input projection guardrails:
- `toas llm-input` reflects the shared core model-visible conversation-body
  projection used before generation:
  - `TOAS:CONTROL` is dropped
  - assistant `<think>...</think>` content is stripped
  - adjacent user turns are coalesced
- `toas llm-input --envelope` reads the selected journal lineage and mirrors
  live generation's packet/system shaping, `session.model_turn_ids`, and
  `llm.reasoning_roundtrip`. To inspect a newly printed result, adopt it in
  `session.md` and step again. Select the corresponding head to inspect an
  earlier request.
  On `openai` Chat Completions `chat_messages` transport, `same_route` carries
  structured `reasoning_content` from a single completed ordinary answer call
  matching the resolved endpoint URL, protocol, and requested model.
  `cross_route` also carries eligible reasoning from another route when the
  receiving URL and model are explicitly listed. Authored or edited turns,
  fallback output, absent reasoning, and missing or ambiguous attribution are
  excluded. `off` is the default. On `openai-responses` `chat_messages` transport,
  faithfully adopted native tool-call batches project Responses `input` items
  carrying correlated opaque `reasoning` items (when retained under
  `storage.reasoning_retention = "full"`), `function_call`, and `function_call_output`
  items while omitting plaintext `reasoning_content` on ordinary turns. Gemini REST
  and `single_user_blob` omit structured reasoning from both the envelope and
  request. Journal retention and `toas reasoning` retrieval remain independent. The CLI inspects the current workspace. When calling
  the operator API with an explicit journal path, workspace configuration and
  active-channel transcript lookup follow that journal’s workspace.

#### Carry plaintext reasoning to a different model route

Add each receiving URL and exact requested model ID to `toas.toml`. Only add
routes you trust with retained reasoning and have verified accept
`reasoning_content` on OpenAI Chat Completions `chat_messages`.

```toml
[llm]
reasoning_roundtrip = "cross_route"

[llm.wire]
reasoning_roundtrip_destinations = [
  { base_url = "http://localhost:8081/v1", model = "Qwen 4 A3B Q8_K_XL" },
]
```

Step `/model select TARGET` and adopt the selection. Add your follow-up and run
`toas step --preview-request-pretty` to see the selected model and which prior
assistant turns will carry reasoning. Run `toas step` to send that request.
`toas llm-input <follow-up-id> --envelope` shows the same projection from the
recorded follow-up turn. Consent follows the resolved URL and model ID. A different
URL or model needs its own entry. The highest-precedence destination list
replaces earlier lists, and `[]` clears it. To pause all plaintext replay,
set `llm.reasoning_roundtrip = "off"`.

## Inspection, Provenance, And Scale Aids

Current introspection and durability aids include:
- provenance markers on message events and correction linkage
- seekable binary index companion for fast event lookup
- lineage and divergence inspection (`heads`, `ancestry`, `diff`)
- duplicate-sibling journal repair (`toas stitch`)
- taint-driven journal scrubbing (`toas scrub`): dry-run by default with safe needle input (`--needle-file`, `--needle-env`, stdin, or hidden prompt), recursive message/audit/control pruning, focused-head clean-descendant protection (`--focus-head`, `--export-restep`, `--force`), read-only sealed segment warnings, strict `\n` JSONL parsing (`--drop-malformed`), atomic replacement with backup, and `events.idx` rebuild
- transcript and llm-input projection for auditability

## Constraints And Invariants

Operational boundaries:
- prior history is append-only and not mutated
- message-event numbering/lineage is distinct from non-message records
- transcript edits that diverge from prior aligned content branch rather than rewrite history
- direct user intent remains distinct from model-addressable capability

## Related Docs

- `docs/vision.md`
- `docs/roadmap.md`
- `docs/protocol-notes.md`
- `docs/storage-notes.md`
- `docs/llm-notes.md`
- `README.md`
