Filed as: 261221-tool-plan-normalization-and-graph-debt
FKA:
AKA: graph tool-plan normalization; summarize_event table; io channel alias lift
Legacy index:

keywords: runtime, decomp, active, correctness, maintainability, boundaries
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
