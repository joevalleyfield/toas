Filed as: 261220-restore-spill-gating-on-shell-stdout-kind-file-import-blocks
FKA:
AKA: restore spill gating on shell stdout kind=file import blocks
Legacy index:

keywords: active, bugfix, spill rendering shell kind-file regression

# Restore spill gating on shell stdout kind=file import blocks

## Intent

Pass allow_spill=True when rendering shell reader stdout and xtrace/section reader blocks as kind=file so max_lines and other spill controls are honored instead of silently dropped.

## Context & Motivation

Observed in `../transcript-tree/.toas/session-261220-1746-fix-fts5-search-query-sanitization.md` (tail 40 lines inspected only): staged `exec` calls running `cat` with `"max_lines": 120` on the call envelope appeared as if `max_lines` had not mapped to the right spot.

**Verified root cause:** Envelope placement *is* the intended TOAS contract:
- `normalize_native_tool_calls` (`src/toas/runtime/native_tool_ingress.py:10-23`) -> `normalize_tool_plan` (`src/toas/graph.py:1505-1512`) intentionally lifts `SPILL_CONTROLS` onto the call envelope.
- `execute_call` (`src/toas/tools_cluster/registry.py:256-289`) extracts `max_lines`, strips it from `runner_args`, and calls `apply_spill_controls(result, declared)` — setting `threshold_lines=120`, `preview_lines=120`, `bounded=True`.
- The drop happens during rendering: `_render_shell_stream` (`src/toas/tools_cluster/rendering.py:162-174`) promotes recognized reader commands (`cat`, `head`, etc.) through `render_shell_stdout_import_block(result, spill=spill)` (`src/toas/tools_cluster/rendering.py:613-636`), which calls `render_import_block(...)` without `allow_spill=True`.
- `render_import_block` (`src/toas/tools_cluster/rendering.py:568-610`) defaults `kind="file"` and forwards `allow_spill=None`.
- `render_fenced_output` (`src/toas/tools_cluster/rendering.py:505`) computes:
  ```python
  should_allow_spill = (kind in {"result", "stdout", "stderr"} and not source.startswith("command.")) if allow_spill is None else allow_spill
  ```
  So `kind="file"` with `allow_spill=None` evaluates to `should_allow_spill = False`, silently bypassing spilling and the `Limits:` report line.
- Same omission exists in `_render_shell_stream`'s `render_reader` lambda (`src/toas/tools_cluster/rendering.py:168`) for sectioned/xtrace reader blocks.
- By contrast, `render_read_file_success` (`src/toas/tools_cluster/rendering.py:216-230`) explicitly passes `allow_spill: bool = True`.
- Likely introduced/exposed during commit `uyrklwzvqzsp` (`fix(projection): unify kind=file fence headers across read_file, shell, xtrace, and state_step`).

**Verified reproduction:** Running `execute_call({"tool_name": "exec", "args": {"argv": ["cat", p]}, "max_lines": 120})` on a 200-line temp file yields `result` with `threshold_lines=120`, `preview_lines=120`, `bounded=True` and `resolve_spill_settings` returns `threshold_lines=120, preview_lines=120`, yet `shape_result_content(result)` emits all 204 lines inline as `kind=file` with no `Limits:` line.

## In Scope

- [x] Pass `allow_spill=True` in `render_shell_stdout_import_block` (`src/toas/tools_cluster/rendering.py:629`).
- [x] Pass `allow_spill=True` in `_render_shell_stream`'s `render_reader` lambda (`src/toas/tools_cluster/rendering.py:168`).
- [x] Add regression tests covering `exec cat` (and sectioned/xtrace reader output) with `max_lines` so spilling and the `Limits:` line are enforced on `kind=file` blocks.
- [x] Keep `render_fenced_output`'s default `allow_spill=None` behavior unchanged unless a narrower invariant warrants changing it.

## Out of Scope

- Changing `normalize_tool_plan` or `normalize_native_tool_calls` envelope placement of `SPILL_CONTROLS`.
- The native-to-transcript staged count mismatch (`[READY] native tool calls: 2 request(s) staged` above 3 YAML entries observed in the same session tail), which is tracked under the existing native/transcript view work (e.g. `261220-separate-operator-llm-and-comms-views-for-staged-tool-calls`).

## Acceptance Criteria

1. `execute_call({"tool_name": "exec", "args": {"argv": ["cat", p]}, "max_lines": 120})` on a >120-line file spills according to `max_lines=120` and includes the `Limits:` line when rendered via `shape_result_content`.
2. Sectioned/xtrace reader blocks rendered via `_render_shell_stream`'s `render_reader` lambda honor declared spill controls and spill when thresholds are exceeded.
3. Existing `render_import_block` callers that rely on `allow_spill=None` remain unaffected.
4. `./scripts/check.sh` passes with 100% coverage.

## Completion Evidence

- `src/toas/tools_cluster/rendering.py`: passed `allow_spill=True` in `render_shell_stdout_import_block` and in `_render_shell_stream`'s `render_reader` lambda (`render_import_block(...)`), keeping `render_fenced_output`'s `allow_spill=None` default and `normalize_tool_plan` / `normalize_native_tool_calls` envelope placement untouched.
- `tests/test_spill_controls.py`: added `test_exec_reader_kind_file_honors_max_lines_and_bounded_defaults` and `test_xtrace_reader_sections_honor_max_lines_and_bounded_defaults` covering `exec cat`, `exec head`, and `shell_script` `sections="xtrace"` with and without `max_lines`, bounded defaults, and clamped `Limits:` output.
- `tests/test_tools_rendering.py`: extended `test_render_fenced_output_spillover_and_opt_out` to assert `render_import_block(..., kind="file")` with default `allow_spill=None` remains unspilled.
- End-to-end inspection: verified `execute_call` + `shape_result_content` for `exec cat` (`max_lines=120` and omitted), `exec head -n 120`, `shell_script` (`sections="xtrace"`, `max_lines=120`), and `step()` on `bash exec max_lines=5` and `$ cat`.
- Verified: `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` passed (`5509 passed, 9 skipped`, 100.00% coverage across `36047` statements, `17` acceptance tests, `ruff`, `mypy` across `227` source files, workboard invariants, and `scripts/check_metrics.py` with `src/toas/tools_cluster/rendering.py:C0302` lowered in `scripts/metrics_baseline.json`).

## Release Note

Shell reader outputs (`cat`, `head`, `tail`, `sed -n`) and `sections=xtrace` reader blocks rendered as `kind=file` now pass `allow_spill=True`, restoring `max_lines` and default/bounded spill gating along with `Limits:` reporting and scratch spill pointers.
