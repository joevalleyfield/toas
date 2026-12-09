Filed as: 261208-vim-patch-user-marker-decorations
FKA:
AKA: patch USER marker decorations in Vim buffer at LCP resolution
Legacy index:

keywords: active, feature, vim, telemetry, ux

Depends on: `261208-explicit-state-id-anchor-and-user-decorations`

# Patch USER marker ID hints into the live Vim buffer at LCP resolution

Emit decorated `USER` turn markers (`## TOAS:USER [...]` with 7-char `*` ID hints) as soon as `step` resolves LCP—before model generation streams—and have `vim/plugin/toas.vim` patch the matching undecorated `## TOAS:USER` heading line above the run region in one shot via `s:toas_replace_buffer_region`.

## Scope

1. Decorate `new_from_transcript` `USER` turns as soon as LCP is resolved in `step_runtime.py` and notify the async worker (`on_user_marker_decorations` / `marker_decorations` stream event).
2. In `vim/plugin/toas.vim`, handle `marker_decorations` events in `s:toas_apply_run_events` by replacing the matching undecorated `## TOAS:USER` line above the run start marker via `s:toas_replace_buffer_region(..., 1)`.
3. Add unit/integration tests for the worker event and Vim buffer patching.

## Acceptance

- When a run resolves LCP in Vim, undecorated `## TOAS:USER` headings above the run region are patched in-place with their decorated marker (including the 7-char `*` ID hint) without shifting line numbers or clobbering manual edits.
- Targeted tests, `ruff`, and `mypy` pass.

## Resolution

- Split `_decorate_step_telemetry` in `src/toas/runtime/step_runtime.py` into `_decorate_user_telemetry` (called right after LCP resolution, before `_execute_frontier_consequences`) and `_decorate_result_telemetry`, invoking `on_marker_decorations` immediately when `USER` turns are decorated.
- Threaded `on_marker_decorations` through `src/toas/cli_session_commands.py`, `src/toas/operator_api.py`, and `src/toas/runtime/async_step_runtime_worker.py` (emitting `marker_decorations` stream events).
- Added `s:toas_patch_user_markers` in `vim/plugin/toas.vim` (called from `s:toas_apply_run_events`) to patch undecorated `^## TOAS:USER\s*$` headings above the run region in-place via `s:toas_replace_buffer_region(bufnr, lnum, lnum, [marker], 1)`.
- Added `test_run_step_emits_user_marker_decorations_before_generation` in `tests/test_runtime_step_runtime.py`.

## Host relay verification

The stdio host initially emitted no marker event because the step facade
dropped the callback. Forwarding it exposed a second gap in the event
registry: the host rejected `marker_decorations` as an unknown kind.

The facade now forwards the callback and the shared registry classifies the
marker event as projected. A real stdio host with compact decoration and a
local model stand-in emits one decorated USER marker with its ID hint before
the first answer delta, succeeds, and leaves the working file byte-identical.
