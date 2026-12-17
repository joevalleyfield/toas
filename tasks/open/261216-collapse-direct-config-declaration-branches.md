Filed as: 261216-collapse-direct-config-declaration-branches
FKA:
AKA: collapse direct config declaration branches in step_runtime
Legacy index:

keywords: active, refactor, runtime, config, debt

# Collapse duplicated branches in `_branch_config_from_direct_declarations`

## Intent

Collapse the duplicated `_apply_live_config_update` + `applied = True` branches in `_branch_config_from_direct_declarations` (`src/toas/runtime/step_runtime.py`) so each branch binds `update` and converges on a single application site, preserving exact runtime and provenance semantics while lowering design-metric debt.

## In Scope

- [ ] Converge duplicated `_apply_live_config_update` / `applied = True` call sites in `_branch_config_from_direct_declarations` (following `AGENTS.md`: diverge on data, converge on instantiation).
- [ ] Preserve all existing branch-config declaration semantics (`config_override`, `policy_override`, `/config set|unset|restore`, `/config endpoint add|set|remove`, etc.).
- [ ] Ratchet `scripts/metrics_baseline.json` if any ceilings drop cleanly.
- [ ] Verify 100% coverage and full `./scripts/check.sh`.
