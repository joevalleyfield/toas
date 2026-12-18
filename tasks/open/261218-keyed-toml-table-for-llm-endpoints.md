Filed as: 261218-keyed-toml-table-for-llm-endpoints
FKA:
AKA: keyed toml table for llm.endpoints
Legacy index:

keywords: active, refactor, config, llm, endpoints, architecture

Related: `261218-continuation-toas-policy-round-trip-for-endpoints-and-model-selection`; `261216-split-llm-policy-into-coherent-sub-policies`

# Keyed TOML table for llm.endpoints

## Intent

Promote [llm.endpoints.<id>] to a canonical keyed TOML table (with [[llm.endpoints]] list-to-map read compatibility) so cross-scope merges and session updates are sparse, dotted llm.endpoints.<id>.* paths work natively in /config set and --scope writes, and the temporary /config set llm.endpoints block can be lifted.

## Context & Motivation

`llm.endpoints` is currently stored as an array-of-tables (`[[llm.endpoints]]` with `id = "..."`), unlike `[llm.targets.<id>]`, `[spill.profiles.<name>]`, `[llm.wire.user_agents]`, and `[llm.wire.continuation.carriers]`. Because lists cannot deep-merge by key across scopes (`global -> user -> workspace -> session`), any scoped or in-session update (including `/models refresh` and `/config endpoint set`) has to rewrite the entire endpoint list, and `/config set llm.endpoints ...` had to be explicitly blocked in `261218-continuation-toas-policy-round-trip-for-endpoints-and-model-selection`.

Meanwhile, `/config show` already projects endpoint fields as multi-dot paths (`llm.endpoints.<id>.<field>`, e.g., `llm.endpoints.local.generation.cache_prompt`) and `261216-split-llm-policy-into-coherent-sub-policies` established multi-dot nested sub-policy key parsing.

## In Scope

- [ ] Accept `[llm.endpoints.<id>]` as the canonical keyed TOML table shape in config loading, override merging, and TOML serialization (`src/toas/config_overrides.py`, `src/toas/config.py`, `src/toas/runtime/scoped_config.py`).
- [ ] Preserve backward-compatible read normalization for legacy `[[llm.endpoints]]` arrays-of-tables (converting list entries with `id` into `{id: {...}}` before merging, matching `_target_map` for `llm.targets`).
- [ ] Support sparse cross-scope endpoint overrides (e.g., workspace `[llm.endpoints.gw.generation] effort = "low"` overlaying a user-level endpoint without re-declaring `base_url` or clobbering sibling endpoints) and define an explicit cross-scope deletion/tombstone mechanism for removing an inherited endpoint.
- [ ] Enable native dotted addressing `llm.endpoints.<id>.<field>` (including `generation.*` and `rate_limit.*`) in `/config set`, `/config unset`, and `--scope` writes, lifting the temporary block on `llm.endpoints` and letting `/config endpoint set` delegate to the same sparse path.
- [ ] Switch `/models refresh` and `/config endpoint` session `config_update` payloads to emit sparse `{id: {...}}` table updates instead of full-catalog list rewrites.
- [ ] Update continuation `TOAS:POLICY` serialization, help docs, and tests to cover `[llm.endpoints.<id>]` and legacy `[[llm.endpoints]]` compatibility.

## Out of Scope

- Removing read support for legacy `[[llm.endpoints]]` configs.
- Persisting ephemeral `/models refresh` catalogs outside session state.

## Acceptance Criteria

1. `[llm.endpoints.<id>]` merges sparsely across global, user, workspace, and session scopes without clobbering sibling endpoints or unrelated fields.
2. Existing `[[llm.endpoints]]` configs continue to load identically via list-to-map normalization.
3. `/config set llm.endpoints.<id>.<field> <value>` (including `--scope user|workspace|session`) works natively and shares validation with `/config endpoint set`.
4. `./scripts/check.sh` passes with 100% coverage and zero lint/type/metric regressions.
