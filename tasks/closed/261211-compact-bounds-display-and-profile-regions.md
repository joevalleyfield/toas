Filed as: 261211-compact-bounds-display-and-profile-regions
FKA:
AKA: compact bounds display; quiet inline limits; fixed vs expanding spill regions
Legacy index:

keywords: projection, usability, historical, defaults, policy
Related: `261210-declared-output-bounds-parent`; `261111-spill-threshold-tuning`

# Compact bounds presentation and fixed-vs-expanding profile regions

Status: CLOSED; Slices 1-3 landed (`8647bab0`, `add1838d`, `41909660`); Slice 4 (`expand_region`) dropped as unmotivated speculative generality

## Pressure

Two presentation and profile-shaping observations surfaced while landing
`261210-declared-output-bounds-parent`:

1. **Do not proactively restate bounds.** Unspilled bounded calls (for example
   ranged `read_file` or `search`/`find` with `limit`) currently emit an inline
   `Limits: ...` line, and tool definitions list `max_lines, max_bytes,
   max_line_length` across every spill-enabled tool. Bounds should not be
   proactively restated, especially not as added attributes; retain compact
   range forms like `:100-120,130-140` so routine output stays quiet and
   low-noise.
2. **Non-proportional profile regions.** Currently, a declared `max_lines` scales
   `head_lines` and `tail_lines` proportionally to fill the preview budget.
   Profiles exist so the runtime can shoulder presentation choices rather than
   making the model specify everything: future profiles may want one region
   that stays fixed-size while another expands to absorb extra budget.

3. **Spill postfix path on its own line.** In the spill trailer/postfix,
   putting the scratch path on its own line makes user-staging of spill
   expansion much easier because cut/paste works at line boundaries.

## Planned slices

1. **Quiet inline limits (Option A).** Show `Limits:` inside spill banners,
   and inline on unspilled results *only* when the safety brake actually
   clamped a declaration. Normal unspilled calls stay quiet.
2. **Spill postfix path on its own line.** Put the scratch path on a
   standalone line in the spill trailer so cut/paste is line-boundary clean.
3. **Tool-definition prompt cleanliness and compact range forms.** Stop
   repeating `max_lines, max_bytes, max_line_length` across every tool line
   in `### TOAS TOOL DEFINITIONS` (relying on the shared spill-contract
   sentence) and keep compact range display like `:100-120,130-140`.
4. **Fixed-vs-expanding profile regions.** Add an optional `expand_region`
   policy (`proportional` / `tail` / `head`) on `SpillProfile`/`SpillPolicy`
   so profiles can hold one region fixed while expanding the other.

## Progress and Evidence

### Slice 1: Quiet inline limits (Option A)

- `src/toas/tools_cluster/rendering.py`: `_limits_line` now emits an inline
  `Limits:` note on unspilled results only when `settings.clamped_from` is
  non-empty; deleted unused `ResolvedSpill.non_default`. Spill banners keep
  reporting `{settings.describe()}.`.
- Updated `tests/test_spill_controls.py`, `tests/test_tools_rendering.py`,
  and `tests/test_step.py` to verify normal unspilled calls emit no `Limits:`
  line while brake-clamped unspilled calls and spill banners still report it.

### Slice 2: Spill postfix path on its own line

- `src/toas/tools_cluster/rendering.py`: reshaped `spill_inert_block` banner
  (`Output exceeded threshold ({size_str}, {total_lines} lines). {settings.describe()}.`)
  and trailer (`{remaining_lines} lines remaining in:\n{scratch_rel_path}`,
  ephemeral variant, and `Truncated by byte size ({size_str}); full output in:\n{scratch_rel_path}`)
  so the bare scratch path sits alone on the final line without repeating the
  path or per-spill tool tutorial boilerplate.
- `src/toas/tools_cluster/spill_ops.py`: shortened omission dividers to
  `--- [{count} lines omitted] ---` and preview-cap divider to
  `--- [preview capped at {max_preview_bytes} bytes] ---`, removing now-unused
  `scratch_path` / `scratch_rel_path` parameters across preview helpers and
  `extract_spill_preview`.
- Updated spill assertions across `tests/test_tools_rendering.py`,
  `tests/test_tools_spill_ops.py`, `tests/test_spill_controls.py`,
  `tests/test_tools_shell_ops.py`, `tests/test_cli.py`,
  `tests/test_cli_session_commands_state_step.py`, `tests/test_step.py`,
  `tests/test_skills_tools.py`, and `tests/test_tools_file_match_ops.py`,
  explicitly verifying `out.splitlines()[-1] == scratch_rel_path`.

### Slice 3: Lift spill controls onto the call envelope

- `src/toas/tools.py`, `src/toas/tools_cluster/registry.py`: removed
  `Tool.__post_init__` (and unused `spill_control_args`) so `Tool.optional_args`
  and `Tool.arg_types` stay pure tool arguments while `Tool.spill_controls`
  remains the single capability flag; `execute_call` reads spill controls from
  the call envelope (also tolerating nested `args` for legacy/direct callers,
  rejecting conflicts, and rejecting spill controls on non-spill tools).
- `src/toas/runtime/model_invocation_contracts.py`: `_native_tool_schema` adds
  `max_lines`, `max_bytes`, `max_line_length` to `parameters.properties` only
  for `spill_controls=True` tools so strict native schemas (`additionalProperties: False`)
  continue to accept them.
- `src/toas/graph.py`, `src/toas/runtime/action_plan.py`: `normalize_tool_plan`
  accepts spill controls at top level or in `arguments`, rejects conflicting
  values, strips them from `args`, and places them on the call envelope;
  `ToolRequest` / `ActionPlan` preserves them across round-trips.
- `src/toas/runtime/executable_fence_lanes.py`: executable fences attach
  `max_lines`, `max_bytes`, `max_line_length` to the call envelope while
  keeping `timeout_s` in `args`.
- `src/toas/step.py`, `src/toas/tools_cluster/shell_ops.py`: forwarded
  call-envelope spill controls through user-context shell execution.
- Updated `src/toas/prompts/session-start/templates/pragmatic-default_v2.golden.md`,
  `src/toas/capability_prompts.py`, and `src/toas/tools_cluster/capability_help_ops.py`
  so tool definitions no longer repeat `max_lines, max_bytes, max_line_length`
  on every tool line and prose describes call-envelope bounds.
- Updated `tests/test_spill_controls.py` and
  `tests/test_runtime_executable_fence_lanes.py` with public-seam tests for
  pure tool args, YAML/JSON envelope normalization, native tool schema/ingress,
  clean tool definitions, and user/assistant `bash exec` fence bounds.

### Closure (2026-12-11)

- Landed Slices 1-3 as `8647bab0`, `add1838d`, and `41909660` (each verified
  with `./scripts/check.sh`, 100.00% coverage, `ruff`, `mypy`, acceptance
  tests, and end-to-end rendered output inspection).
- Dropped Slice 4 (`expand_region` fixed-vs-expanding profile regions) rather
  than building unmotivated speculative generality or holding the task open;
  revisit in a fresh task if real session usage shows proportional `head_tail`
  scaling falling short.
