Filed as: 261227-decompose-turn-telemetry
FKA:
AKA: decompose turn_telemetry; token estimation split; telemetry burn-down
Legacy index:

keywords: runtime, decomp, active, maintainability, projection, transcript, lsp

Parent: `260614-architecture-follow-through-coordination`
Related: `260627-release-process-and-weekly-release-lane`; `261226-decompose-step-runtime-frontier`

# Decompose turn_telemetry.py and simplify token/stamp handling

## Intent

Check how `src/toas/runtime/turn_telemetry.py` carries turn stamps and token totals through transcript edits, history resolution, and LSP inspection, simplify shared parsing, counting, and decoration logic while preserving existing transcript formats, and decompose `turn_telemetry.py` (950 lines, 13.20 normalized debt — #3 debt file in the repo) to shed `>= 6.55` normalized debt points and pass `scripts/check_metrics.py --release-gate` (`<= 250.93`).

## Context & Motivation

`uv run python scripts/release_tripwire.py` reports `debt gate (3.4%): NEEDS REFACTOR — current 257.48 vs target <= 250.93 (reduced 0.88%, need >= 3.4% (shed 6.55 more))`, with `src/toas/runtime/turn_telemetry.py` carrying `13.20` debt points across two distinct concerns:

1. **Token calibration and cumulative counting (`7.02` debt points):** `calibrate_token_estimator_ratio` (4.75 debt) and `compute_cumulative_tokens` (2.27 debt) duplicate `_llm_call` / `payload` usage extraction, and `compute_cumulative_tokens` duplicates its trailing token-summing loop for anchored vs unanchored histories.
2. **Turn stamp parsing, formatting, content filtering, and decoration (`5.28` + `0.90` module length debt):**
   - `parse_turn_stamp` (2.46 debt) uses an `if/elif` alias cascade and mixed token checks.
   - `format_turn_telemetry` (1.85 debt) duplicates field assembly across `compact` vs `inline`/`comment` styles.
   - `extract_human_user_content` (0.64 debt) duplicates `## RESULT` header reset and blank/telemetry-comment skipping across its two branches.
   - Cross-caller duplication: `transcript.py` (`_TurnBuffer.finish`) and `turn_telemetry.py` (`resolve_node_handle`) both resolve `"id"` across `(stamp/marker, telemetry_comment)`, `graph.py` (`_lineage`) inspects `meta["marker"]` without checking `telemetry_comment`, and `step_generation_runtime.py` duplicates `step_telemetry.py`'s `known_ids` / `parent_id` / `node_hint` / node-decoration logic for assistant turns.

## In Scope

- [x] Trace and preserve how turn stamps (`marker`, `telemetry_comment`, `turn_id`) and token totals flow through `transcript.py`, `graph.py`, `lsp/inspection.py`, `step_telemetry.py`, and `step_generation_runtime.py` without breaking existing transcripts.
- [x] Extract cohesive token calibration, estimation, and cumulative counting (`calibrate_token_estimator_ratio`, `estimate_tokens`, `compute_cumulative_tokens`) into `src/toas/runtime/token_estimation.py` (`<= 500` lines), collapsing duplicate `_llm_call`/`payload` usage extraction and anchored/unanchored accumulation loops, and update callers/tests directly without pass-through shims.
- [x] Simplify `parse_turn_stamp`, `format_turn_telemetry`, `extract_human_user_content`, `compute_human_dwell_ms`, and `decorate_user_turn_node`/`decorate_result_node` in `src/toas/runtime/turn_telemetry.py` (`<= 500` lines), sharing common stamp-ID resolution (`transcript.py` / `graph.py` / `turn_telemetry.py`) and assistant/user/result telemetry decoration (`step_telemetry.py` / `step_generation_runtime.py`) where appropriate.
- [x] Keep `src/toas/runtime/turn_telemetry.py` and `src/toas/runtime/token_estimation.py` free of new Pylint design-metric violations (or preserve only justified public kwargs if signature compatibility requires), run `uv run python scripts/check_metrics.py --update-ratchet`, and pass `uv run python scripts/check_metrics.py --release-gate` (`debt <= 250.93`).
- [x] Verify end-to-end with live CLI `toas step` / `toas history` (and/or LSP inspection) using `telemetry_decorations = "compact"` and `"comment"`, plus full `./scripts/check.sh`.

## Out of Scope

- Changing transcript heading/stamp syntax, durable `events.jsonl` schemas, or `apply_patch_ops.py` / `config_overrides.py`.

## Acceptance Criteria

1. `src/toas/runtime/turn_telemetry.py` and `src/toas/runtime/token_estimation.py` are each `<= 500` lines and introduce zero new Pylint design-metric violations.
2. `uv run python scripts/check_metrics.py --release-gate` exits 0 (`debt <= 250.93` after `--update-ratchet`).
3. Turn stamps and cumulative token totals round-trip through transcript edits, `toas history` / `toas transcript <handle>`, and LSP turn inspection (`src/toas/lsp/inspection.py`) with existing transcript compatibility preserved.
4. `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` passes completely (100.00% coverage, acceptance tests, Ruff, mypy, workboard invariants, and metrics ratchet).

## Completion Notes

- Extracted token calibration, estimation, and cumulative counting (`calibrate_token_estimator_ratio`, `estimate_tokens`, `compute_cumulative_tokens`) into `src/toas/runtime/token_estimation.py` (224 lines, 0 Pylint design-metric violations), sharing `_item_usage_source` extraction and unifying the trailing accumulation loop across anchored and unanchored histories.
- Simplified `src/toas/runtime/turn_telemetry.py` to 491 lines with table-driven `parse_turn_stamp`, unified `format_turn_telemetry` field assembly, single-pass `extract_human_user_content`, shared `_parse_epoch_seconds` in `compute_human_dwell_ms`, `extract_turn_id`, and `apply_turn_stamp`.
- Updated `src/toas/transcript.py` (`_TurnBuffer.finish`) and `src/toas/graph.py` (`_lineage`) to share `extract_turn_id` so comment-only `telemetry_comment` turn handles also resolve in lineage lookups; moved assistant turn telemetry decoration into `src/toas/runtime/step_telemetry.py` (`decorate_assistant_telemetry`) called by `GenerationRunner.build_artifacts` in `src/toas/runtime/step_generation_runtime.py`.
- Ratcheted `scripts/metrics_baseline.json` down to `243.26` normalized debt (from `259.76` at tag `0.0.14.0` / `257.48` at baseline, 6.35% reduction vs 3.4% gate `<= 250.93`), moved token-estimation tests into `tests/test_runtime_token_estimation.py`, added `telemetry_comment` lineage test in `tests/test_graph.py`, and verified live CLI + LSP inspection across `compact` and `comment` styles.

## Release Note

Decomposed turn telemetry and token estimation into focused runtime modules and unified turn-handle resolution so `telemetry_comment` turn handles resolve across history lineage lookups alongside inline markers.
