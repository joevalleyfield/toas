# TOAS Terminology

Status: CURRENT
Normative Scope: shared vocabulary for runtime/transport/ownership discussions
Task Link: `572`

## Purpose

This glossary defines terms that are easy to rotate or conflate during architecture and refactor work.

## Core Terms

- `cli`
  - Operator command surface (`toas ...`) and argument/dispatch handling.

- `runtime`
  - Semantic execution ownership: frontier resolution, consequence execution, policy enforcement, and durable/projection behavior.

- `host`
  - Session-owned stdio transport process (for example `toas host serve`) used for persistent local interaction lanes.

- `daemon`
  - Optional RPC service process (for example `toas daemon start|stop|status`) that carries requests to the runtime.

- `async`
  - Execution mode/lifecycle shape (`step --async`, `watch`, `cancel`) independent from transport process naming.

## Control-Surface Terms

- `session`
  - User-controlled working transcript context; often expressed as a selected transcript target.

- `surface`
  - Durable selection/binding control object that maps operator intent to a transcript target over shared graph state.

- `transcript_path`
  - Concrete file path for the working transcript content (for example `.toas/session.md`).

## Protocol/Streaming Terms

- `legacy`
  - A transition surface with identified callers and a retirement condition.
    The daemon's top-level lifecycle fields remain while clients depend on them.

- `fidelity-lowering adapter`
  - A view that intentionally omits detail at an interface boundary. Live
    stdout labels provisional output and its replacement because it cannot
    revise already printed bytes. The producer retains the full event sequence.

- `lane`
  - Semantic stream category (for example `llm_answer`, `tool`, `projection`, `run`).

- `phase`
  - Lifecycle position within a lane sequence (for example begin/delta/end framing).

- `terminal`
  - Completion, cancellation, or failure of the outer run. Child lane endings
    and subscription window boundaries have separate lifecycles.

## Durable vs Presented Terms

- `record`
  - Durable append-only entry in history (`events.jsonl`), including message and non-message kinds.

- `event`
  - Generic lifecycle emission term; may be durable or transport-level depending on context.

- `projection`
  - Rendered output view (for example `RESULT` blocks) derived from durable/transport data; not itself canonical durable message history.

## Stateful View Terms (Operator / LLM / Comms)

TOAS separates the single durable **referent** (`events.jsonl`) from the three views rendered from it: the **operator view** (`session.md`), the **LLM view** (`llm-input`), and the **comms view** (provider wire JSON/XML). Use these terms when designing or editing how structured records (such as staged tool calls) cross those boundaries.

- `referent`
  - The single canonical record of truth (`events.jsonl`, for example `tool_request` and `llm_call.response_tool_calls`). Views alias it; they do not own separate copies of truth.

- `partial view`
  - A view that intentionally omits trivia or provider fields it cannot express (for example `call_id` or wire framing). Writing a partial view preserves historical hidden referent fields. Applying them to a new branch additionally requires a faithful correlation.

- `GetPut`
  - Reading a view and writing it back unedited is a no-op: no drift, no normalization, and no loss of hidden referent detail.

- `PutGet-by-meaning`
  - After writing `g` through a view, reading the view back must mean what `g` means. Byte-for-byte equality is required only when `g` is already in the view's own canonical spelling.

- `faithfulness gate`
  - Before accepting a write through a view, verify that the view did not hide a semantically meaningful part of the construct being replaced. If it did, refuse the lossy projection. An authoritative transcript edit may still create a new branch with text projection.

- `opaque carrier` / `carrier smell`
  - An escape-hatch encoding that preserves something a view cannot represent natively (for example dumping JSON inside a `` ```yaml `` fence). Opaque beats wrong, but every carrier marks a gap in view alignment that should eventually be eliminated rather than normalized.

### Staged native tool calls

The operator view exposes the normalized ordered operations and typed arguments
as an editable `json exec` fence (or, with opt-in `extraction.native_call_view = "python"`,
as `python exec toolset=toas` with sized `<lang> inert block_id=` fences—carrying
`trailing_newline=false` when a multiline body omits a trailing newline—and an
auxiliary read-only `diff inert preview=replace_block` review fence). That
preview remains inert during `toas step` and never silently masks authoritative
`block_id=` operands. Operators can flip freely between staged-call views
(`json`, `python`, `mixed`, `yaml`, editable `diff`/`apply_patch` with explicit
lossiness warnings, or durable `original` restoration from `events.jsonl`) via
`/extract --shape <view>`, `toas flip-view [view]`, or Vim `:ToasFlipView [view]`.
In the opt-in `mixed` view, `write` and `replace` fences hold raw file operands.
Other tools and calls whose typed arguments cannot round-trip through those
verbs retain active JSON fences. Each fence's delimiter exceeds every backtick
run in its encoded body. A plain `json` fence is inert. Older native projections
under `yaml`, as well as authored text-callable YAML, remain valid execution inputs.

The durable model-call response retains the provider call IDs, argument
spelling, response text, and provider-specific metadata. A request/result batch
records what actually executed and the ordered result occurrences. Multiple
active fences retain their request groups in the durable batch and are compared
with the native call sequence in group and operation order. A native
LLM input projects a provider assistant tool-call turn and matching tool-result
turns only when the original lineage, advertised tools, normalized typed plan,
unique execution occurrence, and adopted result digests agree. The comms adapter
encodes these messages in the provider's protocol and retains provider-specific
metadata where applicable. Text lanes project the authored transcript.

GetPut for an untouched adopted transcript retains the durable message identity
and hidden model-call details. PutGet-by-meaning for edits means the re-read
transcript and resulting tool request express the edited intent. The transcript
remains authoritative and divergent edits append a branch. Historical facts are
immutable. An edit can invalidate the original provider correlation, even when
only presentation changed. The faithfulness gate then falls back to text
projection, preserving the edited intent and the historical provider facts.
Partial, repeated, copied, or altered-result batches have the same safeguard.
Recovery may render normalized, real YAML and a staged inert remainder, with
its own recorded execution occurrence. Recovering a failed call does not certify
the original native batch as faithfully adopted.

## Architecture Axes (Do Not Conflate)

- `ownership`
  - Which module/layer defines semantics and invariants.

- `transport`
  - How requests/events are carried (stdio or RPC).

- `execution`
  - Where and how consequence work actually runs.

These three axes can point to different modules during migration periods.

## Routing/Mode Terms

- `local`
  - Execution/routing path that does not require daemon RPC.

- `rpc`
  - Execution/routing path that uses daemon RPC request handling.

- `host-attached`
  - Client flow attached to a session host process for persistent stdio-framed interaction.

## Legacy Seam Names

- Preferred: `runtime_step`
  - Use for semantic step ownership language in docs/tasks.

- Legacy seam label: `run_step_local`
  - Existing symbol retained for callers until they migrate to the runtime step.
