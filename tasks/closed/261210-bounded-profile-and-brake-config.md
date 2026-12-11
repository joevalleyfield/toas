Filed as: 261210-bounded-profile-and-brake-config
FKA:
AKA: configurable safety brake; bounded spill profile in config
Legacy index:

keywords: config, implementation, defaults, policy, follow-on
Parent: `261210-declared-output-bounds-parent`
Related: `261111-spill-threshold-tuning`; `261208-raise-default-spill-thresholds`

# Make the bounded profile and safety brake configurable

Status: CLOSED; implemented in commits 3 (`f97a5f7b`), 4 (`bda7cf1e`), and 5 (`9ce007e8`)

`DEFAULT_BOUNDED_SPILL_THRESHOLD_*` (500/50,000) and
`DEFAULT_SPILL_SAFETY_BRAKE_*` (1000/100,000) are hard-coded in
`tools_cluster/rendering.py`. Move both into the configured spill surface
(`spill.profiles` / `SpillPolicy`) so users can set them. Declared values may
exceed the brake but are clamped to it, and the clamp is reported. Design the
keys with the expectation that most of this surface becomes agent-facing and
sometimes gated.

Also reconcile the inconsistent 40/4000 versus 80/4000 defaults between
`SpillProfile` and the `SpillPolicy` fallback.

## Acceptance

- Bounded profile and brake values come from config with documented defaults.
- Changing them changes render behavior without code edits.
- A declaration past the brake is clamped and the banner says so.

## Progress and Evidence

Commit 3 of the spill series (`refactor(config): move bounded profile and
brake constants into SpillPolicy`), defaults unchanged.

- `SpillPolicy` gains `safety_brake_lines` / `safety_brake_bytes` (1000 /
  100,000, positive-int validated at construction and via `/config set`);
  `DEFAULT_SPILL_PROFILES` gains `bounded` (500 / 50,000).
- `SpillProfile` fields are Optional; `SpillPolicy.resolve_profile(name)` fills
  unset fields from the base policy. Existing named profiles keep their values.
- Rendering, shell_ops, and `state_step` read the bounded thresholds and the
  brake from the active spill policy; the `DEFAULT_BOUNDED_*` and
  `DEFAULT_SPILL_SAFETY_BRAKE_*` constants are deleted.
- Tests: config defaults/validation (`tests/test_config.py`) and render
  behavior under overridden bounded/brake values
  (`tests/test_tools_rendering.py`).

Acceptance: "come from config with documented defaults" and "changing them
changes render behavior without code edits" are met. Remaining: clamp
reporting in the banner (declarations do not exist yet) and the 40 vs 80
default reconciliation.

Commit 5 (`feat(spill): report effective limits, their source, and brake
clamps`).

- `resolve_spill_settings` now records where each threshold and preview limit
  came from (`declared`, `named profile <name>`, `bounded profile`, `default`)
  and the unclamped value of any threshold the safety brake cut. The spill
  banner ends with `Limits: 1000 lines (declared, clamped from 5000 by safety
  brake 1000), 4000 bytes (default).`
- An unspilled shell or `read_file` result that used non-default limits (or a
  clamp) gets one `Limits: ...` line after its header, outside the
  `toas-output` fence and never beside a banner. Base-default results are
  unchanged.
- Tests: `tests/test_tools_rendering.py` covers each source label, line and byte
  clamps, banner vs inline placement, no duplication, and no noise for defaults.

Acceptance: "a declaration past the brake is clamped and the banner says so" is
now met, so every bullet is met.

Closure note (2026-12-11): the 40 vs 80 default mismatch between `SpillProfile`
and `SpillPolicy` was already reconciled by commits 3 and 4 (`SpillProfile`
fields are now `None` and fall through to `SpillPolicy`'s `80/4000`, and
`DEFAULT_SPILL_THRESHOLD_LINES = 40` in `rendering.py` was deleted). Named
profiles `test` and `raw` keep their explicit `40/30` values intentionally.
All acceptance criteria are met; closing this follow-on.
