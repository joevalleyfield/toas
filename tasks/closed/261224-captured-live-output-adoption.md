Filed as: 261224-captured-live-output-adoption
FKA:
AKA: captured live output; live stdout; TOAS_STREAM_STDOUT adoption
Legacy index:

keywords: runtime, hardening, historical, contract, stream, ingress, stdout

Parent: `260803-tool-intent-ingress-separation`

# Captured live output adoption

## Intent

Preserve incremental live streaming while ensuring a captured `toas step` stdout transcript adopts exactly one generated turn even when an unsolicited native call arrives mid-stream.

## Problem & Reproduction

Verified under `261224-independent-tool-ingress` on an OpenAI-compatible SSE fixture with `TOAS_STREAM_STDOUT=1`, `capability_advertisement.lane = "none"`, default `extraction.model_tool_acceptance = "both"`, and a `## TOAS:USER` turn asking for `echo`:

1. The backend streams a callable YAML `echo` text delta followed by a native `echo` tool-call delta and `finish_reason: tool_calls`.
2. Because `ModelToolPolicy.stream_raw_stdout` allowed raw stdout whenever `mode == "both"` and `not advertised`, `StreamPresenter` printed the raw YAML delta directly to `stdout` before `## TOAS:ASSISTANT`, even when `stdout` was captured (`not sys.stdout.isatty()`), and then `persist_step_outputs_runtime` printed `## TOAS:ASSISTANT` with the projected turn.
3. Appending `stdout` to the working transcript and running `toas step` in a fresh process ran the native call once, but the raw prefix before `## TOAS:ASSISTANT` mutated the preceding `## TOAS:USER` turn and branched history.

## Delivered

Decided (cycle): Align LLM `StreamPresenter` stdout gating in `GenerationRunner._call_model_once` (`src/toas/runtime/step_generation_runtime.py`) with the existing `cli_tool_progress()` display-surface boundary:

1. **Typed async/editor callbacks (`on_llm_answer_delta` / `on_projection_delta`, used by `toas step --async`, Vim `:ToasStep`, and `toas lsp`)**: Always deliver incremental deltas directly to `on_llm_answer_delta` regardless of `TOAS_STREAM_STDOUT`, `sys.stdout.isatty()`, or `ModelToolPolicy.stream_raw_stdout`, without instantiating `StreamPresenter` or setting `stream_state["enabled"]`. Replacement projections reconcile via `GenerationCompletion(replaces_answer=...)` and `projection_delta` (`replaces_answer=True`).
2. **Redirected/captured CLI `stdout` (`not sys.stdout.isatty()`, no `on_llm_answer_delta`)**: Suppress raw `StreamPresenter` stdout emission even when `TOAS_STREAM_STDOUT=1` (or `stream_stdout_enabled=True`) so captured `stdout` contains only the single canonical adoptable turn (`## TOAS:ASSISTANT`, channel `### TOAS:ASSISTANT`, or state turn) with empty `stderr`, while keeping provider SSE streaming (`runtime.streaming_mode`) active.
3. **Interactive terminal (`sys.stdout.isatty()`, no `on_llm_answer_delta`)**: Retain live provisional `StreamPresenter` output under `TOAS_STREAM_STDOUT=1` when `ModelToolPolicy.stream_raw_stdout` holds (`not acceptance` or `mode == "both" and not advertised`), while advertised native (`lane = "native"`) and restricted acceptance (`native`, `text`, `none`) continue deferring direct terminal stdout until arbitration.

Updated `docs/capabilities.md`, closed this child from `tasks/open/260803-tool-intent-ingress-separation.md`, and synced `tasks/WORKBOARD.md`.

## Verification

- Focused unit/integration tests in `tests/test_cli.py`, `tests/test_cli_session_commands.py`, and `tests/test_channel_step.py`:
  - `test_unsolicited_native_sse_stream_preserves_captured_single_turn_adoption` (`terminal=False` and `terminal=True`)
  - `test_advertised_or_restricted_lanes_defer_terminal_raw_stdout_until_arbitration`
  - `test_typed_callbacks_stream_unsolicited_native_sse_and_reconcile_without_stdout_leak`
  - `test_run_step_streamed_delta_without_newline_separates_assistant_marker` (`terminal=False` and `terminal=True`)
  - `test_run_step_streamed_leading_assistant_marker_stays_out_of_output_and_history` (`terminal=False` and `terminal=True`)
  - `test_open_channel_api_key_error_exits_and_emitted_stdout_newline` (`terminal=False` and `terminal=True`)
- Fresh-process CLI SSE replay (`python -m toas step` with `TOAS_STREAM_STDOUT=1`, `lane = "none"`, `model_tool_acceptance = "both"`, redirected stdout): Step 1 emitted only `## TOAS:ASSISTANT\n\n[READY] native tool calls: ...` with empty `stderr`; appending stdout to `.toas/session.md` and running Step 2 executed `echo` once (`[OK] echo: native-echo`) with `events.jsonl` recording `[user, assistant]` (`assistant.parent == user.id`) and zero extra user branches.
- 100.00% targeted coverage across `step_generation_runtime.py`, `native_tool_advertisement.py`, `cli_streaming.py`, and `channel_step.py`, plus full `./scripts/check.sh` gate.

## Release Note

Captured `toas step` output now suppresses raw provisional model streaming even when `TOAS_STREAM_STDOUT=1` is set, ensuring redirected and editor-inserted output always adopts as one turn while keeping live streaming intact on interactive terminals and typed editor/async callbacks.
