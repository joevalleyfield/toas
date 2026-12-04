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
