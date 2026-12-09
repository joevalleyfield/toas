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

## Remaining acceptance

Keep the task open through the next comparable natural local-model episode.
Inspect a comparable patch in the new request/response trace and compare its
paths with the authored state, projected STATE turn, and durable transition.
If drift recurs, capture a minimal failing proposal and decide which contexts
require a diagnostic before changing merge behavior.
