Filed as: 261216-collapse-direct-config-declaration-branches
FKA:
AKA: collapse direct config declaration branches in step_runtime
Legacy index:

keywords: active, refactor, runtime, config, debt

# Collapse duplicated branches in `_branch_config_from_direct_declarations`

## Intent

Collapse the duplicated `_apply_live_config_update` + `applied = True` branches in `_branch_config_from_direct_declarations` (`src/toas/runtime/step_runtime.py`) so each branch binds `update` and converges on a single application site, preserving exact runtime and provenance semantics while lowering design-metric debt.

## In Scope

- [x] Converge duplicated `_apply_live_config_update` / `applied = True` call sites in `_branch_config_from_direct_declarations` (following `AGENTS.md`: diverge on data, converge on instantiation).
- [x] Preserve all existing branch-config declaration semantics (`config_override`, `policy_override`, `/config set|unset|restore`, `/config endpoint add|set|remove`, etc.).
- [x] Ratchet `scripts/metrics_baseline.json` if any ceilings drop cleanly.
- [x] Verify 100% coverage and full `./scripts/check.sh`.

## Implementation Notes

- Collapsed the 5 duplicated `_apply_live_config_update` + `applied = True` sites in the `/config ` declaration loop of `_branch_config_from_direct_declarations` (`src/toas/runtime/step_runtime.py`) so each branch binds `update: dict | None` and converges on a single `if update is not None:` application site.
- Removed redundant `source_id = node.get("id")` re-fetch and temporary locals (`value`, `field`, `source_message_id`, `adjacent_update`) without introducing any pass-through helpers.
- Ratcheted `scripts/metrics_baseline.json` via `scripts/check_metrics.py --update-ratchet`:
  - `src/toas/runtime/step_runtime.py:<module>:C0302`: `2008` -> `1983`
  - `src/toas/runtime/step_runtime.py:_branch_config_from_direct_declarations:R0914`: `27` -> `23`
  - `src/toas/runtime/step_runtime.py:_branch_config_from_direct_declarations:R0915`: `75` -> `67`

## Verification

- `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`:
  - `5080 passed, 9 skipped, 17 deselected`, `100.00%` coverage (`31972` stmts, `0` miss)
  - `17 passed` acceptance tests
  - `ruff`, `mypy` (203 source files), workboard invariants, and metrics ratchet (`653` grandfathered entries, debt `465.03`) all passed.
