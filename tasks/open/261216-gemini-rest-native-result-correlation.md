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

- [ ] Preserve `part.thoughtSignature`, provider `functionCall.id`, and `modelVersion` (`actual_model`) in `GeminiRESTDriver` (JSON and SSE) and durable `llm_call` records.
- [ ] Project correlated native `functionCall` (including `thoughtSignature` and `id`) and `functionResponse` parts on Gemini REST follow-up turns under explicit native lane, without regressing OpenAI-compatible wire behavior or non-native lanes.
- [ ] Cover with deterministic unit/loopback tests (100% coverage) and verify live against `gemini-4-hydrogen` using `GEMINI_TOAS_API_KEY`.
- [ ] Record verification evidence here and update the parent `260803-tool-intent-ingress-separation`.
