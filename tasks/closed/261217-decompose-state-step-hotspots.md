# Decompose `src/toas/runtime/state_step.py` design-metric hotspots

- Filed as: `tasks/open/261217-decompose-state-step-hotspots.md`
- Status: done (ready for ratchet update at integration)
- Goal: Burn down normalized excess design-metric debt on `src/toas/runtime/state_step.py` to clear the `0.0.9.0` release gate (`<= 437.97`, shedding `>= 15.42` debt points vs `0.0.8.0`'s `453.39`) with strictly behavior-preserving extractions and 100.00% statement coverage.

## Baseline (`0.0.8.0` / `scripts/metrics_baseline.json`)

`src/toas/runtime/state_step.py` is the #1 design-metric debt file in the repository at `68.73` normalized excess debt across 64 violations (4,072 lines):

- `_step_state_impl`: `25.41` (`R0912=78/12`, `R0913=22/6`, `R0914=102/15`, `R0915=313/50`, `R0916=7/5`, `R1260=79/12`, `R1702=6/5`)
- `<module>`: `7.14` (`C0302=4072/500`)
- `resolve_state_turn_protocol`: `4.83` (`R0911=9/6`, `R0912=35/12`, `R0914=18/15`, `R0915=73/50`, `R1260=33/12`)
- `_parse_state_response_details`: `3.73` (`R0912=18/12`, `R0914=40/15`, `R0915=70/50`, `R1260=26/12`)
- `parse_state_turn`: `3.56` (`R0912=27/12`, `R0914=21/15`, `R0915=83/50`, `R1260=27/12`)
- `step_state`: `3.20` (`R0913=22/6`, `R0914=23/15`)
- `render_state_turn`: `3.08` (`R0912=17/12`, `R0913=16/6`, `R0914=25/15`, `R1260=16/12`)
- `_resolve_reference_target`: `2.70`
- `_compound_observation`: `2.54`
- `extract_state_history_points`: `2.05`
- `project_state_history_points`: `1.63`
- `_build_multi_state_sequence_packet_impl`: `1.30`
- `_record_invalid_response`: `1.08` (`R0913=8/6`, `R0917=7/4`)
- `_build_state_step_packet_impl`: `0.83`
- `_identified_batch_observation`: `0.80`
- `_preview_state_request_impl`: `0.80`
- `_capture_fence_io_artifacts`: `0.73` (`R0914=26/15`)
- `preview_state_request`: `0.67`
- `reconcile_state_lineage`: `0.53`
- `_extract_tool_result_content`: `0.50` (`R0911=9/6`)
- `_log_tool_failure`: `0.33`
- `close_state_episode`: `0.33`
- `_apply_captured_artifacts_from_records`: `0.20` (`R1702=6/5`)
- Remaining smaller violations: `0.57`

## Decomposition Plan

Extract cohesive, acyclic leaf/engine modules with zero Pylint design-metric violations (every module `<= 500` lines, every function within ideal limits) and 100.00% statement coverage, while preserving all public and test-imported symbols on `toas.runtime.state_step`:

1. `src/toas/runtime/state_step_response.py`: Model response JSON/fence/native-tool-call parsing (`StateProposalDecodeError`, `StateResponseError`, `_parse_state_response_details`, `_parse_state_response`, `_format_response_preview`, `_decode_error_snippet`, `_parse_native_tool_calls`, `_coerce_tool_param`).
2. `src/toas/runtime/state_step_artifacts.py`: Tool outcome error, artifact content/stderr extraction, scratch artifact persistence, state artifact injection/replay, and fence I/O redirection capture.
3. `src/toas/runtime/state_step_execution.py`: Explicit step-execution phases (user-origin recovery, terminal check, pending batch execution, user-turn consolidation & tool batch execution, model inference & validation) using typed context dataclasses and shared batch-execution helpers to eliminate duplication between pending and user tool loops.

## Acceptance Criteria

- Zero new violations or regressions in `uv run python scripts/check_metrics.py`.
- Total normalized excess debt shed `>= 15.42` (target `>= 30` points).
- 100.00% statement coverage across `state_step.py` and all new `state_step_*.py` modules.
- `uv run ruff check src tests` and `uv run mypy` pass cleanly.

## Completed Slice (`0.0.9.0` burn-down)

- Extracted four strictly acyclic, zero-violation modules (all `<= 500` lines, all functions within ideal Pylint/McCabe limits, 100.00% statement coverage):
  - `src/toas/runtime/state_step_response.py`
  - `src/toas/runtime/state_step_artifacts.py`
  - `src/toas/runtime/state_step_inference.py`
  - `src/toas/runtime/state_step_execution.py`
- Reduced `src/toas/runtime/state_step.py` from 4,072 lines to 2,868 lines and shed **34.07** normalized excess debt points (`68.73` -> `34.66`; 16 violations resolved, 1 lowered, 0 new violations, 0 regressions).
- Repo debt drops from `453.39` (`0.0.8.0`) to `419.32` (**7.51%** reduction vs `3.4%` release gate target `<= 437.97`).
- `scripts/metrics_baseline.json` left untouched for coordinator `--update-ratchet` at integration.
