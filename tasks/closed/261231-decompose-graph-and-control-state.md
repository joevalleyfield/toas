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

- [x] Decompose `active_policy_state` and shared lineage-event filtering in `src/toas/graph_control_state_edges.py`, move `branch_policy_records` and `branch_policy_provenance` alongside it with shared policy-domain classification, and eliminate circular `from .graph import ...` reach-back imports where clean.
- [x] Replace 1:1 pass-through wrappers in `src/toas/graph.py` with direct re-exports (defaulting injected callbacks like `append_nodes_fn` / `lineage_fn` where existing test harnesses still pass explicit stubs), and split record writers / message lineage & projection helpers into cohesive `<= 500`-line modules so `graph.py` and extracted sibling modules each stay `<= 500` lines with zero new violations.
- [x] Reduce complexity/arg/local/statement/branch violations on `write_llm_call_record`, `write_command_result_record`, `write_concept_graph_projection_record`, `write_message_events`, `write_projected_channel_turns`, `_lineage`, and `bind_parent_id` while preserving existing flat keyword and `**model_call` callers, journal schemas, and `toas.graph` public exports.
- [x] Verify `100.00%` statement coverage across all touched/extracted graph modules, inspect live `toas step` / `toas history` / `toas llm-input` / `/config show --sources` journal reads end-to-end, run `uv run python scripts/check_metrics.py --update-ratchet`, and run the full check suite.

## Out of Scope

- Changing `.toas/events.jsonl` record schemas, message ID hashing, rollover semantics, or `/config` / `/help` output formats.
- Refactoring `cli_dispatch_ops.py`, `experiments/`, or `tools_cluster/`.

## Acceptance Criteria

1. `src/toas/graph.py`, `src/toas/graph_control_state_edges.py`, and all newly extracted `graph_*.py` modules are each `<= 500` lines, introduce zero new Pylint design-metric violations, and substantially burn down or eliminate the 18 baseline violations across `graph.py` and `graph_control_state_edges.py`.
2. `scripts/metrics_baseline.json` is monotonically lowered via `uv run python scripts/check_metrics.py --update-ratchet`.
3. Existing public imports from `toas.graph`, `toas.graph_control_state_edges`, `toas.graph_record_writers`, and `toas.graph_message_edges` remain intact, achieve `100.00%` statement coverage, and pass live end-to-end CLI/journal checks (`toas step`, `toas history`, `toas llm-input`, `/config show --sources`).
4. `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` passes completely.

## Closure Evidence

- Decomposed `src/toas/graph.py` (1,597 lines) and `src/toas/graph_control_state_edges.py` (440 lines) into cohesive `<= 500`-line modules with an acyclic import graph (zero `from .graph import ...` reach-back imports and zero 1:1 pass-through wrappers):
  - `src/toas/graph_io_edges.py` (101 lines): `read_log`, `append_nodes`, `selected_history_sources`, `read_logical_history`, `utc_epoch_seconds`, `_read_jsonl_records`, `_segment_source_id`.
  - `src/toas/graph_message_edges.py` (384 lines): `_VIRTUAL_ROOT_SENTINEL_ID`, `message_id_for`, `resolve_message_id_matches`, `_default_parent`, decomposed `_lineage` (`_resolve_lineage_head`, `_resolve_head_by_turn_handle`), `_lineage_position_map`, `list_heads`, `bind_parent_id`, `lineage_or_message_events`, `message_view`, `message_lineage` (defaulting `lineage_fn=None`), `lineage_messages`, `project_llm_input`, `project_llm_input_from_messages`, and redaction/reasoning helpers.
  - `src/toas/graph_message_writers.py` (204 lines): decomposed `write_message_events` (`_build_node_metadata`, `_resolve_node_parent`, `_materialize_message_node`, `_flush_written_messages`) and `write_projected_channel_turns` (`_resolve_channel_base_head`).
  - `src/toas/graph_policy_state_edges.py` (342 lines): shared `_canonical_policy_key`, `_policy_domain`, `_resolve_lineage_ids`, `_iter_lineage_events`, and decomposed `active_policy_state` (`_apply_grant_edit`, `_reset_scope_scalars`, `_unset_scope_scalar`, `_set_scope_scalar`, `_POLICY_EVENT_HANDLERS`, `_build_policy_state_result`) plus `active_shell_scope_grants`, `active_config_overrides`, `active_target_selection`.
  - `src/toas/graph_control_state_edges.py` (193 lines): `branch_policy_records` and `branch_policy_provenance` (sharing `BRANCH_POLICY_KINDS` and `_policy_domain`), `active_command_context` and `active_workspace_scope` (sharing `_iter_lineage_events`), `surface_bindings`, `active_surface_id`, `write_session_successor_record`, and compatibility re-exports.
  - `src/toas/graph_record_writers.py` (399 lines): defaulted `append_nodes_fn=None` (and `reason=None` on `write_surface_bind_record`), tightened `write_policy_override_record`, `write_surface_guardrail_record`, and `write_command_result_record` via `TypedDict` + `Unpack`, and moved `ensure_anchor_record`, `write_command_request_record`, `write_command_result_record`, `write_staged_recovery_record`, `write_lens_artifact_record`, `write_tool_request_record`, `write_tool_result_record`, `append_state_step_records`, `state_step_records` here.
  - `src/toas/graph_projection_writers.py` (243 lines): `write_llm_call_record` (with `LlmCallOptions` `TypedDict` + `Unpack`, `_build_llm_call_payload`, `_apply_llm_call_response`), `write_compaction_projection_record`, `write_concept_graph_projection_record`, `active_compaction_projection`, and table-validated `coordination_state_records` / `latest_coordination_states` / `write_coordination_state_record`.
  - `src/toas/graph_transcript_edges.py` (169 lines): `summarize_event`, `alignment_anchor_index`, `_collect_transcript_overlays`, `project_transcript`.
  - `src/toas/graph.py` (354 lines): direct `as` re-exports of the public `toas.graph` surface plus `_toas_git_sha`, `toas_provenance_payload`, `write_toas_provenance_record`.
  - Updated `src/toas/graph_integrity_edges.py`, `src/toas/graph_hot_log.py`, and `src/toas/history_scrub.py` to import directly from `.graph_message_edges` / `.graph_io_edges`.
- Targeted coverage (`scripts/targeted_coverage.py`) across `toas.graph` and all 9 touched/extracted `toas.graph_*` modules: 1,606 passed, 1,317 statements, 0 missed (`100.00%`).
- Metrics ratchet (`uv run python scripts/check_metrics.py --update-ratchet`): removed all 20 entries across `graph.py` (13), `graph_control_state_edges.py` (5), and `graph_record_writers.py` (2), lowering grandfathered debt from 173.52 (351 entries) to 155.00 (331 entries) with zero new violations.
- Live E2E verification via fresh `toas` processes in a disposable temp workspace (`toas step` with `/config set shell.assistant_timeout_s 15`, `/shell add pytest`, `/config show --sources`, `toas transcript`, `toas history`, `toas llm-input --envelope`) confirmed session-scoped policy provenance `[source=session (...)]`, lineage projection, and `.toas/events.jsonl` durability.
- Full-suite verification in scratch workspace (`--no-colocate`): `uv run pytest --ignore=tests/vim -n 12 -q` reached 100.00% coverage (`43015` stmts, `0` missed; 6,126 passed, 9 skipped; only `tests/test_release_helpers.py::test_validate_all_releases_passes_on_real_repo` failed because `--no-colocate` scratch lacks `.git`), `tests/vim` passed (16 passed, 1 skipped), `tests/acceptance` passed (18 passed, 1 skipped), `ruff check`, `ruff format --check`, `mypy`, `sync_workboard.py --check`, and `check_metrics.py` all passed.

## Release Note

none
