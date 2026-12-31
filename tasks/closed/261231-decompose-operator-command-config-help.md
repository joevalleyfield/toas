Filed as: 261231-decompose-operator-command-config-help
FKA:
AKA: decompose operator_command_config_help; config help burn-down
Legacy index:

keywords: runtime, decomp, historical, maintainability, config, decomposition

Related: `260627-release-process-and-weekly-release-lane`

# Decompose operator_command_config_help.py and unify config/target helpers

## Intent

Decompose `src/toas/runtime/operator_command_config_help.py` (1,375 lines, `10.46` normalized design-metric debt across 19 baseline entries — tied for #1 debt file in the repo) into cohesive `<= 500`-line module(s) with zero new Pylint design-metric violations, eliminate duplicated model/target/notice logic, and update `scripts/metrics_baseline.json` via `--update-ratchet` while preserving all `/config` and `/help` command behavior and existing caller/test contracts.

## Context & Motivation

`src/toas/runtime/operator_command_config_help.py` currently carries `10.46` normalized design-metric debt points across 19 baseline entries:

1. **Module length (`1.75` debt, `1375/500` lines):** Mixes `/config show` and topic overviews, `/config set|unset|restore|load|save|secret` value/file mutations, `/config endpoint bootstrap`, `/config target` CRUD/bulk-add, and `/help` command dispatch in one file.
2. **Bootstrap command complexity (`3.74` debt in `_config_endpoint_bootstrap_result`):** `25/12` branches, `29/15` locals, `82/50` statements, and `25/12` McCabe complexity, while duplicating bulk target promotion from `endpoint.models` with `_config_target_bulk_add_result`.
3. **Target CRUD & parsing (`2.17` debt in `_config_target_result` and `_parse_target_field`):** `24/12` branches, `24/12` McCabe complexity, and `8/6` returns in `_config_target_result`; `7/6` returns and `14/12` complexity in `_parse_target_field`.
4. **Show & overview rendering (`2.80` debt across `_config_show_result`, `_config_overview`, `_config_models_overview`, `_config_target_overview`, `_config_set_result`):** Duplicates branch-model/invocation resolution between `_config_overview` and `_config_models_overview`, duplicates `__migration__`/`__diagnostics__` notice formatting across entrypoint/overview/show, and keeps a 183-line `_config_show_result`.

## In Scope

- [x] Split `src/toas/runtime/operator_command_config_help.py` into cohesive `<= 500`-line module(s) under `src/toas/runtime/` (keeping `operator_command_config_help.py` as the public `/config` & `/help` command facade and preserving imports used by `operator_command_registry.py`, `model_setup.py`, and existing tests).
- [x] Extract shared helpers to eliminate duplicated branch-model invocation resolution (`_config_overview` / `_config_models_overview`), `__migration__` / `__diagnostics__` notice formatting, and bulk target promotion (`_config_endpoint_bootstrap_result` / `_config_target_bulk_add_result`), and use tabular/focused parsing for `_parse_target_field`, `_config_endpoint_bootstrap_result`, `_config_target_result`, and `_config_show_result`.
- [x] Preserve all `/config` and `/help` outputs, error messages, `policy_update` / `config_update` / `secret_update` / `config_save` / `config_load_resolution` payloads, and `100.00%` statement coverage across `operator_command_config_help.py` and any extracted modules.
- [x] Run `uv run python scripts/check_metrics.py --update-ratchet` and verify `scripts/check_metrics.py` and the full `./scripts/check.sh` suite pass.

## Out of Scope

- Changing `/config` or `/help` transcript syntax, template prose, config precedence rules, or `docs/capabilities.md` behavior contracts.
- Refactoring `src/toas/llm.py` or `src/toas/graph.py`.

## Acceptance Criteria

1. `src/toas/runtime/operator_command_config_help.py` and any newly extracted module(s) under `src/toas/runtime/` are each `<= 500` lines and introduce zero new Pylint design-metric violations (`scripts/check_metrics.py`), eliminating or burning down the `10.46` debt in `operator_command_config_help.py`.
2. `scripts/metrics_baseline.json` is monotonically lowered via `uv run python scripts/check_metrics.py --update-ratchet`.
3. All existing `/config` and `/help` operator commands remain intact, pass targeted and full tests at `100.00%` coverage, and are verified end-to-end via live `toas step` output inspection.
4. `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` passes completely.

## Completion

- Extracted `src/toas/runtime/operator_config_overviews.py` (305 lines), `src/toas/runtime/operator_config_show.py` (285 lines), and `src/toas/runtime/operator_config_target_ops.py` (454 lines), reducing `src/toas/runtime/operator_command_config_help.py` from 1,375 to 436 lines while keeping its public facade and re-exports intact.
- Unified branch-model invocation resolution (`_resolve_active_model_view`), `__migration__` / `__diagnostics__` notice rendering (`prepend_diagnostic_notice`, `append_config_notices`), bulk target promotion (`_promote_endpoint_targets`), and tabular dispatch/parsing (`_TARGET_FIELD_PARSERS`, `_TARGET_ACTIONS`, `_parse_bootstrap_args`).
- Burned down all 19 baseline design-metric entries (`10.46` debt -> `0.00`; total repo debt `194.64` -> `184.19`, `390` -> `371` entries) via `scripts/check_metrics.py --update-ratchet`.
- Verified `100.00%` statement coverage across all four modules, `ruff check`/`ruff format --check`/`mypy`, fast pytest sweep, and live E2E `toas step --offline` outputs.

## Release Note

none
