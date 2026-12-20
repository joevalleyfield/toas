Filed as: 261220-gemini-rest-driver-consolidation
FKA:
AKA: gemini rest driver consolidation; llm.py debt burn-down
Legacy index:

keywords: runtime, decomp, active, maintainability, gemini-rest, transport
Parent: `260614-architecture-follow-through-coordination`

# Consolidate Gemini REST driver and wire handling

## Intent

Eliminate duplicated streaming and non-streaming request, error, and completion
handling in `GeminiRESTDriver` (`src/toas/llm.py`) by converging shared
wire-payload assembly, stream/response parsing, and error handling onto
`src/toas/llm_gemini_wire.py` and cohesive helpers in `GeminiRESTDriver`.

## Acceptance

- Preserve all existing `GeminiRESTDriver` request/response behavior, including
  single-user-blob transport, `toolConfig: NONE` defaulting, `thinkingConfig`
  and `generationConfig` mapping, SSE streaming callbacks (`on_delta`,
  `on_reasoning_delta`, `on_stream_open`), `## USER` overrun truncation,
  `MALFORMED_FUNCTION_CALL` fence recovery and provenance, reasoning fallback,
  and HTTP/URL/JSON error classification.
- Collapse duplicated request building, exception handling, part extraction, and
  completion assembly across streaming and non-streaming paths without adding
  pass-through wrappers.
- Verify public `GeminiRESTDriver` / `call_backend` / `complete_chat_response`
  suites and the full `./scripts/check.sh` gate at 100% coverage, and lock in
  the reduced design-metric ceilings (`scripts/check_metrics.py --update-ratchet`)
  so the `3.4%` release burn-down gate (`--release-gate`) passes.

## Result

Consolidated `GeminiRESTDriver` (`src/toas/llm.py`) and Gemini wire helpers
(`src/toas/llm_gemini_wire.py`) while preserving all request/response,
streaming, recovery, and error-classification contracts:

- Moved base-URL normalization (`normalize_gemini_base_url`), `generationConfig`
  / `thinkingConfig` mapping (`apply_gemini_generation_config`), SSE data-line
  iteration (`iter_gemini_sse_data`), HTTP error parsing
  (`parse_gemini_http_error`), request spec assembly (`prepare_gemini_request`),
  and candidate/payload application (`apply_gemini_payload`,
  `GeminiResponseState`, `GeminiCallbacks`, `GeminiWireError`) into
  `src/toas/llm_gemini_wire.py` (391 lines, 0 design-metric violations).
- Collapsed streaming and non-streaming `GeminiRESTDriver.call` setup, HTTP
  execution, error mapping, part collection, and completion resolution onto one
  shared path, and extracted shared `## USER` overrun buffering
  (`_buffer_stream_text_delta`, `_flush_pending_content`) and
  `_prepare_request_messages` across `OpenAIDriver` and `GeminiRESTDriver`.
- Shed 13.81 points of Pylint design-metric debt (`src/toas/llm.py` reduced from
  `24.01` to `10.20`, module lines `1469 -> 1390`, all 5 complexity/size
  violations on `GeminiRESTDriver.call` resolved, and global debt reduced from
  `385.59` to `371.78`). `uv run python scripts/check_metrics.py --release-gate`
  passed (`6.55%` reduction vs `3.4%` target).
- Verified public CLI (`python -m toas step --preview-request-pretty` on a temp
  Gemini REST session), loopback `complete_chat_response` roundtrips (streaming
  with `on_delta`/`on_reasoning_delta` and non-streaming with `x-goog-api-key`
  and `toolConfig: NONE`), and full `scripts/check.sh` (`5449 passed, 9 skipped`,
  `35892` statements at `100.00%` coverage, `17` acceptance cases, `ruff`,
  `mypy` across `226` source files, workboard invariants, and metrics ratchet).

## Release Note

none
