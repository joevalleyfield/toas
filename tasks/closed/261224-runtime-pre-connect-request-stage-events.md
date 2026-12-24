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

- [x] Define the pre-connect stage event contract in `event_classification.py`
      and `async_activity_store_impl.py` (ephemeral, non-durable, non-terminal).
- [x] Emit the stage transition(s) from `async_step_runtime_worker.py` /
      `step_generation_runtime.py` before `on_stream_open` fires `llm_start`.
- [x] Verify existing `toas.vim` and host stdio integration tests remain green,
      and add focused tests for pre-connect stage ordering.
- [x] Unblock `261224-toas-lsp-frontier-stage-and-surface-progress` when closed.

## Closure

- Added `syncing` and `llm_request_sending` to `src/toas/runtime/event_classification.py`
  as ephemeral, non-durable, non-projected, non-terminal stream event kinds, and
  added `lane="run"`, `phase="delta"` defaults and debug-log tracking in
  `src/toas/runtime/async_activity_store_impl.py` without marking
  `llm_activity_seen` or `last_llm_activity_at` prior to `on_stream_open`.
- Wired `on_llm_request_sending` through `StreamCallbacks` (`step_options.py`),
  `build_request_sending_payload` (`model_invocation_contracts.py`), and
  `GenerationRunner._call_model_once` (`step_generation_runtime.py`), and emitted
  `syncing` at in-process worker start and `llm_request_sending` (carrying
  `provider`, `model`, `target`, `endpoint_id`, `base_url`, `attempt`,
  `max_attempts`, `stream`) from `async_step_runtime_worker.py`.
- Added unit, slow-to-header loopback, host stdio `stream_subscribe`,
  pre-header cancellation, and non-streaming tests in
  `tests/test_runtime_pre_connect_stage_events.py` alongside updates to
  `tests/test_runtime_event_classification.py`,
  `tests/test_runtime_async_activity_store_api.py`, and
  `tests/test_daemon_async_runner.py`.
- Unblocked `tasks/open/261224-toas-lsp-frontier-stage-and-surface-progress.md`.

## Release Note

Async `step_async` streams (`watch` and `stream_subscribe`) now emit ephemeral
`syncing` and `llm_request_sending` stage events (with target provider/model
metadata) before HTTP response headers arrive, so frontends can distinguish
transcript preparation and in-flight requests from post-connect streaming.
