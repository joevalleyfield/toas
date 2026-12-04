Filed as: 261204-state-batch-grant-and-run-friction
Related: `261111-state-transition-fluidity`, `260926-state-step-requirements`
keywords: state-step, shell, grants, operator-ergonomics, ux

# State-batch shell grant harvesting and `/run` friction

Status: OPEN; dogfood UX observation

## Observed in `brlcad/.toas/session-261204-1818-build-brlcad.md` (2026-12-04)

1. **Manual grant harvesting**: When a `STATE` turn proposes a `pending_tools`
   batch of shell commands (e.g. `uname`, `cmake`, `gcc`, `make`, `git`,
   `nproc`, `python3`), 6 fail with `tool shell disallows command: ...`.
   The operator has to manually harvest every disallowed command name into
   `/shell add ...`. A `/shell add --pending` (or `grant-pending`) helper
   would eliminate that manual extraction.
2. **`/run` vs. `STATE` batch (`continue_on_error: true`)**: After granting
   with `/shell add`, issuing `/run` in a `STATE` transcript routes through
   normal plan-execution semantics, which halts on the first error
   (`cat /etc/os-release` exit 1) and ignores `STATE/2`'s
   `continue_on_error: true`, leaving the remaining pending tools unrun.
3. **Model prose instead of JSON on `STATE [[alpha]]`**: Local model
   (`Qwen3.8-27B`) occasionally emitted conversational prose on the first
   state step (`invalid state-step JSON response`), requiring a retry.
4. **Approve-and-run friction with branch-isolated grants**: Now that
   state-step shell grants are strictly branch-isolated, granting via
   `/shell add <cmds>` after a `STATE` turn emits a `## TOAS:USER`
   `Shell policy: add ...` turn. Leaving that turn at the frontier causes
   `_run_state_step_impl` to see `cleaned_input_turns` as non-empty and skip
   `pending_tools`.

## Decision & Scope (2026-12-04)

- **In scope**: Implement `/approve` in `_run_state_step_impl` to grant any
  disallowed shell commands from `pending_tools` on the active state lineage
  (`scope="session"`, `source_message_id=current_state_message_id`) and
  immediately execute the pending batch in one step.
- **Out of scope**: Adding `/shell add --pending` (possible future
  follow-on, left out of scope here).


