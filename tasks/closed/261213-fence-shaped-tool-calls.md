Filed as: 261213-fence-shaped-tool-calls
FKA:
AKA: fence-shaped tool calls
Legacy index:

keywords: surface, historical, usability, markdown, transcript

Related: `260803-language-exec-fenced-block-lane`; `261213-unify-fence-verbs-and-prompt`; `261213-code-fence-native-replace-block-lane`

# Fence-shaped tool calls

## Intent

Generalize active Markdown fences so header attributes carry small arguments and the raw body carries the payload. Prefer these fences for routine writes, edits, and script execution.

## Implementation Progress (2026-12-17)

Unified active Markdown fence activation and compilation behind a single declarative fence-to-tool mapping table (`FENCE_TOOL_SPECS` / `FenceToolSpec` in `src/toas/runtime/fence_activation.py`):

- **Single source of truth**: `FENCE_TOOL_SPECS` declaratively maps each active fence lane/verb (`bash`, `python`, `powershell`, `interpreter`, `write`, `replace`, and any future 1-row big-arg verb) to its `tool_name`, `body_arg`, info-string `arg_map`, `required_attrs`, composability, bounds support, and body handling mode (`raw` / `script` / `bash_script`).
- **Data-driven activation**: `classify_fence_activation` derives known verbs, verb combination checks, required attributes, and allowed attributes directly from `FENCE_TOOL_SPECS`, replacing hardcoded `has_write`/`has_exec`/`has_replace` branches with a general `verbs: frozenset[str]` set (preserving `.has_write`, `.has_exec`, `.has_replace` properties for backward compatibility).
- **Converged compilation & single-pass extraction**: `parse_fence_plan` and `extract_all_fence_plans` in `src/toas/runtime/executable_fence_lanes.py` compile all active fences through one shared path (`_compile_single_spec_plan` / `_compile_write_plan`), while preserving 100% backward compatibility with `parse_script_exec_fence`, `parse_write_fence`, `parse_replace_fence`, `parse_json_exec_fence`, and `extract_fence_plans`.
- **Arbitration integration**: `src/toas/runtime/intent_arbitration_edges.py` now extracts all active fence candidates in a single scan via `extract_all_fence_plans`, so adding a new 1-row big-arg verb to `FENCE_TOOL_SPECS` works end-to-end without touching arbitration or adding a new parser function.

### Verification

- Added public-seam tests in `tests/test_runtime_fence_tool_calls.py` covering 1-row declarative big-arg verb registration, quoted small-args with spaces/escapes, raw multiline/indented/nested-backtick body preservation, `inert` override safety across all active verbs, and parity with existing `write`/`exec`/`replace`/`json` lanes.
- Targeted 100% statement coverage via `scripts/targeted_coverage.py` on `toas.runtime.fence_activation`, `toas.runtime.executable_fence_lanes`, and `toas.runtime.intent_arbitration_edges`: 278 passed, 690/690 statements (100.00%).
- `uv run ruff check src tests` and `uv run mypy` passed with zero issues.
- `uv run python scripts/check_metrics.py`: 0 regressions; improved 14 grandfathered metrics (6 lowered, 8 resolved).
- End-to-end `TOAS_RPC_MODE=off toas step` artifact inspection verified quoted-path `write exec`, adjacent `search`+`replace`, scratch `python exec`, and `inert` override safety in one transcript.

## Closure

Verified on `08daf260` (mapping landed in `f5670ed8`). In a fresh workspace,
render `toas prompt code-fences` and use it as the system turn. Step an
assistant four-backtick `text write path="notes with spaces.txt"` fence
with a nested three-backtick block and a separate outer `inert` example.
The file and journal request preserved leading spaces, tabs, literal
backslashes, the nested block, and the trailing newline. The inert example
issued no request. An adjacent `search` and `replace` pair correctly edited
the file with the same byte fidelity. Each step left the submitted
transcript unchanged and appended its outcome to the journal.

Decided (cycle): retain structured YAML for tools that the prompt advertises
without a dedicated fence form. For example, submit the rendered bounded
`read_file` YAML call with the fixture path and `end_line: 2`. Its result
includes an inert importable `block_id=ib_...` for a later `replace search=`
fence. A fresh step using that reference edited only the two read lines,
preserving the rest of the file byte for byte. This importable reference
is part of the `read_file` result contract.
The prompt now shows the structured form and tells the model to use it
when `read_file` is listed.
Revisit YAML advertisement only if the effective tool set has a documented
alternative that preserves these operator affordances.

## Release Note

Fence-based writes, edits, and scripts use a common mapping from headers
and raw bodies to tool calls. The code-fences prompt also shows how to get a
bounded, reusable file reference with a structured `read_file` call.
