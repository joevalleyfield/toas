Filed as: 261221-tool-plan-normalization-and-graph-debt
FKA:
AKA: graph tool-plan normalization; summarize_event table; io channel alias lift
Legacy index:

keywords: runtime, decomp, historical, correctness, maintainability, boundaries
Parent: `260614-architecture-follow-through-coordination`
Related: `260803-tool-intent-ingress-separation`; `260627-release-process-and-weekly-release-lane`

# Extract tool-plan normalization and reduce graph.py design debt

## Intent

Move tool-plan parsing and normalization out of Durable State (`src/toas/graph.py`,
currently the #1 design-debt file at 28.95 points) into a focused runtime owner
(`src/toas/runtime/tool_plan_normalization.py`), fix the argument-alias I/O
channel lift/validation bug in `_normalize_tool_call`, and replace the
cascading `if kind == ...:` chain in `summarize_event` with a compact
table-driven dispatcher.

## Context & Defect

1. **Ownership boundary (`docs/runtime-ownership.md`)**: `src/toas/graph.py`
   (1,859 lines) owns Durable State, yet lines 1369–1656 carry tool-plan
   normalization and YAML/shell extraction (`_normalize_tool_call`,
   `_normalize_shell_call_from_command`, `normalize_tool_plan`, `_as_tool_plan`,
   `extract_plan_with_status`, `extract_plan`, `extract_user_shell_plan` —
   12.10 debt points). `_normalize_shell_call_from_command` and
   `extract_user_shell_plan` also duplicate shell-command-to-`exec` normalization.
2. **Concrete request-normalization defect (`src/toas/graph.py:1523-1538`)**:
   `_normalize_tool_call` resolves `normalized_args` from `args`, `arguments`,
   `params`, or `parameters`, then checks `item.get("args")` instead of
   `normalized_args` when lifting and validating `out`, `err`, `stdin`,
   `append_out`, and `append_err`. Calls authored with `arguments`, `params`, or
   `parameters` silently skip both lifting onto the normalized call envelope and
   validation of empty/non-string/non-boolean channel values.
3. **Event summary cascade (`src/toas/graph.py:1188-1286`)**: `summarize_event`
   (5.24 debt points, used by `toas history` via `operator_api.history_lines`)
   uses a 14-branch `if kind == ...:` cascade.

## Acceptance

1. `src/toas/runtime/tool_plan_normalization.py` owns tool-plan normalization
   and YAML/shell plan extraction with zero metric violations (decomposed into
   small single-purpose helpers and tabular validation descriptors). Runtime
   callers import from `toas.runtime.tool_plan_normalization`; `toas.graph` keeps
   only direct re-exports if needed for existing `toas.graph` consumers without
   wrapper functions.
2. `_normalize_tool_call` lifts and validates `out`, `err`, `stdin`,
   `append_out`, and `append_err` uniformly across `args`, `arguments`,
   `params`, and `parameters` (and preserves existing conflict/type errors), and
   `extract_user_shell_plan` shares the shell-command-to-`exec` helper.
3. `summarize_event` in `src/toas/graph.py` uses a compact table-driven
   dispatcher with zero metric violations and preserves all existing output
   contracts (`toas history` verified end-to-end).
4. `uv run python scripts/check_metrics.py --update-ratchet` lowers the baseline
   (target total debt `<= 359.14` to clear the 3.4% release burn-down gate), and
   full `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`
   passes with 100.00% coverage.

## Result

- Extracted tool-plan parsing, normalization, and YAML/shell plan extraction
  (`_YAML_BLOCK_RE`, `_normalize_tool_call`, `_normalize_shell_call_from_command`,
  `normalize_tool_plan`, `_as_tool_plan`, `extract_plan_with_status`,
  `extract_plan`, `extract_user_shell_plan`) from `src/toas/graph.py` into
  `src/toas/runtime/tool_plan_normalization.py`, decomposed into single-purpose
  helpers and tabular descriptors (`_NAME_ALIASES`, `_ARG_ALIASES`,
  `_ENVELOPE_FIELD_SPECS`) with zero design-metric violations and 100.00%
  statement coverage (200/200 statements).
- Shared `_build_exec_shell_call` between `_normalize_shell_call_from_command`
  and `extract_user_shell_plan`, and updated runtime/step callers in `src/toas/`
  to import from `toas.runtime.tool_plan_normalization` while retaining direct
  module-level re-exports in `src/toas/graph.py` for existing `toas.graph`
  consumers.
- Fixed `_normalize_tool_call` (`_apply_envelope_fields`) to lift and validate
  `out`, `err`, `stdin`, `append_out`, and `append_err` from `normalized_args`
  rather than `item.get("args")`, unifying behavior across `args`,
  `arguments`, `params`, and `parameters` while preserving top-level override
  precedence and existing validation errors.
- Refactored `summarize_event` in `src/toas/graph.py` into `_EVENT_SUMMARIZERS`
  plus `_summarize_message_event` / `_summarize_llm_call` / `_optional_title_suffix`
  with zero design-metric violations.
- Added public-seam regression tests in
  `tests/test_runtime_tool_plan_normalization.py` covering I/O channel lifting,
  top-level override precedence, and validation across `args`, `arguments`,
  `params`, and `parameters`.
- Verified end-to-end in a disposable `/tmp` workspace (`TOAS_RPC_MODE=off`):
  `toas step` on `operation: shell_script` with `arguments.out: out/captured.txt`
  printed `stdout redirected to out/captured.txt`, wrote `out/captured.txt`,
  lifted `"out": "out/captured.txt"` onto `tool_request.payload[0]`, and
  recorded `out_target`/`out_redirected` in `tool_result`; `toas history`
  summarized the resulting lineage.
- Design-metric ratchet (`scripts/check_metrics.py`): 3 entries lowered, 14
  resolved (`584 -> 570` grandfathered entries); total repo debt dropped from
  `368.95` to `351.01` (clearing the `<= 359.14` release burn-down gate).

## Release Note

Tool-plan normalization now lives in a dedicated runtime module and lifts and
validates `out`, `err`, `stdin`, `append_out`, and `append_err` consistently
across `args`, `arguments`, `params`, and `parameters` rather than only `args`.
