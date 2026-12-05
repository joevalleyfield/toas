Filed as: 261204-state-step-repair-roundtrip
Related: `261111-state-transition-fluidity`, `261204-state-response-diagnostics-and-prose`, `261204-state-step-native-tool-call-fallback`
keywords: state-step, repair, vim, diagnostics, recovery, transcript

# State-step failed-response visibility and repair roundtrip

Status: OPEN; design capture

## Context (observed 2026-12-04 in `brlcad`)

When a `state_step` inference fails validation/parsing under `## TOAS:RUN ...`:
- `session.md` only receives `[ERROR] ... response preview='...'` (truncated to
  240 chars) and `[run failed] ...`.
- The model's full `response_content` is recorded in `events.jsonl` (`llm_call`),
  but is **lost from the transcript**—so the operator cannot inspect it,
  hand-fix a single stray brace, or smoothly send it back to the model for
  repair without deleting the `TOAS:RUN` block and re-running cold.

## Direction

Keep recovery in a state-like projection rather than forcing a cold retry:
1. **Preserve/surface the failed response**: Either render the full failed
   `response_content` (e.g. in a bounded/inert block on `TOAS:RUN` failure)
   or provide a `/repair` directive that pulls the latest failed `llm_call`
   for the active `STATE` turn from `events.jsonl`.
2. **State-like repair roundtrip**: Feed the model:
   - prior `state` (already in `packet["state"]`),
   - the assistant's complete failed `response_content`,
   - the exact parse/validation error (line/col, `parsed keys`, `trailing=`),
   - and any operator note/head-tail context.
