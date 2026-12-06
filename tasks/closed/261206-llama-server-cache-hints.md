Filed as: 261206-llama-server-cache-hints
FKA:
AKA: add id_slot and cache_prompt support for llama-server
Legacy index:

keywords: historical, config, generation, llm, cache, coverage

# Add `id_slot` and `cache_prompt` support for `llama-server`

## Intent

Expose `llama-server` OpenAI-compatible cache-control hints (`id_slot` and `cache_prompt`) in `toas` generation configuration and environment overrides so callers such as `transcript-tree`'s `distill-toas` can pin background traffic to a dedicated KV cache slot.

## Context & Motivation

When `distill-toas` runs against a shared `llama-server` (`-np N` slots), rapid one-shot distillation windows cycle through KV cache slots and evict long-context interactive sessions. Supporting `generation.id_slot` and `generation.cache_prompt` (plus `TOAS_LLM_ID_SLOT` / `TOAS_LLM_CACHE_PROMPT`) allows isolating background traffic to a single slot via `toas.toml` (`TOAS_SYSTEM_CONFIG`) or per-invocation environment variables.

## In Scope

- [x] Add optional `id_slot: int | None = None` and `cache_prompt: bool | None = None` to `GenerationPolicy` and `TargetGenerationOverrides` in `src/toas/config.py`, plus parsing/choices in `src/toas/config_parsing.py` and target/endpoint merging in `src/toas/runtime/model_targets.py`.
- [x] Thread `id_slot` and `cache_prompt` (with `TOAS_LLM_ID_SLOT` / `TOAS_LLM_CACHE_PROMPT` env overrides) into `BackendGenerationPolicy.extra_body` in `src/toas/backend_policy.py` without mutating `NO_THINKING`, and exclude them from `GeminiRESTDriver` `generationConfig` in `src/toas/llm.py`.
- [x] Support `generation.id_slot` and `generation.cache_prompt` in `/config endpoint set`, `/config target set`, `serialize_operator_config_toml`, `build_config_sources`, and `src/toas/assets/help/config.yaml`.
- [x] Add unit tests covering config parsing, TOML round-trip, endpoint/target overrides, `BackendGenerationPolicy` / env overrides, and `GeminiRESTDriver` filtering.

## Progress Evidence

- Implemented config, backend policy, LLM filtering, config command/help updates, and unit tests.
- Promoted the shared optional-parse helpers used by `backend_policy.py`,
  `/config endpoint set`, and `/config target set` from private
  `_parse_optional_int_nonnegative` / `_parse_optional_bool` to public
  `parse_optional_int_nonnegative` / `parse_optional_bool` in
  `config_parsing.py`. Three modules were importing underscore-private names
  across the module boundary; `parse_config_value` cannot serve these call
  sites because it validates against `OperatorConfig` keys while the endpoint
  path also handles `models`, `api_key_source`, and `rate_limit.*`.
  `_is_unset_token` stays private (no external consumer).
- Verification: full gate green (`pytest` 4386 passed / 9 skipped, 100.00%
  coverage, `ruff` clean, `mypy` clean) and acceptance suite green
  (`pytest tests/acceptance -m acceptance` -> 17 passed). Re-ran the gate after
  the helper rename.
- Operator-perspective inspection of rendered help via `step.render_help_config()`:
  - `/config show generation` lists both new keys in `related keys`.
  - `/config values generation.id_slot` / `generation.cache_prompt` resolve to
    their `key_descriptions` text.
  - A cache-motivated search reaches them: `cache` matches both keys (one by key
    token, one by description), `slot` matches `generation.id_slot`.
- End-to-end `extra_body` inspection against `generation_policy_from_config`:
  - unset -> `None` (no cache keys emitted)
  - `TOAS_LLM_ID_SLOT=2 TOAS_LLM_CACHE_PROMPT=true` -> `{'id_slot': 2, 'cache_prompt': True}`
  - merge onto a `thinking_budget_tokens` base -> `{'thinking': {...}, 'id_slot': 2}`
  - `thinking_mode='disabled'` + `id_slot=0` -> `{'chat_template_kwargs': {...}, 'id_slot': 0}`
  - `NO_THINKING` remains `{'chat_template_kwargs': {'enable_thinking': False}}` in
    every case; it is never mutated.
- Noted and deliberately left alone: descriptions name `llama-server` explicitly
  even though the fields thread into any OpenAI-compatible `extra_body`. `id_slot`
  and `cache_prompt` are llama.cpp server parameters, so naming the backend is
  accurate and improves search, not a defect.

## Out of Scope

- Dedicated CLI flags on `toas step` (covered cleanly by `TOAS_SYSTEM_CONFIG`, `TOAS_LLM_ID_SLOT`, and `TOAS_LLM_CACHE_PROMPT`).

## Acceptance Criteria

1. Setting `generation.id_slot` and `generation.cache_prompt` in `toas.toml` (global, endpoint, or target) or via `TOAS_LLM_ID_SLOT` / `TOAS_LLM_CACHE_PROMPT` threads `"id_slot"` and `"cache_prompt"` into `extra_body` on OpenAI-compatible requests.
2. When unset (`None`), neither field is emitted in `extra_body` or serialized into `toas.toml`.
3. Full check gate passes with 100% coverage, `ruff`, and `mypy` clean, plus the acceptance suite.
4. Both keys are discoverable from the operator help surface (topic view, exact-key values query, and free-text search).
