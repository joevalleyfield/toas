Filed as: 261218-keyed-toml-table-for-llm-endpoints
FKA:
AKA: keyed toml table for llm.endpoints
Legacy index:

keywords: historical, refactor, config, llm, endpoints, architecture

Related: `261218-continuation-toas-policy-round-trip-for-endpoints-and-model-selection`; `261216-split-llm-policy-into-coherent-sub-policies`

# Keyed TOML table for llm.endpoints

## Intent

Promote [llm.endpoints.<id>] to a canonical keyed TOML table (with [[llm.endpoints]] list-to-map read compatibility) so cross-scope merges and session updates are sparse, dotted llm.endpoints.<id>.* paths work natively in /config set and --scope writes, and the temporary /config set llm.endpoints block can be lifted.

## Context & Motivation

`llm.endpoints` is currently stored as an array-of-tables (`[[llm.endpoints]]` with `id = "..."`), unlike `[llm.targets.<id>]`, `[spill.profiles.<name>]`, `[llm.wire.user_agents]`, and `[llm.wire.continuation.carriers]`. Because lists cannot deep-merge by key across scopes (`global -> user -> workspace -> session`), any scoped or in-session update (including `/models refresh` and `/config endpoint set`) has to rewrite the entire endpoint list, and `/config set llm.endpoints ...` had to be explicitly blocked in `261218-continuation-toas-policy-round-trip-for-endpoints-and-model-selection`.

Meanwhile, `/config show` already projects endpoint fields as multi-dot paths (`llm.endpoints.<id>.<field>`, e.g., `llm.endpoints.local.generation.cache_prompt`) and `261216-split-llm-policy-into-coherent-sub-policies` established multi-dot nested sub-policy key parsing.

## In Scope

- [x] Accept `[llm.endpoints.<id>]` as the canonical keyed TOML table shape in config loading, override merging, and TOML serialization (`src/toas/config_overrides.py`, `src/toas/config.py`, `src/toas/runtime/scoped_config.py`).
- [x] Preserve backward-compatible read normalization for legacy `[[llm.endpoints]]` arrays-of-tables (converting list entries with `id` into `{id: {...}}` before merging, matching `_target_map` for `llm.targets`).
- [x] Support sparse cross-scope endpoint overrides (e.g., workspace `[llm.endpoints.gw.generation] effort = "low"` overlaying a user-level endpoint without re-declaring `base_url` or clobbering sibling endpoints) and define an explicit cross-scope deletion/tombstone mechanism for removing an inherited endpoint.
- [x] Enable native dotted addressing `llm.endpoints.<id>.<field>` (including `generation.*` and `rate_limit.*`) in `/config set`, `/config unset`, and `--scope` writes, lifting the temporary block on `llm.endpoints` and letting `/config endpoint set` delegate to the same sparse path.
- [x] Switch `/models refresh` and `/config endpoint` session `config_update` payloads to emit sparse `{id: {...}}` table updates instead of full-catalog list rewrites.
- [x] Update continuation `TOAS:POLICY` serialization, help docs, and tests to cover `[llm.endpoints.<id>]` and legacy `[[llm.endpoints]]` compatibility.

## Out of Scope

- Removing read support for legacy `[[llm.endpoints]]` configs.
- Persisting ephemeral `/models refresh` catalogs outside session state.

## Acceptance Criteria

1. `[llm.endpoints.<id>]` merges sparsely across global, user, workspace, and session scopes without clobbering sibling endpoints or unrelated fields.
2. Existing `[[llm.endpoints]]` configs continue to load identically via list-to-map normalization.
3. `/config set llm.endpoints.<id>.<field> <value>` (including `--scope user|workspace|session`) works natively and shares validation with `/config endpoint set`.
4. `./scripts/check.sh` passes with 100% coverage and zero lint/type/metric regressions.


## Completion — 2026-12-18

Implemented keyed endpoint tables and sparse catalog mutations through the ordinary config commands, model refresh, scoped TOML writer, graph reducer and branch reconstruction. Decided (cycle) to preserve historical array replacement semantics, including omission of a removed endpoint. Keyed maps merge sparsely, endpoint removal uses an explicit `__op__ = "unset"` tombstone, and migration of a legacy file or snapshot carries `__replace__ = true`. Explicit dotted field unsets after a legacy snapshot relinquish just that field to the lower scope while preserving catalog membership and unrelated snapshot fields. Endpoint IDs containing dots use the declared field suffix for native addressing and quoted TOML table names.

Verified normal CLI commands in separate invocations against an isolated global and workspace config: workspace effort edit produced only `[llm.endpoints."gateway.local".generation]`, session default model changed `base -> tuned` with a compact result, `/config show ... --sources` named the workspace file, unset restored `base`, and the backup endpoint tombstone did not remove the other route. Journal records remained append-only. Source-linked legacy snapshot replay, sparse set/unset, profile validation, quoted IDs, and remove/re-add with successor continuation and target selection have direct regression coverage. `/models refresh` retains only the observed catalog delta, and continuation omits refresh catalog dumps.

Full `./scripts/check.sh`: 5374 passed, 9 skipped, 34609 statements at 100%, 17 acceptance scenarios, timing, Ruff, Mypy, workboard and metric ratchet passed (debt 397.85). Operator trial output: `/tmp/toas-keyed-final.MXIX2E`.

## Release Note

Configure endpoints with named TOML tables and sparse dotted `/config set` and `/config unset` commands across scopes. Legacy endpoint arrays and journal snapshots retain their previous meaning, inherited endpoints can be explicitly removed, and model refresh updates only the selected catalog.
