Filed as: 261208-fence-state-yaml-and-block-scalars
FKA:
AKA: fence TOAS:STATE yaml; YAML literal block scalars in state turns
Legacy index:

keywords: active, ux, state-step, rendering, yaml

# Fence TOAS:STATE YAML by default and render multiline strings as block scalars

Default `TOAS:STATE` / `TOAS:STATE-DIFF` rendering to fenced ```` ```yaml ... ``` ```` (`format="markdown"`) and render multiline strings across `state`, `pending_tools`, and `observation` as YAML literal block scalars (`|` / `|-`) without 80-column line wrapping.

## Motivation

Unfenced YAML under `## TOAS:STATE` lacks syntax highlighting/folding in Vim and wraps prose at 80 columns, while multiline strings in `state` and `pending_tools` (`script:`) were emitted as escaped single/double-quoted strings instead of readable `|` YAML blocks.

## Acceptance

- `render_state_turn`, `render_state_template`, `render_state_seed`, and `/state` default to fenced ```` ```yaml ... ``` ```` (`format="markdown"`), while explicit `format="yaml"` remains supported.
- Multiline strings (without trailing whitespace/`\r`) inside `payload` render as `|` / `|-` literal block scalars and round-trip identically through `parse_state_turn`.
- `./scripts/check.sh` (or targeted coverage + ruff + mypy) passes cleanly.

## Progress

- **2026-12-08:** Defaulted `render_state_turn`, `render_state_template`, `seed_state_turn` (`src/toas/runtime/state_step.py`), and `cli_session_commands.py` to `format="markdown"` (```` ```yaml ... ``` ```` with sized backtick fences when ` ``` ` appears in the body, and `parse_state_turn` updated to match). Added `_literalize_multiline_strings` and `width=4096` so multiline strings without trailing whitespace/`\r` render as `|` / `|-` YAML block scalars.
- Verified: `267 passed` with `100.00%` statement coverage on `toas.runtime.state_step` (`2102` stmts, `0` missed), `96 passed` on `test_prompts.py` + `test_acceptance_harness.py`, `ruff` and `mypy` clean.

The full gate exposed two stale expectations on transcript `/prompt`. Both
the canonical state prompt and `state-swe` shortcut now assert the fenced raw
turn. An actual `toas step` with `/prompt state-swe` emitted a complete YAML
fence below the STATE/1 marker.
