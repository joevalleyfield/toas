Filed as: 261216-gemini-rest-native-result-correlation
FKA:
AKA: gemini rest native result correlation; gemini thoughtSignature preservation
Legacy index:

Parent: `260803-tool-intent-ingress-separation`

keywords: active, feature, llm, gemini, native-tools, ingress

# Gemini REST native result correlation

## Intent

Preserve provider-emitted `part.thoughtSignature`, `part.functionCall.id`, and `modelVersion` in `GeminiRESTDriver` and durable `llm_call` records, and project correlated native `functionCall` / `functionResponse` pairs on Gemini REST follow-up requests when native tool lane is active.

## Context

Live verification on `gemini-4-hydrogen` under `260803-tool-intent-ingress-separation` established:
- Gemini REST `functionCall` parts include `part.functionCall.id` and sibling `part.thoughtSignature` (emitted even when `thinkingBudget = 0`).
- Sending a follow-up `model` `functionCall` part with `thoughtSignature` omitted returns HTTP 400 (`INVALID_ARGUMENT: Function call is missing a thought_signature in functionCall parts`).
- Preserving `thoughtSignature` alongside `functionCall` + `user` `functionResponse` returns HTTP 200.

## In Scope

- [x] Preserve `part.thoughtSignature`, provider `functionCall.id`, and `modelVersion` (`actual_model`) in `GeminiRESTDriver` (JSON and SSE) and durable `llm_call` records.
- [x] Project correlated native `functionCall` (including `thoughtSignature` and `id`) and `functionResponse` parts on Gemini REST follow-up turns under explicit native lane, without regressing OpenAI-compatible wire behavior or non-native lanes.
- [x] Cover with deterministic unit/loopback tests (100% coverage) and verify live against `gemini-4-hydrogen` using `GEMINI_TOAS_API_KEY`.
- [x] Record verification evidence here and update the parent `260803-tool-intent-ingress-separation`.

## Implementation Summary

- Extracted Gemini REST wire metadata and message conversion helpers into `src/toas/llm_gemini_wire.py` (`extract_gemini_model_version`, `extract_gemini_function_call`, `convert_openai_to_gemini`).
- Updated `GeminiRESTDriver` (`src/toas/llm.py`, both JSON and SSE) to preserve provider `modelVersion` as `BackendResponse.model` (`llm_call.payload.response_model`), provider `functionCall.id` (falling back to synthetic ID only when absent), and sibling `part.thoughtSignature` as `thought_signature` on `response.tool_calls`.
- Enabled `native_tool_round_trip` tagging (`src/toas/runtime/step_generation_runtime.py`) and correlated native projection (`src/toas/runtime/model_invocation_contracts.py`, `src/toas/runtime/native_tool_results.py`) for `gemini-rest` when explicit native advertisement is active, while stripping `thought_signature` if projecting for OpenAI-compatible targets.
- Projected `assistant` `tool_calls` into Gemini `model` `functionCall` parts (preserving `id` and `thoughtSignature`) and `role: "tool"` messages into merged Gemini `user` `functionResponse` parts (`id`, resolved `name`, `response.output`).

## Verification — 2026-12-17

### Live verification (`gemini-4-hydrogen`, JSON and SSE)

Ran fresh 3-step `toas step` flows (`TOAS_RPC_MODE=off`, `TOAS_LLM_TRACE=full`, `lane = "native"`, `native_tools = ["echo"]`) against live `https://generativelanguage.googleapis.com` (`gemini-4-hydrogen`) for both `streaming_mode = "disabled"` (JSON) and `streaming_mode = "enabled"` (SSE):

- **JSON (`streaming_mode = "disabled"`)**:
  - Step 1 recorded `response_model = "gemini-4-hydrogen"`, `id = "call_13849548493266943765"`, `thought_signature` (360 chars), and staged 1 editable YAML `echo` plan.
  - Step 2 executed locally (`[OK] echo: corr-token-disabled`) with zero HTTP calls.
  - Step 3 sent correlated `['user', 'assistant', 'tool', 'user']` messages (carrying `call_13849548493266943765` + `thoughtSignature` on `functionCall` and matching `id`/`name`/`response` on `functionResponse`). Gemini returned HTTP 200 and answered `corr-token-disabled`.
- **SSE (`streaming_mode = "enabled"`)**:
  - Step 1 recorded `response_model = "gemini-4-hydrogen"`, `id = "call_12853283193010573119"`, `thought_signature` (404 chars), and staged 1 editable YAML `echo` plan.
  - Step 2 executed locally (`[OK] echo: corr-token-enabled`) with zero HTTP calls.
  - Step 3 sent correlated `['user', 'assistant', 'tool', 'user']` messages with `call_12853283193010573119` + `thoughtSignature` preserved. Gemini returned HTTP 200 and answered `corr-token-enabled`.

### Deterministic tests and repository checks

- Added JSON/SSE provider metadata preservation tests (`test_gemini_rest_preserves_provider_metadata_json_and_sse`), expanded converter tests (`test_gemini_rest_converter_branches`), updated `test_gemini_native_advertisement_on_step_wire` to assert correlated Gemini follow-ups, and added `test_gemini_native_result_correlation_scenarios` covering multi-call batches (mixed `thoughtSignature` presence), `lane_switch` fallback, `edited_result` fallback, and `openai_switch` isolation.
- Full `./scripts/check.sh` passed (100.00% statement coverage, acceptance tests, Ruff, mypy, workboard invariants, and tightened Pylint design-metric ratchet).
