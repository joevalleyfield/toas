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

- [ ] Define a provider-agnostic continuation-ID derivation surface with configurable strategies (e.g., `off`, per-session / root-lineage, per-branch, or operator-supplied), aligning with the session-id strategy front in `261126-opencode-go-subscription`.
- [ ] Separate derivation from endpoint wire projection so each endpoint/provider maps the continuation ID explicitly to its expected carrier (e.g., OpenAI-compatible `prompt_cache_key`, custom HTTP header such as `x-session-id` / provider-specific continuation header, or omitted for strict endpoints that reject unknown fields).
- [ ] Record the effective continuation-ID strategy/value (or provenance) in durable `llm_call` audit records without leaking secrets.
- [ ] Cover derivation, branching semantics, endpoint wire projection (OpenAI-compatible and Gemini REST), and opt-out/strict-endpoint safety with deterministic tests (100% coverage).

## Out of Scope

- OpenCode Go subscription authentication, billing, or user-agent spoofing (remains on `261126-opencode-go-subscription` and its other follow-ons).
- Explicit Gemini `cachedContent` resource lifecycle management (creating/refreshing/deleting server-side cache objects).

## Open Design Questions

1. **Lineage derivation unit**: For branching transcripts, should the default strategy hash the session root / journal identity (maximizing prefix-cache hits across siblings that share a prefix) or the branch tip's lineage?
2. **Provider wire contracts**: Confirm the exact header/field names required by OpenCode Go (from `opencode.ai/docs/console/go/`), OpenAI-compatible gateways (`prompt_cache_key`), and Gemini REST routing/caching before finalizing endpoint defaults.

## Acceptance Criteria

1. Multi-turn `toas step` requests on a configured endpoint emit a stable continuation ID on the configured wire carrier (header or body field) across turns and record it in `llm_call` audit output.
2. Endpoints without an explicit mapping emit no unexpected headers or body fields (zero regression on strict OpenAI-compatible and Gemini REST endpoints).
3. Branching and strategy switches behave deterministically per the documented contract, with 100% test coverage and passing `./scripts/check.sh`.
