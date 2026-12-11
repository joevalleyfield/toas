Filed as: 261211-compact-bounds-display-and-profile-regions
FKA:
AKA: compact bounds display; quiet inline limits; fixed vs expanding spill regions
Legacy index:

keywords: projection, usability, inception, defaults, policy
Related: `261210-declared-output-bounds-parent`; `261111-spill-threshold-tuning`

# Compact bounds presentation and fixed-vs-expanding profile regions

Status: INCEPTION; follow-on captured during the 2026-12-11 spill series landing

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

## Exit from inception

- Decide when `Limits:` should be shown (e.g. only on spills, brake clamps, or
  explicit overrides, rather than routine bounded reads) and how compact
  range/attribute syntax should look.
- Decide whether `SpillProfile` needs a region-sizing policy (e.g. fixed head +
  expanding tail) once real session usage shows proportional scaling falling
  short.
