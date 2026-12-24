Filed as: 261224-runtime-pre-connect-request-stage-events
FKA:
AKA: pre-connect request stage events; external frontier model status events; llm_request_sending
Legacy index:
Blocks: `261224-toas-lsp-frontier-stage-and-surface-progress`
Related: `261224-toas-lsp-stream-progress-phases`; `260811-activity-health-telemetry`

keywords: runtime, transport, async, streaming, telemetry, status, frontier

# Emit pre-connect request-lifecycle stage events on `stream_subscribe`

## Intent

Make intermediate pre-connect stages visible to async frontends (`toas.vim`,
`toas lsp`, and future surfaces) when stepping against external frontier
models, where `prompt_progress` is unavailable and slow-to-header API calls
currently appear silent between `step_async` acceptance and `on_stream_open`.

## Problem

In `src/toas/runtime/async_step_runtime_worker.py`, `llm_start` is emitted only
inside `on_stream_open`—after transcript reconciliation, policy evaluation,
request assembly, DNS/TLS handshake, request upload, and HTTP response headers.
As a result, frontends cannot distinguish:
- local transcript sync / policy / request assembly,
- HTTP request in flight awaiting provider headers, and
- HTTP stream open awaiting the first SSE chunk (TTFT / server-side thinking).

## Desired Property

Emit lightweight, ephemeral stage events on the async stream before
`on_stream_open` (for example `syncing` / `llm_request_sending` carrying target
provider/model metadata), while preserving existing `llm_start`,
`prompt_progress`, `llm_reasoning`, `llm_delta`, and terminal invariants and
without breaking existing `toas.vim` or `AsyncHostClient` consumers.

## Acceptance Criteria

- [ ] Define the pre-connect stage event contract in `event_classification.py`
      and `async_activity_store_impl.py` (ephemeral, non-durable, non-terminal).
- [ ] Emit the stage transition(s) from `async_step_runtime_worker.py` /
      `step_generation_runtime.py` before `on_stream_open` fires `llm_start`.
- [ ] Verify existing `toas.vim` and host stdio integration tests remain green,
      and add focused tests for pre-connect stage ordering.
- [ ] Unblock `261224-toas-lsp-frontier-stage-and-surface-progress` when closed.
