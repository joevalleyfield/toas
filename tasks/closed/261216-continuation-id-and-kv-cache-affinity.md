Filed as: 261216-continuation-id-and-kv-cache-affinity
FKA:
AKA: continuation id and kv-cache affinity
Legacy index:

keywords: follow-on, feature, transport, config, implementation, performance, compatibility

Parent: `261126-opencode-go-subscription`
Related: `261206-llama-server-cache-hints`; `261216-gemini-rest-native-result-correlation`

# Continuation ID and KV-cache affinity

## Intent

Derive a provider-agnostic continuation/session ID from TOAS lineage and map it per endpoint onto cache-affinity headers or request fields so prefix matching and KV-caching work across multi-turn steps.

## Context & Motivation

TOAS currently only threads `llama-server`-specific KV-cache hints (`generation.id_slot` and `generation.cache_prompt` in `src/toas/backend_policy.py`), and `GeminiRESTDriver` strips both (`src/toas/llm.py`). Neither `OpenAIDriver` nor `GeminiRESTDriver` sends a continuation/session identifier (such as `prompt_cache_key`, a session/continuation header, or proxy routing key) on outbound requests.

As a result, multi-turn `toas step` runs against load-balanced cloud providers, gateways, or subscription proxies (including the OpenCode Go subscription front in `261126-opencode-go-subscription`) lack prefix-cache affinity across turns. Because TOAS is graph-native (sessions can branch by editing prior turns), continuation identity should be derived cleanly from TOAS session/lineage state rather than hardcoded per provider or rotated on every step.

## In Scope

- [x] Define a provider-agnostic continuation-ID derivation surface with configurable strategies (`off`, `session`, `branch`, `literal:<id>`), aligning with the session-id strategy front in `261126-opencode-go-subscription`.
- [x] Separate derivation from endpoint wire projection so each endpoint/provider maps the continuation ID explicitly to its expected carrier(s) (`header:<name>` and/or `body:<field>` via `backend.continuation_carriers`), defaulting to empty/omitted for strict endpoints and rejecting `body:*` on `gemini-rest`.
- [x] Record the effective continuation-ID strategy/value/carriers in durable `llm_call` audit records (and `--preview-request`) without leaking secrets, and capture normalized `usage.cached_tokens` in `llm_call` for both OpenAI-shaped (`prompt_tokens_details.cached_tokens`, `input_tokens_details.cached_tokens`, `prompt_cache_hit_tokens`, `cache_read_input_tokens`) and Gemini-shaped (`usageMetadata.cachedContentTokenCount`) responses.
- [x] Cover derivation, branching semantics, endpoint wire projection (OpenAI-compatible and Gemini REST), `cached_tokens` capture, and opt-out/strict-endpoint safety with deterministic tests (100% coverage).

## Out of Scope

- OpenCode Go subscription authentication, billing, or user-agent spoofing (remains on `261126-opencode-go-subscription` and its other follow-ons).
- Explicit Gemini `cachedContent` resource lifecycle management (creating/refreshing/deleting server-side cache objects).

## Open Design Questions

1. **Lineage derivation unit**: For branching transcripts, should the default strategy hash the session root / journal identity (maximizing prefix-cache hits across siblings that share a prefix) or the branch tip's lineage?
2. **Provider wire contracts**: Confirm the exact header/field names required by OpenCode Go (from `opencode.ai/docs/console/go/`), OpenAI-compatible gateways (`prompt_cache_key`), and Gemini REST routing/caching before finalizing endpoint defaults.

## Acceptance Criteria

1. [x] Multi-turn `toas step` requests on a configured endpoint emit a stable continuation ID on the configured wire carrier(s) (header or body field) across turns and record it in `llm_call` audit output alongside normalized `usage.cached_tokens`.
2. [x] Endpoints without an explicit mapping emit no unexpected headers or body fields (zero regression on strict OpenAI-compatible and Gemini REST endpoints).
3. [x] Branching and strategy switches behave deterministically per the documented contract, with 100% test coverage and passing `./scripts/check.sh`.

## Implementation & Verification (2026-12-16)

- **Provider wire survey:** Confirmed carrier contracts across OpenAI/Azure (`body:prompt_cache_key`, <=64 chars), OpenCode Go/Zen (`header:x-opencode-session`, mandatory), OpenRouter (`header:x-session-id` or `body:session_id`/`body:prompt_cache_key`), Fireworks (`header:x-session-affinity` or `body:prompt_cache_key`/`body:user`), xAI Grok (`header:x-grok-conv-id` or `body:prompt_cache_key`), vLLM (`header:x-session-id`), SGLang (`body:session_id` or `header:X-SMG-Routing-Key`), and Gemini REST (strict JSON body with no `prompt_cache_key`; gateways use `header:x-session-affinity` / `header:x-session-id`).
- **Derivation & projection (`src/toas/runtime/continuation_affinity.py`):**
  - Added `backend.continuation_id_strategy` (`off` | `session` | `branch` | `literal:<id>`) and `backend.continuation_carriers` (`dict[str, tuple[str, ...]]` keyed by endpoint ID or `"default"`, accepting `header:<name>` / `body:<field>`).
  - `session` hashes the content-addressed root message ID (predicting `message_id_for(parent=None, ...)` on Turn 1 before persistence so Turn 1 and Turn 2 emit the exact same `toas_<16-hex>` key); `branch` hashes `(root_id, fork_ids)` so linear turns stay stable while sibling branches diverge.
  - Rejects reserved auth/transport headers (`Authorization`, `x-goog-api-key`, `x-api-key`, etc.) and refuses `body:*` on `provider = "gemini-rest"` before HTTP with an audited error.
  - Threaded `Settings.extra_headers` through `OpenAIDriver` (JSON & SSE) and `GeminiRESTDriver` (JSON & SSE), recorded `llm_call.payload["continuation"]`, and surfaced it in `--preview-request`.
- **Cached-token capture (`src/toas/llm.py`, `src/toas/llm_gemini_wire.py`):**
  - Unified `_extract_usage_dict` across OpenAI streaming and non-streaming to extract normalized `usage["cached_tokens"]` from `prompt_tokens_details.cached_tokens`, `input_tokens_details.cached_tokens`, `prompt_cache_hit_tokens`, and `cache_read_input_tokens`.
  - Unified Gemini `usageMetadata` extraction in `extract_gemini_usage` (JSON & SSE) to capture `cachedContentTokenCount` as `usage["cached_tokens"]`.
- **Live verification:**
  - Local `Qwen 4 A3B Q8_K_XL` (`http://localhost:8081/v1`, `continuation_id_strategy = "session"`, `continuation_carriers = ["header:x-session-id", "body:prompt_cache_key"]`): Turn 1 and Turn 2 emitted identical `toas_ff29ba6e39892d46`; `llm_call.payload["usage"]["cached_tokens"]` rose from `0` (Turn 1) to `719` of `745` prompt tokens (Turn 2).
  - Live `gemini-4-hydrogen` (`https://generativelanguage.googleapis.com`, `continuation_carriers = ["header:x-session-affinity"]`): HTTP 200 with `continuation = {'strategy': 'session', 'value': 'toas_db6884ccc1d1d9b1', 'carriers': ['header:x-session-affinity']}` recorded in `llm_call`.
- **Tests:** Added `tests/test_continuation_affinity.py` covering strategy/carrier validation, session/branch/literal derivation, Turn 1 → Turn 2 stability, OpenAI & Gemini loopback JSON/SSE header+body wire verification, Gemini `body:*` refusal, `--preview-request`, and `usage.cached_tokens` capture.
