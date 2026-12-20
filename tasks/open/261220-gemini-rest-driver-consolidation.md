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
