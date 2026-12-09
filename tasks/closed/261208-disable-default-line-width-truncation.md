Filed as: 261208-disable-default-line-width-truncation
FKA:
AKA: default spill.max_line_width 0; byte-budgeted preview without per-line truncation
Legacy index:

keywords: active, ux, spill, rendering, tools

# Let byte limits enforce output previews instead of truncating lines by default

Set `spill.max_line_width` default to `0` (disabled) across `SpillPolicy`, `SpillProfile`, `DEFAULT_SPILL_PROFILES`, and `extract_spill_preview` so single long lines are preserved intact and `threshold_bytes` / `max_preview_bytes` enforce size bounds.

## Motivation

`read_file` and spill previews have no column-offset affordance to re-inspect the tail of a line truncated by `max_line_width` (e.g. 400 chars). Letting byte limits (`threshold_bytes` and `max_preview_bytes`) enforce size bounds preserves full lines when output fits within budget, while still spilling/capping when many long lines exceed the byte budget (so the model or operator can inspect or `cut` the spilled file). Explicit `spill.max_line_width > 0` remains supported.

## Acceptance

- Default `SpillPolicy.max_line_width`, `SpillProfile.max_line_width`, and `extract_spill_preview(..., max_line_width=0)` are `0` (named profiles in `DEFAULT_SPILL_PROFILES` keep their explicit widths).
- Non-spilled and within-budget spilled outputs preserve >400-char lines without `... [N chars truncated]`.
- `max_preview_bytes` still bounds oversized previews, and explicit `max_line_width > 0` still truncates.
- `./scripts/check.sh` (or targeted coverage + ruff + mypy) passes cleanly.

## Progress

- **2026-12-08:** Set default `max_line_width` to `0` in `SpillPolicy`, `SpillProfile` (`src/toas/config.py`), and `extract_spill_preview` (`src/toas/tools_cluster/spill_ops.py`). Added `test_default_spill_preserves_long_lines_within_byte_budget` in `tests/test_tools_rendering.py`. Verified `204 passed` across `test_config.py`, `test_tools_spill_ops.py`, `test_tools_rendering.py`, `test_cli_spill.py`, plus `ruff` and `mypy` clean.
