Filed as: 261210-spill-control-args-on-tools
FKA:
AKA: max_lines max_bytes tool args; retire read_file max_lines window
Legacy index:

keywords: tooling, implementation, contract, usability, follow-on, defaults
Parent: `261210-declared-output-bounds-parent`

# `max_lines` / `max_bytes` / `max_line_length` spill-control args on tools

Status: CLOSED; completed across commits 5, 6, 6b, 7, and 8

Give the shell family, `read_file`, `search`, `find` and other rendered tools
the shared spill-control args defined in the parent.

- Add `max_bytes` (maps to existing `threshold_bytes`) and `max_line_length`
  (maps to `max_line_width`); `max_lines` becomes the inline line limit.
- Retire `read_file`'s window-length `max_lines`; windowing stays
  `start_line` / `end_line`. Update its tests and prompt text.
- Declaring one dimension takes the other from the bounded profile.
- `max_lines` also sets the preview size, so an overflow never previews
  fewer lines than declared.
- `limit` on `search` / `find` selects the bounded profile.
- Spill banner reports effective limits with their source and any brake
  clamp.

## Acceptance

- A shell call with `max_lines=200` and 8 KB of output stays inline.
- The result states the effective limits and where each came from.
- Existing `read_file` range reads still count as bounded.

## Progress

- Effective-limits reporting is done (commit 5): the banner and an inline
  `Limits:` line state each limit's source and any brake clamp. The new
  `max_*` args still need adding and wiring to the existing `declared` source.
- `max_lines`, `max_bytes`, `max_line_length` landed on the rendered tools
  (commit 6): a `spill_controls` flag on `Tool` registers them once, and the
  registry dispatcher (`tools_cluster/registry.execute_call`) validates them
  before the run and attaches `threshold_lines`/`preview_lines`,
  `threshold_bytes`, `max_line_width` and `bounded` to the result after it.
  Runners never see them. Declaring `max_lines` or `max_bytes` marks the call
  bounded, so the other dimension comes from the bounded profile; the shell
  `threshold_lines` / `spill` declaration now does the same instead of
  leaving bytes at the default.
- Staging: `read_file` keeps its window-length `max_lines` untouched and only
  gains `max_bytes` / `max_line_length`; the dispatcher skips its `max_lines`
  until the retirement commit. `search` / `find` `limit` is unchanged.
- Meets so far: a shell `max_lines=200` call with 8 KB stays inline and states
  `Limits: 200 lines (declared), 50000 bytes (bounded profile), preview 200
  lines (declared)`. Open: `read_file` `max_lines` retirement, `limit`
  selecting the bounded profile.
- `head_tail` preview scaling and byte-cap lift landed (commit 6b): when
  `preview_lines` is explicitly declared (e.g. via `max_lines=N`) and
  `head_lines`/`tail_lines` are undeclared, `resolve_spill_settings` clamps
  `preview_lines` to `safety_brake_lines` and scales `head_lines`/`tail_lines`
  proportionally to fill `preview_lines` while preserving the active ratio
  (e.g. default 10:30 with `max_lines=100` -> 25 head + 75 tail); tail-only
  ratios delegate cleanly to `_extract_tail`. When `preview_lines` or
  `threshold_bytes` is declared without an explicit `max_preview_bytes`,
  `max_preview_bytes` lifts up to `threshold_bytes` so larger previews are not silently chopped at the default
  4000-byte cap.
- `read_file` window-length `max_lines` retired (commit 7, breaking): removed
  `_OWN_MEANING` in `tools_cluster/registry.py`, removed `max_lines` slicing
  from `run_read_file` and its hand-listed registration in `tools.py`, removed
  the dead `result.get("max_lines")` guard in `rendering.py`, and updated
  `capability_prompts.py`, `capability_help_ops.py`, and
  `pragmatic-default_v2.golden.md`. `read_file(path, max_lines=N)` now uses the
  uniform dispatcher spill-control path (spilling full file to scratch and
  previewing `N` lines without dropping data); windowing stays
  `start_line`/`end_line` (and `line_start`/`line_end` aliases).
- Unified boundedness signaling around `result["bounded"]` and completed
  `search`/`find` `limit` support (commit 8): `run_read_file` sets
  `result["bounded"] = True` on ranged reads (`start_line`/`end_line`), and
  `run_search`/`run_find` set `result["bounded"] = True` across all return
  paths (normal, fallback, timeout-partial) when `limit` is explicitly passed
  (`args.get("limit") is not None`). `render_read_file_success` drops its
  redundant `start_line`/`end_line`/`line_start`/`line_end`/summary checks in
  favor of `result["bounded"]` (plus `is_scratch`, with legacy ranged summaries
  still handled by `render_import_block`). `_shape_result_content_body` now
  runs `_limits_report()` uniformly so inline non-default `search`/`find`
  results also emit the `Limits:` line outside the fence without duplicating
  renderer logic.

## Evidence

- `tests/test_spill_controls.py`: one registry-wide parametrization for
  accepted/forwarded/rejected values, plus shell render cases for
  `max_lines=200`, a lower `max_lines`, `max_bytes` alone, `max_line_length`,
  the safety brake, and parametrized `head_tail` scaling (10:30 default, 1:1
  `wide`, head-only, tail-only, 0:0, below-default `max_lines`, above-brake
  clamping, explicit `head_lines` preservation, and `max_preview_bytes` lift vs
  default cap), end-to-end `read_file` spill-control cases (`max_lines=10`
  spilling all 50 lines to scratch with a 10-line preview, ranged
  `start_line`/`end_line` bounded reads setting `bounded=True`, and unbounded
  default reads), and parametrized `search`/`find` explicit-`limit` vs
  omitted/`None` tests across normal, fallback, `dir` kind, and timeout-partial
  paths.
- Rendered artifact inspection verified `search(limit=120)` and
  `find(limit=120)` stay inline past 80 lines / 4 KB with
  `Limits: 500 lines (bounded profile), 50000 bytes (bounded profile)`, while
  unbounded `search`/`find` spill at 80 lines / 4 KB with
  `Limits: 80 lines (default), 4000 bytes (default)`.
