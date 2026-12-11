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
