Filed as: 261118-bound-replace-block-diagnostics
FKA:
AKA: replace_block mismatch diagnostic spill
Legacy index:

keywords: replace_block, diagnostics, spill, file_match_ops, ux
Related: `261111-spill-threshold-tuning`

# Route `replace_block` mismatch diagnostics through a `"diagnostic"` spill profile

Status: CLOSED

## Objective

Prevent `replace_block` mismatch diagnostics from spilling under the default
`40`-line / `4000`-byte threshold without truncating `best-window diff`, so an
operator or model has the full diff and line range needed to repair the patch
in one turn.

## Resolution

- Added `"diagnostic"` `SpillProfile` to `DEFAULT_SPILL_PROFILES` in
  `src/toas/config.py` (`threshold_lines=250`, `threshold_bytes=25000`,
  `head_lines=40`, `tail_lines=40`, `elide_duplicates=False`,
  `preview_lines=80`, `max_line_width=1000`, `max_preview_bytes=12000`).
- Updated `render_default_error` in `src/toas/tools_cluster/rendering.py` to
  route `replace_block` errors through `spill_mode="diagnostic"` (unless the
  result specifies an explicit `spill_mode`).
- Anchored `file context near overlap` in `src/toas/tools_cluster/file_match_ops.py`
  around the divergence edge (`max(0, overlap.b - 40, file_end - 80)`) and added
  1-based `lines {start_line}-{end_line}` to `best equal-length region`.
