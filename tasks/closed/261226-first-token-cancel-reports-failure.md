Filed as: 261226-first-token-cancel-reports-failure
FKA:
AKA: Helix cancel traceback; OpenAI first token cancellation
Legacy index:

keywords: runtime, hardening, historical, correctness, async, cancel, stream

Related: `261226-lsp-explicit-command-targets`; `261206-gemini-rest-cancellation-changes-to-failure`; `261015-host-stream-cancellation`

Status: CLOSED 2026-12-26; fixed pre-token cooperative cancellation and generation unwinding across drivers, retry/audit, worker, and LSP formatting

# Preserve cancellation during the first-token wait

## Intent

A cancellation that stops generation before the first answer must leave a
recognizable cancelled run, not a failed assistant turn full of traceback.
A real provider error must remain distinguishable.

## Verified on 2366ada2

Two stock Helix 25.07.1 trials with a loopback OpenAI-compatible SSE
stand-in reproduced this while testing document targeting. A finished
normally. The one cancel directed at B stopped its stream, but B's
assistant block displayed `[error: llm generation failed after 1 attempt(s):
run cancelled by user ...]` followed by a Python traceback. The B run
audit recorded `started`, then `failed` with that detail. No B assistant
message was committed. Both disk transcripts stayed byte-identical.

## Reproduce

Use the loopback and stdio host setup in
`tests/test_runtime_host_stdio_llm_standin_integration.py` with the
OpenAI-compatible provider and streaming enabled. Submit
`## TOAS:USER\n\nSay beta.\n` via `step_async.session_text`.
For the POST to `/v1/chat/completions`, send HTTP 200 and
`Content-Type: text/event-stream`, then hold the first SSE frame for
about three seconds. Send one `cancel` for this run during the first-token
wait, then release the stream with a reasoning delta, an answer delta and
`data: [DONE]`. Observe the completed subscription, watch and run records.
In Helix, the same action is available from the document's Cancel run
menu while the status line shows the first-token wait.

## Acceptance

Trace cooperative cancellation through generation error handling and the
async worker, including the distinction between the initial cancel and
forced termination. Verify one cancelled terminal outcome across fresh
watch, subscription, journal, board and editor. Keep the call diagnostic
separate, with no assistant reply or tool effects from the stopped call.
Check a genuine provider failure, a successful sibling and a fresh retry
from edited text. Preserve prior journal bytes and the saved transcript.

## Release Note

Fixed first-token and pre-headers cancellation so a single cancel on a waiting OpenAI-compatible or Gemini REST run unwinds cleanly as `cancelled` across subscriptions, `watch`, the journal, the control-plane board, and LSP editors without leaking a Python traceback or `failed` run audit.

## Completion Evidence

- **Root causes fixed**:
  - `src/toas/runtime/async_activity_store_impl.py` (`_supports_cancel_observation_stage`, `emit_stream_event`) + `src/toas/runtime/event_classification.py` (`EVENT_META_FLAGS`): during the post-headers first-token wait (`llm_start` seen without `llm_delta`/`llm_reasoning`/`prompt_progress`/`projection_delta`), the first `cancel` now immediately sets `run.cancel_requested = True` and invokes `cancel_closer()`, while preserving the two-stage observation window once tokens/progress begin arriving or on runs without `llm_start`.
  - `src/toas/runtime/generation_error_audit.py`, `src/toas/runtime/step_generation_runtime.py` (`execute_with_retry`), `src/toas/runtime/shell_time_limit.py` (`is_active_run_cancelled`), and `src/toas/llm.py` (`GeminiRESTDriver._execute_request`): cooperative cancellation (`BrokenPipeError` / `_RunCancelledBrokenPipe`) and stream-abort socket errors (`ReadError` from `abort_stream_safely`) on an active cancelled run no longer fall into `TransientGenerationError` / `StructuredGenerationFailure` or the generic `BaseException` traceback handler; they record a separate `llm_call` diagnostic (`error_class="cancelled"`, `"run cancelled by user (...)"`) and unwind via `ShellRunCancelled` directly to `_run_in_process_worker`'s `cancelled` handler.
  - `src/toas/lsp/progress.py` (`format_final_block`): `status == "cancelled"` always renders `[cancelled]` without `[error: ...]`.
- **Verification**:
  - Added integration and unit coverage in `tests/test_runtime_host_stdio_llm_standin_integration.py` (`test_host_stdio_openai_first_token_wait_single_cancel_sibling_and_retry`), `tests/test_daemon_run_store.py`, `tests/test_cli_session_commands.py`, and `tests/test_lsp_adapter.py`.
  - Verified live `toas host serve --stdio-json` (both post-headers first-token hold and pre-headers hold) and live concurrent `toas lsp --stdio` (A completing normally while single `toas.cancel` on B during first-token wait settles cleanly as `[cancelled]`, board `! .toas/b.md cancelled`, disk transcripts unchanged, `events.jsonl` `["started", "cancelled"]` with separate `llm_call` `error_class="cancelled"`).
