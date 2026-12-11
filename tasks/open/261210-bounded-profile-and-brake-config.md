Filed as: 261210-bounded-profile-and-brake-config
FKA:
AKA: configurable safety brake; bounded spill profile in config
Legacy index:

keywords: config, implementation, defaults, policy, follow-on
Parent: `261210-declared-output-bounds-parent`
Related: `261111-spill-threshold-tuning`; `261208-raise-default-spill-thresholds`

# Make the bounded profile and safety brake configurable

Status: OPEN; follow-on, not started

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
