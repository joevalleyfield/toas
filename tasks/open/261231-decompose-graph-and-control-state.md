Filed as: 261231-decompose-graph-and-control-state
FKA:
AKA: decompose graph.py and graph_control_state_edges.py; graph burn-down
Legacy index:

keywords: runtime, decomp, active, maintainability, graph, policy, decomposition

Related: `260627-release-process-and-weekly-release-lane`

# Decompose graph.py and consolidate control-state reduction

## Intent

Decompose `src/toas/graph.py` (1,597 lines, 13 baseline design-metric entries) and `src/toas/graph_control_state_edges.py` (440 lines, 5 baseline entries in `active_policy_state`) into cohesive `<= 500`-line modules with zero new Pylint design-metric violations, eliminate 1:1 pass-through wrapper functions and circular reach-back imports, unify duplicated policy-domain and lineage-filtering logic across `active_policy_state` and `branch_policy_provenance`, and lower `scripts/metrics_baseline.json` via `--update-ratchet` while preserving all `toas.graph` and `toas.graph_control_state_edges` public behavior.

## Context & Motivation

Tracing a real journal read and policy reduction across `src/toas/graph.py` and `src/toas/graph_control_state_edges.py` exposes 18 baseline design-metric violations and structural coupling:

1. **Monolithic policy state reducer (`active_policy_state` — 5 entries in `graph_control_state_edges.py`):** `47/12` branches, `34/15` locals, `129/50` statements, `45/12` McCabe complexity, and `7/5` nested blocks. It duplicates grant editing (`add`/`remove`/`unset`/`reset` on `shell.allowed_commands`), target updates (`llm.target`), scalar `set`/`unset`/`restore`, and key canonicalization (`shell.allowed` -> `shell.allowed_commands`) across `policy_override`, `shell_scope_grant`, `target_selection`, and `config_override`, while `active_command_context`, `active_workspace_scope`, and `active_policy_state` repeat `related_to` / `lineage_ids` filtering and rely on circular reach-back imports (`from .graph import message_lineage`, `from .graph import append_nodes`).
2. **Duplicate domain classification (`branch_policy_records` / `branch_policy_provenance` in `graph.py`):** Lives in `graph.py` rather than with control-state reduction and repeats the same `shell.allowed` / `shell.allowed_commands` / `llm.target` key-to-domain mapping.
3. **Pass-through facade bloat (`graph.py` — 1,597 lines, 13 entries):** `graph.py` wraps ~35 functions from `graph_control_state_edges`, `graph_record_writers`, `graph_index_edges`, `graph_rotation_edges`, `graph_stitch_edges`, and `graph_message_edges` in 1:1 pass-through wrappers instead of direct re-exports, and mixes journal I/O, message lineage/writing (`_lineage`, `bind_parent_id`, `write_message_events`, `write_projected_channel_turns`), and non-message record writers (`write_llm_call_record`, `write_command_result_record`, `write_concept_graph_projection_record`, etc.) in one `1.6k`-line module.

## In Scope

- [ ] Decompose `active_policy_state` and shared lineage-event filtering in `src/toas/graph_control_state_edges.py`, move `branch_policy_records` and `branch_policy_provenance` alongside it with shared policy-domain classification, and eliminate circular `from .graph import ...` reach-back imports where clean.
- [ ] Replace 1:1 pass-through wrappers in `src/toas/graph.py` with direct re-exports (defaulting injected callbacks like `append_nodes_fn` / `lineage_fn` where existing test harnesses still pass explicit stubs), and split record writers / message lineage & projection helpers into cohesive `<= 500`-line modules so `graph.py` and extracted sibling modules each stay `<= 500` lines with zero new violations.
- [ ] Reduce complexity/arg/local/statement/branch violations on `write_llm_call_record`, `write_command_result_record`, `write_concept_graph_projection_record`, `write_message_events`, `write_projected_channel_turns`, `_lineage`, and `bind_parent_id` while preserving existing flat keyword and `**model_call` callers, journal schemas, and `toas.graph` public exports.
- [ ] Verify `100.00%` statement coverage across all touched/extracted graph modules, inspect live `toas step` / `toas history` / `toas llm-input` / `/config show --sources` journal reads end-to-end, run `uv run python scripts/check_metrics.py --update-ratchet`, and run the full check suite.

## Out of Scope

- Changing `.toas/events.jsonl` record schemas, message ID hashing, rollover semantics, or `/config` / `/help` output formats.
- Refactoring `cli_dispatch_ops.py`, `experiments/`, or `tools_cluster/`.

## Acceptance Criteria

1. `src/toas/graph.py`, `src/toas/graph_control_state_edges.py`, and all newly extracted `graph_*.py` modules are each `<= 500` lines, introduce zero new Pylint design-metric violations, and substantially burn down or eliminate the 18 baseline violations across `graph.py` and `graph_control_state_edges.py`.
2. `scripts/metrics_baseline.json` is monotonically lowered via `uv run python scripts/check_metrics.py --update-ratchet`.
3. Existing public imports from `toas.graph`, `toas.graph_control_state_edges`, `toas.graph_record_writers`, and `toas.graph_message_edges` remain intact, achieve `100.00%` statement coverage, and pass live end-to-end CLI/journal checks (`toas step`, `toas history`, `toas llm-input`, `/config show --sources`).
4. `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` passes completely.
