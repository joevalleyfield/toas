Filed as: 261208-raise-default-spill-thresholds
FKA:
AKA: spill.threshold_lines default; bump default spill thresholds
Legacy index:

keywords: active, ux, spill, config, low-hanging-fruit

Related: `261208-disable-default-line-width-truncation`

# Raise default spill line and preview thresholds

Increase default `spill.threshold_lines` (and related preview defaults in `SpillPolicy`) so small 50–80 line outputs (like environment probes) are not spilled to `.toas/scratch/` just to omit ~20 lines.

## Context

Observed in `.toas/session-261208-1851-create-a-scratch-workspace.md`: a 50-line, 3 KB `python_script` probe crossed `threshold_lines = 40`, spilling 20 lines and forcing an extra `read_file` turn.

## Scope

1. Raise `SpillPolicy.threshold_lines` (e.g. from `40` to `80` or `100`) and review `preview_lines` / `threshold_bytes` / `max_preview_bytes` defaults in `src/toas/config.py`.
2. Update any tests/docs asserting the previous default `40`.

## Acceptance

- Small ~50-line outputs stay inline without spilling.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.
