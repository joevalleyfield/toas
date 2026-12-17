Filed as: 261213-fence-shaped-tool-calls
FKA:
AKA: fence-shaped tool calls
Legacy index:

keywords: surface, explore, inception, usability, markdown, transcript

Related: `260803-language-exec-fenced-block-lane`; `261213-unify-fence-verbs-and-prompt`; `261213-code-fence-native-replace-block-lane`

# Fence-shaped tool calls

## Intent

Generalize active Markdown fences so header attributes carry the small arguments and the fenced body carries the "big arg" (the payload where indentation and escaping are fiddly in JSON/YAML), letting the fence-lane prompt stop advertising the YAML fallback.

## Why This Exists (North Star)

`write`, `exec`, and the proposed `replace` lane are specific instances of one pattern: structured small args in the fence info string, raw unescaped content in the body. Keeping this inception note marks the destination without expanding the scope of `261213-unify-fence-verbs-and-prompt` or `261213-code-fence-native-replace-block-lane`.

## Exit From Inception

Revisit once `261213-unify-fence-verbs-and-prompt` and `261213-code-fence-native-replace-block-lane` settle the concrete verb/staging/prompt model, then define the general tool-to-fence mapping and which YAML fallbacks remain (if any).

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
