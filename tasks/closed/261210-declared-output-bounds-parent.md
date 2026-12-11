Filed as: 261210-declared-output-bounds-parent
FKA:
AKA: a priori bounds; agent-declared spill control; bounds modifiers; fence bounds
Legacy index:

keywords: tooling, config, governance, contract, usability, historical, defaults, policy
Related: `261111-spill-threshold-tuning`; `260803-language-exec-fenced-block-lane`; `261125-compound-shell-spill-budget`; `261208-raise-default-spill-thresholds`

# Agent-declared output bounds and spill control (requirements parent)

Status: CLOSED; all five implementation follow-ons landed and closed across the curated 2026-12-11 sequence (`881fc55d`..`211a3ae4`)

## Why

Spill limits are chosen by the runtime from output size alone. The agent's
intent is invisible to it: `cmd | head -n 200` still spills on bytes, a
`tail`-piped long run loses the failure it was meant to find, and fenced calls
cannot say anything about how much output they want. The goal is a small,
uniform vocabulary so the agent says what it wants and the runtime shows its
effective limits.

Priority: get something working for executable fences first (shell-like
`bash exec`), then rationalize the tool arguments and lanes behind it.

## Two mechanisms

1. **Implicit boundedness (heuristic).** The runtime recognizes visible
   bounding intent and selects the *bounded profile*, whatever it is
   configured to be. Raises limits only; a miss is today's behavior.
   - `read_file`: `start_line` / `end_line` (existing; stays as windowing).
   - `search` / `find`: `limit` counts as a bounded signal.
   - shell, `shell_script`, code fences: `head`, `tail`, `sed -n 'a,bp'`,
     other visible forms later.
2. **Declared spill control.** `max_lines`, `max_bytes`, `max_line_length`
   override limits in either direction (raise past the default or cap below
   it). This is the dial, not the boundedness signal. `timeout_s` stays the
   time bound.

## Decisions so far

- `max_lines`, `max_bytes`, `max_line_length` are agent-facing names, uniform
  across lanes. No speculative aliases; add one in the shared parser only if a
  model keeps missing. `max_line_length` maps to the existing preview
  `max_line_width`.
- `max_lines` on `read_file` takes only the new meaning. Its old role was a
  window length, which existed because a window past end-of-file used to
  throw; `read_file` now clamps (`basic_ops.py`), so `start_line`/`end_line`
  cover windowing and the old meaning is retired.
- Declaring either dimension takes the other from the bounded profile
  constant; no hidden proportional lines/bytes scaling.
- The spill banner states effective limits and the source of each
  (declared / bounded profile / default), and states any brake clamp.
- Spill never loses data: overflow goes to scratch and stays pageable.
- A declaration may exceed the safety brake but is reined in by it. The brake
  (now hard-coded 1000 lines / 100 KB) must become user-configurable, and the
  configuration surface is expected to become agent-facing and sometimes
  gated.
- Prefer declaring a bound over piping to `tail`: a pipe discards output, a
  declaration keeps the full output in scratch so a failed long run need not
  be repeated. A heuristic raised limit cannot recover output a pipe ate.
- One sentence of prose goes in every lane's prompt, after the behavior is
  real. Draft: "Output over the inline limit is saved to a file and previewed;
  declare `max_lines` / `max_bytes` to say how much you want inline. Prefer
  `max_lines` to piping through `tail`: a pipe discards output, a declaration
  keeps it."
- Unbounded reads keep current behavior (copy into scratch when over limit).
- Spill *thresholding* (is it a spill?) and spill *previewing* (what is shown
  inline) are separate concerns. A profile may set both, and the existing
  named profiles (`test`, `raw`, `wide`, `diagnostic`; selected by `spill` /
  `spill_mode`) already do. Resolution order for any parameter, at both
  stages: declared arg, then the selected profile (the bounded profile when
  boundedness was detected and none was named), then the base default. Unset
  parameters fall through independently when thresholding and when previewing.
  Per-tool profiles are not assumed to exist; none are mapped today.
- An explicitly named profile (for example `test`) beats detected
  boundedness; the bounded profile fills only what the named profile leaves
  unset.
- A declared `max_lines` also sets the preview size, so overflow never
  previews fewer lines than the agent asked for (today: threshold 40, preview
  30). In `head_tail` mode, when `preview_lines` is explicitly declared (clamped
  by `safety_brake_lines`) and neither `head_lines` nor `tail_lines` is
  explicitly declared, `head_lines` and `tail_lines` scale proportionally to
  fill `preview_lines`, preserving the active profile/policy ratio (for example
  default 10:30 with `max_lines=100` previews 25 head + 75 tail). When
  `preview_lines` or `threshold_bytes` is declared without an explicit
  `max_preview_bytes`, `max_preview_bytes` lifts to `threshold_bytes` so larger
  previews are not chopped at the default 4000-byte cap.
- Invalid fence tokens. The shared parser replaces five per-lane loops and
  must apply one rule; today an invalid `timeout_s` makes the fence silently
  inert and unknown tokens are silently ignored. Rule: a bad token never
  changes behavior silently. A bad *bound* (`max_lines`, `max_bytes`,
  `max_line_length`, `timeout_s`) runs with the default and a visible warning
  in the result: spill never loses data, and a too-small timeout is an
  ordinary recoverable event with the same exposure as any small declared
  timeout. A bad *instruction* (`runtime`, `cwd`, `path`, `persist`,
  `overwrite`) refuses with a diagnostic, since it changes what runs or
  where; `overwrite` already fails closed. Simple form: "a bad bound runs
  with the default and says so; a bad instruction refuses."
  Check when implementing: whether the shell timeout message
  (`shell_ops.py`, "timed out after Ns") already tells the agent to set
  `timeout_s`, and whether an inert-fence diagnostic channel exists.

## Open

- Whether reads should use the original file as the spill file, or all reads
  behave like other outputs (durable snapshot). Current behavior stays: no
  motivating case yet. Revisit if someone has a concrete one.
- User observations (2026-12-11):
  - Future profiles may want fixed-size vs expanding preview regions rather than
    proportional `head_tail` scaling.
  - Follow-on: do not proactively restate bounds inline or bloat
    tool-definition attributes; retain compact range forms like `:100-120,130-140`.

## Follow-ons

- `261210-spill-control-args-on-tools` (closed in `690637aa`)
- `261210-fence-bound-token-parser` (closed in `0796bfe3`)
- `261210-shell-script-boundedness-heuristics` (closed in `e8f04629`)
- `261210-bounded-profile-and-brake-config` (closed with parent)
- `261210-spill-contract-prompt-sentence` (closed in `211a3ae4`)

New follow-on opened from 2026-12-11 review:
- `261211-compact-bounds-display-and-profile-regions`

Related stub: `261210-rename-shell-tool-to-exec` (intentionally untouched).

## Evidence at filing

- Bounded constants `DEFAULT_BOUNDED_SPILL_THRESHOLD_*` (500/50,000) and brake
  `DEFAULT_SPILL_SAFETY_BRAKE_*` (1000/100,000) are hard-coded in
  `src/toas/tools_cluster/rendering.py`; normal limits live in
  `src/toas/config.py` `SpillPolicy`/`SpillProfile`.
- `apply_shell_spill_options` (`shell_ops.py`) sets only `threshold_lines`
  from a declaration, leaving bytes at default.
- Fence parsers in `src/toas/runtime/executable_fence_lanes.py` read only
  `timeout_s`, `runtime`, `cwd`, `path`, `persist`, `overwrite` tokens; the
  `timeout_s` loop is repeated per lane.

## Progress and Evidence

### Resolver refactor (spill series commit 4)

`render_fenced_output`, `render_import_block` and `spill_inert_block` no longer
take nine individual spill kwargs. A frozen `SpillRequest` (declared fields plus
a `bounded` hint) is built once from the result (`SpillRequest.from_result`) and
carried end to end; `resolve_spill_settings` picks each field once and feeds both
threshold checking and preview extraction. Output is unchanged: a 1,050-case
render matrix (3 policies x 14 declared shapes x 5 sizes x 5 tools) hashed
identically before and after. The resolver replaces the duplicated profile /
bounded / policy / brake ladders in `render_fenced_output`,
`spill_inert_block`, `render_import_block` and `render_read_file_success`.

Today's precedence is preserved, not the order decided above. Inconsistencies
pinned by tests for a later commit to normalize:

- Thresholds: a named profile beats a declared threshold (declared beats the
  profile only for line width and preview bytes).
- Preview layout: a named profile beats declared `preview_lines`,
  `head_lines`, `tail_lines`, `elide_duplicates`; with no mode, declared
  head/tail/dedupe are ignored; only an explicit non-profile mode (for example
  `head`) honors them, falling back to 10/20/dedupe rather than the policy.
- Declared `preview_lines=0` falls back to the policy when no mode is named
  but is honored with an explicit non-profile mode.
- The bounded profile fills thresholds only, never preview settings.
- Compound scaling is not in the render path: `shell_ops` writes it into the
  result as ordinary declared thresholds, so the request carries no compound hint yet.
- `spill_inert_block` accepted thresholds it never read; they are gone.

### Declared settings beat the named profile (spill series commit 4b)

`resolve_spill_settings` now applies one order to every field: declared value,
then the named profile, then (thresholds only, when boundedness was detected)
the bounded profile, then the base policy; the safety brake still clamps
thresholds. This fixes the inconsistencies commit 4 pinned:

- A declared threshold beats a named profile (it used to lose).
- Declared `preview_lines`, `head_lines`, `tail_lines`, `elide_duplicates` beat
  the named profile, and are honored with no mode named; undeclared ones fall
  to the profile, then the base policy. The hard-coded 10/20/dedupe fallback
  for an explicit non-profile mode is gone.
- `preview_lines=0` decision: a declared value is honored as given (0 means an
  empty preview), with or without a mode; "falls back to policy" applied only
  to the no-mode path and was an accident of `or`.
- Unchanged: the bounded profile fills thresholds only, and a named profile
  beats detected boundedness.

Pinned tests were updated to this order and extended with head/tail cases.

### Closure (2026-12-11)

All five follow-ons landed as a curated 11-commit sequence (`881fc55d` through
`211a3ae4`, with `check.sh` 100% coverage, `ruff`, `mypy`, and acceptance tests
green on every commit):

- `881fc55d` `refactor(fence): table-driven lane specs behind one token parser`
- `f97a5f7b` `refactor(config): move bounded profile and brake constants into SpillPolicy`
- `bda7cf1e` `refactor(spill): one resolver for threshold and preview`
- `cd80ba84` `fix(spill): declared settings beat the named profile`
- `9ce007e8` `feat(spill): report effective limits, their source, and brake clamps`
- `045607bc` `feat(tools): max_lines, max_bytes, max_line_length on rendered tools`
- `25290ead` `fix(spill): scale head_tail preview to fill declared max_lines`
- `c138cdf4` `feat(read_file)!: retire window-length max_lines`
- `690637aa` `feat(spill): single bounded flag; search/find limit and ranged reads set it`
- `e8f04629` `feat(shell): recognize head/tail/sed -n as bounded`
- `0796bfe3` `feat(fence): max_lines, max_bytes, max_line_length bound tokens`
- `211a3ae4` `docs(prompts): spill contract sentence across lanes; config help topic`

The curated stack delivered the complete behavior at +438 net source lines
(+1069/−631 across 27 files) versus +875 net (+1675/−800 across 30 files) in
the proof-of-concept `spill-spike`. The two 2026-12-11 follow-up observations
are carried forward in `261211-compact-bounds-display-and-profile-regions`.
