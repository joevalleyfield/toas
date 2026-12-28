Filed as: 260614-compatibility-domain-truth-precedence
FKA: 260614-compatibility-domain-truth-precedence
AKA: envelope legacy precedence; domain truth precedence; compatibility response truth; fidelity lowering adapters; legacy field retirement
Legacy index:

keywords: transport, investigation, active, architecture, legacy, protocol, envelope, truth, adapter, fidelity

# Legacy And Fidelity-Adapter Precedence

## Current Reality

The architecture says transport envelopes, adapter views, and legacy response
fields carry meaning but must not own semantic truth.

The old task name used `compatibility` as a bucket, but that word hides two
different forces:

- `legacy`: a transition surface retained only until callers are migrated away
  from it
- `fidelity-lowering adapter`: an edge view that adapts a full-fidelity
  internal stream/result to a real interface limitation

Those should not be treated the same. Legacy should shrink. Fidelity-lowering
adapters may remain, but they must be explicitly edge-owned and must not reduce
internal stream fidelity.

Parent: `260614-architecture-follow-through-coordination`

## Desired Reality

For each legacy or fidelity-lowering surface, TOAS should know which layer wins
when domain result, full-fidelity stream event, envelope payload, adapter view,
and legacy field disagree.

Internal producers should emit the highest-fidelity semantic stream/result they
can. Edge adapters may lower fidelity for real transport/editor/display
constraints, but the lowering must be named, adapter-owned, and visibly derived
from semantic events or domain results.

Legacy fields should be derived from domain results or stream events during the
transition window, then retired as soon as callers no longer need them.

## Inception Note

Promoted from inception on 2026-12-27 after auditing current operator stream
consumers (`toas watch`, Vim `cold` collect and `ToasWatch`, LSP
`format_final_block`, `cli_demo_async_client`, and `stream_subscribe`).
Gap-closing implementation is tracked in
`261227-stream-projection-and-terminal-precedence`.

## Alignment Target

This task should sort current surfaces into legacy transition fields versus
fidelity-lowering edge adapters. It should not create a new transport protocol
or expand fidelity-lowering behavior.

The first useful slice is a vocabulary and surface inventory: which existing
fields are legacy and should be retired, which are edge views that should stay
adapter-owned, and which internal events/results must remain full-fidelity.

## Vocabulary Decision: 2026-06-15

- Use `legacy` for transition surfaces retained only while callers migrate.
- Use `fidelity-lowering adapter` for an edge view that adapts full-fidelity
  internal events/results to a real interface limitation.
- Do not use `compatibility` as an undifferentiated design justification.
- Internal streams should retain full semantic fidelity until an explicit edge
  adapter lowers them.
- Legacy fields and fidelity-lowering views must be derived from domain results
  or stream events; they must not redefine semantic truth.

## Known Facts

- `676` tracks optional stronger transport equivalence certification.
- Backend command adapters now consume lifecycle domain results.
- CLI rendering may prefer envelope payload status/detail in some paths.
- Runtime streams carry lane/phase-scoped events. The aggregate watch
  `chunk` and stream read `out` fields are retired.
- Stdio/Vim surfaces may need bounded or projected views, but those are edge
  limitations rather than semantic truth.

## Unknowns

- Whether this should merge into `676` or remain a separate architecture
  contract task.
- Which protocol surfaces need explicit precedence/retirement tables.
- Whether mismatch diagnostics should be operator-visible, test-only, or both.
- Which current uses of `compatibility` mean legacy transition, and which mean
  legitimate fidelity-lowering adapter.
- Which legacy fields are still protected by current callers.

## Evidence

Ready to leave inception when:

- a protocol/adapter slice exposes conflicting envelope and legacy meanings
- the expected winner and mismatch handling can be stated per operation
- a vocabulary pass can replace fuzzy `compatibility` wording with `legacy`,
  `adapter`, or `fidelity-lowering view`
- internal full-fidelity stream shape is protected until an explicit edge
  adapter lowers it for a named interface limitation
- legacy retirement candidates are named without requiring immediate removal

## Verified Per-Operation Precedence Matrix (2026-12-28)

Verified and aligned across `src/toas/runtime/rendering_edges.py`,
`src/toas/cli_async_commands.py`, `src/toas/cli_demo_async_client.py`,
`src/toas/lsp/progress.py`, and `vim/plugin/toas.vim` under
`261227-stream-projection-and-terminal-precedence`:

| Operation / Surface | Competing Layers | Authoritative Winner | Fallback / Mismatch Handling |
| --- | --- | --- | --- |
| `toas watch` (`cli_async_commands.py`) | `envelopes` vs `events`; `projection_delta` vs provisional deltas; child/unscoped `llm_done` vs outer `run_done` | Normalized `envelopes` when non-empty (preserving `lane`/`phase` from envelope or payload), else `events`; per-turn `projection_delta` supersedes prior provisional deltas; outer `run_done` (`lane="run", phase="end"`), `cancelled`, unscoped/run-lane `error`, and explicit terminal `status` end watch (`llm_done` ends watch only when outer `status` is absent) | Falls back to `events` when `envelopes` absent/empty; falls back to provisional deltas when no `projection_delta` is present in that turn; labels provisional progress and its rendered replacement on live stdout |
| `stream_read` consumer (`cli_demo_async_client._run_demo`) | Canonical `events` (`projection_delta` vs provisional deltas) vs legacy `stream_read.out`; child `llm_done` vs outer `run_done` / `status` | Canonical `events` rendered via `render_stream_read_text` (`projection_delta` precedence) whenever `events` is a list, including an empty list; outer `run_done`, `cancelled`, outer `error`, and terminal `payload["status"]` end the demo (`llm_done` terminates only when outer `payload.get("status")` is absent) | Falls back to legacy `payload.get("out")` only when the event list is absent |
| Vim `cold` collect & `ToasWatch` poll fallback (`vim/plugin/toas.vim`) | `projection_delta` vs raw `llm_reasoning` + `llm_delta` + `tool_progress` across polls | Per-turn `projection_delta` across the full accumulated event list (`s:toas_step_rpc_async_collect`) or per poll with cross-poll `answer_projected` state (`ToasWatch` poll fallback) | Falls back to provisional `llm_delta`/`tool_progress` when no `projection_delta` was emitted in that turn |
| Vim `ToasWatch --follow` & nonblocking timer pump (`vim/plugin/toas.vim`) | Child `*_done` (`llm_done`, `tool_done`, `projection_done`) vs outer `run_done` / `push_complete` | Outer `run_done` (`lane='run', phase='end'`) or `push_complete` with `complete=v:true` ends observation; `llm_done` stays tentative (`g:toas_last_run_status` in `ToasWatch --follow`, `pump.last_llm_status` in `s:toas_watch_pump_frame_to_response`) so EOF/`HARVEST_TIMEOUT` before `run_done` never falsely finalizes | Legacy `llm_done`-only streams still terminate when `push_complete` arrives with `complete=v:true` and outer `payload.status` absent; delayed `projection_delta` after `llm_done` is awaited across subscribe windows |
| LSP final block (`src/toas/lsp/progress.py`) | Rendered `buf.projected` vs raw `buf.answer` on `succeeded`, `failed`, and `cancelled` runs | Non-empty `buf.projected` governs final transcript replacement regardless of terminal status (`succeeded`, `failed`, or `cancelled`) | Falls back to `buf.answer` plus `[error: ...]` / `[cancelled]` tag only when `buf.projected` is empty |

## Read windows & caller reconciliation (2026-12-28)

[Read cursor fidelity](../closed/261227-stream-read-cursor-fidelity.md)
verified locked poll snapshots and follow resumption on both transports.
The host subscription now treats an LLM end as legacy terminality only
when the outer status is absent. Vim manual follow defers provisional
chunks across subscription and fallback windows, then uses canonical
transcript spacing. Explicit one-shot Vim polls can still display a live
preview.

[Reconcile unscoped llm_done and stream_read.out callers](../closed/261227-reconcile-unscoped-llm-done-and-stream-read-callers.md)
completed the remaining caller reconciliation:
- **`stream_read.out`**: the caller audit found watch using the aggregate for
  length and activity health using it for UTF-8 size. [Aggregate retirement](../closed/261228-retire-stream-read-aggregate.md)
  replaced both with producer counters and removed outgoing `out`. Only
  `render_stream_read_text` reads legacy `out` for peers without an event list.
- **Unscoped / child `llm_done`**: `cli_async_commands.py`, `cli_demo_async_client.py`, and Vim's timer pump (`s:toas_watch_pump_frame_to_response`) no longer finalize an active run on `llm_done` while outer `status == "running"` (limiting `llm_done` outer fallback to status-absent legacy windows), and `async_activity_store_impl.finalize_terminal_state` always emits outer `run_done` on its exception fallback path.

The [read protocol](../../docs/protocol-notes.md#read-windows-and-display)
distinguishes the output watermark from event replay. The host forwards events
by sequence. Live stdout labels provisional text and its replacement. Vim
manual follow defers provisional text to support transcript replacement.
These display choices remain edge-owned.

## Legacy Retirement Candidates

Named legacy transition surfaces retained only for remaining callers/fixtures:

- **Legacy input without events**. Retire the demo reader's `out` fallback
  when supported older peers and fixtures all supply event lists.
- **Legacy LLM-only terminality**. Retire the status-absent `llm_done` fallback
  once supported peers and fixtures supply outer run status and `run_done`.
  The [host protocol](../../docs/protocols/vim-host-stdio.md#stream_subscribe-lifecycle-frames)
  still describes that transition.

## Status Note (2026-12-28)

This task remains **open** for the repository-wide vocabulary pass and
retirement of the two input fallbacks above. The output-side retirement
and the read, subscribe and health vocabulary pass are complete.
