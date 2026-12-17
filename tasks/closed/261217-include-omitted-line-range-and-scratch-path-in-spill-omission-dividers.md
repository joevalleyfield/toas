Filed as: 261217-include-omitted-line-range-and-scratch-path-in-spill-omission-dividers
FKA:
AKA: include omitted line range and scratch path in spill omission dividers
Legacy index:

keywords: historical, feature, projection, usability

Related: `261211-compact-bounds-display-and-profile-regions`

# Include omitted line range and scratch path in spill omission dividers

Status: CLOSED (2026-12-17)

## Intent

Make spill omission dividers self-contained (`--- [lines A..B omitted: N lines; full output: <path>] ---`) so anonymous `exec` / `shell_script` outputs expose the exact omitted line range and scratch path right at the gap rather than relying on arithmetic from the fence header or a recognized file path.

## Changes

- `src/toas/tools_cluster/spill_ops.py`: `_omission_divider` now formats explicit `lines {start}..{end} omitted: {count} line(s)` spans and appends `; full output: {scratch_rel_path}` when a scratch path is provided; threaded `scratch_rel_path` through `extract_spill_preview` and its mode extractors while dropping unused `min_repeat` and `anchors` parameters (lowering one Pylint metric ceiling in `scripts/metrics_baseline.json`).
- `src/toas/tools_cluster/rendering.py`: `spill_inert_block` passes `scratch_rel_path` to `extract_spill_preview` while keeping the standalone trailer line for clean line-boundary copy/paste.
- `tests/test_tools_spill_ops.py`, `tests/test_tools_rendering.py`: updated omission divider assertions to cover explicit ranges, singular/plural line counts, and scratch path inclusion.

## Verification

- Inspected end-to-end rendered `shell_script` spill output (`--- [lines 11..232 omitted: 222 lines; full output: .toas/scratch/ib_....txt] ---` with standalone trailer line preserved).
- Full `./scripts/check.sh` gate (pytest with 100% coverage, acceptance tests, `ruff`, `mypy`, workboard invariants, and design-metric ratchet).
