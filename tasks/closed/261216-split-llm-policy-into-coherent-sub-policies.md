Filed as: 261216-split-llm-policy-into-coherent-sub-policies
FKA:
AKA: split llm policy into coherent sub-policies; restore backend vs llm boundary
Legacy index:

Related: `261216-continuation-id-and-kv-cache-affinity`; `261216-asset-backed-baseline-config-and-provider-profiles`; `261126-opencode-go-subscription`

keywords: active, refactor, config, llm, backend, architecture

# Split `LLMPolicy` into coherent sub-policies and restore `[backend]` vs `[llm]` boundary

## Intent

Keep `[backend]` strictly for managed-local server process lifecycle (`mode`, `managed_local`), move continuation/KV-cache affinity under `[llm.continuation]`, and split `LLMPolicy` into coherent nested sub-policies so it sits comfortably below the `R0902` attribute ceiling and cleanly accommodates future per-endpoint wire policies (`user_agent`, `provider_profiles`, headers).

## Context & Motivation

In `yqktzuxs`, `continuation_id_strategy` and `continuation_carriers` were placed on `BackendPolicy` because `LLMPolicy` (10 fields) and `EndpointCatalogEntry` (13 fields) were already pinned at their Pylint `R0902` ceilings. That split endpoint wire configuration across `[llm]` and `[backend]` even though `[backend]` owns local process management (`mode`, `managed_local`) while `[llm]` owns HTTP endpoint catalogs, auth, protocol, and wire adaptations.

## In Scope

- [x] Move continuation affinity out of `BackendPolicy` (`[backend]`) into a dedicated `LLMContinuationPolicy` under `[llm.wire.continuation]` (also accepting `[llm.continuation]` in `toas.toml`).
- [x] Split `LLMPolicy` into coherent sub-policies (`wire: LLMWirePolicy` holding `effort_mappings` and `continuation: LLMContinuationPolicy`, defined in `src/toas/config_llm.py` and re-exported from `src/toas/config.py`, with read-only compatibility properties `llm.effort_mappings` and `llm.continuation`) so `LLMPolicy` stays within `R0902` and `BackendPolicy` returns strictly to `mode` and `managed_local`.
- [x] Update config parsing (supporting nested dotted keys in `_field_default_for_key`), overrides, help catalog, `continuation_affinity.py`, and tests.
- [x] Verify 100% coverage, clean metrics ratchet, and full `./scripts/check.sh`.
