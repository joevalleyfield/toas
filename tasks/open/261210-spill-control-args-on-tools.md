Filed as: 261210-spill-control-args-on-tools
FKA:
AKA: max_lines max_bytes tool args; retire read_file max_lines window
Legacy index:

keywords: tooling, implementation, contract, usability, follow-on, defaults
Parent: `261210-declared-output-bounds-parent`

# `max_lines` / `max_bytes` / `max_line_length` spill-control args on tools

Status: OPEN; follow-on, not started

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

## Evidence

- `tests/test_spill_controls.py`: one registry-wide parametrization for
  accepted/forwarded/rejected values, plus shell render cases for
  `max_lines=200`, a lower `max_lines`, `max_bytes` alone, `max_line_length`
  and the safety brake.
