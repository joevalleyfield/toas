Filed as: 261203-state-episode-entry-and-exit
Parent: `261111-state-transition-fluidity`
keywords: state-step, transition, transcript, operator-command, fluidity

# Boundary-fluid `/state` entry and `/done` exit

Status: IN PROGRESS

## Objective

Implement the minimal boundary-fluid transition between normal conversation
and state-step mode:
1. `/state [--template <name>] [--blank] [goal...]` operator command to seed
   `## TOAS:STATE [[alpha]]` from normal conversation (with inference-assist
   seeding when prior conversation and generation are available, or `--blank`
   for template-only seeding).
2. Sticky state mode when the model proposes `outcome: complete` and the
   operator appends a follow-up `## TOAS:USER` observation without `/done`.
3. `/done` directive to close an active state episode, emit an
   `## TOAS:ASSISTANT` handoff turn, and return subsequent `## TOAS:USER` turns
   to normal conversation routing.
4. Structural collapse of closed `/state ... /done` episodes in
   `project_llm_input_from_messages` into the `## TOAS:ASSISTANT` handoff turn.

## Acceptance Criteria

- `/state` from `USER` or `CONTROL` renders `## TOAS:STATE [[alpha]]` and
  routes the next step to state mode.
- Following `outcome: complete` with `## TOAS:USER` (without `/done`) stays in
  state mode and runs another inference step.
- `/done` closes the episode with an `## TOAS:ASSISTANT` handoff turn, and a
  subsequent `## TOAS:USER` turn routes to normal conversation.
- `project_llm_input_from_messages` collapses closed `/state ... /done`
  episodes to `[pre-state turns, handoff assistant, post-exit turns]` while
  preserving exclusion of unclosed `state`/`state-diff` turns.
- Full test suite and 100% coverage gate pass.

## Progress (2026-12-03)

- Implemented `/state` (`src/toas/runtime/operator_command_transcript.py`),
  `parse_done_directive` and `reopen_terminal` (`src/toas/runtime/state_step.py`),
  active-episode routing + `/done` handoff (`src/toas/cli_session_commands.py`),
  and structural closed-episode collapse in `project_llm_input_from_messages`
  (`src/toas/graph_message_edges.py`).
- Added public-seam tests in `tests/test_state_episode_fluidity.py`.
- Verified `./scripts/check.sh` (with proxy env vars unset): `4328 passed, 9 skipped, 17 deselected` + `17 passed` (real-model deselected slice), **100.00% statement coverage** across all 186 files (`29077` statements, `0` missed). `ruff check` clean on all modified files (2 pre-existing `I001` warnings in unrelated `tests/test_runtime_session_rotation.py` and `tests/test_shell_intent.py`).

## Operator documentation check (2026-12-04)

The README now describes the entry, adoption, follow-up, and exit steps.
In a fresh local CLI fixture, `/state --blank Inspect handoff` emitted
`## TOAS:STATE [[alpha]]`. After adoption, a control turn with `/done`
emitted an assistant handoff of `Goal: Inspect handoff`. Adopting the handoff
and stepping a new user turn with `/pwd` produced a normal slash-command
result. `toas llm-input` showed the handoff and new user turn, and the
journal recorded the seed and exit without a model call.

