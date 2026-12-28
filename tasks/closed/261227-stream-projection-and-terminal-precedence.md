Filed as: 261227-stream-projection-and-terminal-precedence
FKA:
AKA: stream projection precedence; watch projection deduplication; cold collect projection; llm_done child terminality
Legacy index:

keywords: transport, implementation, historical, correctness, legacy, projection, stream, terminal, vim, lsp

Parent: `260614-legacy-and-fidelity-adapter-precedence`
Related: `260614-architecture-follow-through-coordination`

# Reconcile stream projection and terminal precedence across consumers

## Intent

Ensure async stream consumers prefer authoritative rendered projections and
outer run terminality over raw provisional deltas, child-lane `llm_done`, and
legacy aggregate `out` buffers when terminal events and rendered results
differ.

## Verified Gaps

Audit of current operator paths against `docs/protocol-notes.md` and
`docs/protocols/vim-host-stdio.md`:

1. **`toas watch` (`src/toas/cli_async_commands.py`)**: `_watch_event_text`
   emits every `phase == "delta"` event (`llm_reasoning`, `llm_delta`,
   `tool_progress`, `projection_delta`). When a response batch contains
   `projection_delta` alongside raw deltas (e.g., non-follow `toas watch` of a
   completed run, `replaces_answer=True`, or multi-turn output), raw deltas
   and the full rendered projection are printed together.
2. **Vim `cold` RPC collect & `ToasWatch` (`vim/plugin/toas.vim`)**:
   - `s:toas_step_rpc_async_collect` and `ToasWatch` poll fallback call
     `s:toas_collect_event_text` -> `s:toas_extract_text_from_event`, which
     blindly concatenates `llm_reasoning`, `llm_delta`, `tool_progress`, and
     `projection_delta` into the transcript/output.
   - `ToasWatch` follow mode treats `llm_answer`/`end` (`llm_done`) as
     `l:terminal_seen = 1` and breaks before delayed `projection_delta` or
     `run_done` arrive in a subsequent subscribe window.
3. **LSP `format_final_block` (`src/toas/lsp/progress.py`)**: Uses
   `buf.projected` only when `status == "succeeded"`, discarding rendered
   failure/cancellation projections (such as state-step error `## RESULT`
   blocks) in favor of raw `buf.answer`.
4. **Demo async client (`src/toas/cli_demo_async_client.py`)**: `_run_demo`
   reads legacy `payload.get("out")` from `stream_read` even when canonical
   `events` are present.

## Acceptance

- `toas watch` suppresses superseded provisional deltas within a batch that
  carries `projection_delta` (and maintains clean newline separation after
  earlier streamed deltas during `--follow`) while preserving existing
  single-lane streaming and envelope compatibility tests.
- Vim `s:toas_step_rpc_async_collect` and `ToasWatch` poll fallback prefer
  `projection_delta` (respecting `replaces_answer` and per-turn updates) over
  raw `llm_reasoning`/`llm_delta`/`tool_progress` concatenation, and
  `ToasWatch --follow` waits for outer `run_done` or `push_complete
  complete=true` instead of stopping early on child `llm_done`.
- LSP `format_final_block` preserves `buf.projected` on `failed`/`cancelled`
  runs when present, while keeping existing `buf.answer` fallback behavior when
  `buf.projected` is empty.
- `cli_demo_async_client._run_demo` prefers canonical `events` (with
  `projection_delta` precedence) over legacy `out` when `events` are present,
  falling back to `out` when `events` are absent.
- `tasks/open/260614-legacy-and-fidelity-adapter-precedence.md` records the
  verified per-operation precedence matrix and legacy retirement candidates.
- Full check suite (`./scripts/check.sh`) passes with 100% coverage, Ruff,
  mypy, Vim tests, and design-metric ratchet.

## Closure

Reconciled all four async stream consumers against the canonical `events` /
`envelopes`, `projection_delta` precedence, and outer `run_done` terminality
contracts:

- **Shared projection precedence (`src/toas/runtime/rendering_edges.py`)**: Added
  `stream_event_delta_text`, `collect_authoritative_stream_texts`, and
  `render_stream_read_text` to discard superseded per-turn provisional deltas
  (`llm_reasoning`, `llm_delta`, `tool_progress`) when `projection_delta` is
  present, suppress stale same-turn `llm_answer`/`llm_reasoning` deltas until
  the next `llm_start`, and prefer canonical `events` over legacy
  `stream_read.out`.
- **`toas watch` (`src/toas/cli_async_commands.py`)**: Preserved `lane`/`phase`
  across `envelopes` and `events` normalization in `_iter_watch_events`, routed
  batches through `_emit_watch_batch` with cross-poll `answer_projected`
  tracking, and inserted a clean `\n` boundary before `projection_delta` when
  earlier streamed deltas in `--follow` did not end with `\n`.
- **Vim `cold` collect & `ToasWatch` (`vim/plugin/toas.vim`)**: Updated
  `s:toas_collect_event_text` and `s:toas_step_rpc_async_collect` to collect
  deduplicated events across polls and enforce per-turn `projection_delta`
  precedence while falling back to provisional `llm_delta`/`tool_progress` when
  unprojected. Updated `ToasWatch` follow mode so `llm_done` records tentative
  status only and waits for outer `run_done` or `push_complete complete=v:true`,
  and guarded poll fallback against stale post-projection `llm_delta`s.
- **LSP `format_final_block` (`src/toas/lsp/progress.py`)**: Preserved
  non-empty `buf.projected` across `succeeded`, `failed`, and `cancelled` runs,
  retaining `buf.answer` + status tag fallback when `buf.projected` is empty.
- **Demo async client (`src/toas/cli_demo_async_client.py`)**: Updated
  `_run_demo` to render canonical `events` via `render_stream_read_text` when
  non-empty and fall back to legacy `out` only when `events` are absent/empty.
- **Architecture truth (`tasks/open/260614-legacy-and-fidelity-adapter-precedence.md`)**:
  Recorded the verified per-operation precedence matrix and legacy retirement
  candidates (`stream_read.out`, `llm_done`-only outer terminality fallback),
  keeping `260614-legacy-and-fidelity-adapter-precedence` open for remaining
  vocabulary/retirement work.

## Release Note

Async stream consumers (`toas watch`, Vim `cold` collect and `ToasWatch`, LSP
finalization, and `cli_demo_async_client`) now consistently prefer rendered
`projection_delta` projections, canonical `events` over legacy `out`, and outer
`run_done` terminality over child `llm_done`.
