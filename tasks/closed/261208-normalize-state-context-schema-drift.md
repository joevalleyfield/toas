Filed as: 261208-normalize-state-context-schema-drift
FKA:
AKA: state.context key drift cleanup; 3B model state_patch normalization
Legacy index:

keywords: active, ux, state-step, schema, low-hanging-fruit

# Preserve field paths in proposed state patches

## Observed

In the scratch-workspace episode journal, `st_7db08b40a72b45aaa8db9336ae8ee905`
introduced `context.open_questions` while the authored state already
had top-level `open_questions`. The later transition
`st_69b7909b98ef4935a90a3e9c6c3c794e` put updates to existing
top-level `status`, `next_steps`, `open_questions`, `risks`, and
`notes` under `state_patch.context` alongside genuine context changes.
The next state retained both sets of fields, leaving the top-level values
stale. A later seed in the same episode used the intended paths.

## Change

The default state-step instructions now tell models to update existing fields
at the paths in the supplied state. A mixed JSON example shows a top-level
`next_steps` change and a `context.environment` change in the same patch.
The protocol accepts open-ended nested state, so the instructions derive paths
from the supplied structure. Automatic promotion would require deciding which
value wins when both paths exist and whether a nested path was intentional.

## Verification

- `toas prompt state/instructions_v1` rendered the added rule and example.
- At baseline `211a690b`, stepping an alpha state with root `status: probing`
  against a loopback model that put `status: ready` under
  `state_patch.context` left the root status at `probing` and added
  `context.status: ready` in the emitted STATE/2 and durable transition.
  The request had no field-location guidance.
- The candidate's live model request included the rule and example. A
  deterministic mixed patch updated four root fields and
  `context.environment` at their original paths, preserved custom context
  data, and recorded the same patch and result it projected in STATE/2. An
  intentionally nested duplicate still preserved both paths. Each step left
  its authored transcript byte-identical.
- A paired synthetic state update on Qwen 4 A3B Q8_K_XL kept all four fields
  at root with both the baseline and revised instructions. This confirms a
  valid live response with the new prompt. The original drift did not recur
  in that fixture.
- `./scripts/check.sh` passed with 4,506 tests, nine skips, 100.00% statement
  coverage, 17 acceptance scenarios, Ruff, and mypy.
- **2026-12-17 live natural local-model episode (`Qwen 4 A3B Q8_K_XL` at
  `http://localhost:8081/v1`, target `qwen4`)**:
  - In an isolated scratch project outside the repo, seeded
    `## TOAS:STATE [[alpha]]` with top-level `goal`, `status`, `next_steps`,
    `open_questions`, `risks`, `notes`, and `artifacts` alongside nested
    `context` (`repo`, `environment`, `entry_point`, `test_runner`).
  - Confirmed via `toas step --preview-request` that the outbound packet
    included the `state/instructions_v1` field-path rule and mixed
    `next_steps` + `context.environment` example.
  - Stepped a 13-step natural investigation-and-fix episode (7 live inferences
    `STATE/2`..`STATE/8` plus 6 tool-execution steps across `read_file`,
    `find`, `exec`, `python_script`, and `replace_block`) through
    `status: complete` / `outcome: complete`.
  - In `STATE/3` (`st_ac92927d6fdd45618b18084c0f393a45`), the model issued a
    mixed patch updating all five previously-drifting top-level fields
    (`status`, `next_steps`, `open_questions`, `risks`, `notes`) at root
    alongside genuine nested `context` updates (`repo`, `environment`,
    `entry_point`, `test_runner`, `test_file`) under `state_patch.context`.
  - Across all 7 model-proposed transitions (`STATE/2`..`STATE/8`), zero
    top-level keys drifted under `context.*`, and every projected `STATE/N`
    turn matched its durable `state_transition.state_after` in `events.jsonl`
    exactly (7/7).

## Remaining acceptance

Satisfied by the 2026-12-17 live local-model episode above; ready to close.
