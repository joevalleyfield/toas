Filed as: 261203-state-episode-entry-and-exit
Parent: `261111-state-transition-fluidity`
keywords: runtime, implementation, historical, correctness, state-step, transition, transcript, operator-command, fluidity

# Boundary-fluid `/state` entry and `/done` exit

Status: CLOSED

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

## Model round-trip verification (2026-12-04)

Baseline `c369d654` exited state mode for both directive roles. With
`/done` in a user turn, the next ordinary request and `toas llm-input`
also exposed the state observation and literal `/done`. The projection
had recognized only a control turn immediately before the assistant handoff.

Projection now tracks the state span from its first typed state and an
optional preceding `/state` directive. It collapses the span when a user or
control suffix contains the same standalone `/done` recognized by state
routing. An ordinary user turn before a control entry stays in the
conversation. A literal `/done` outside an episode also stays visible.

Two loopback SSE replays used six fresh CLI processes apiece for user
entry with control exit and control entry with user exit. In both, the
inference-assisted seed emitted `STATE [[alpha]]`, the first state request
yielded `outcome: complete`, and the new user observation reached a second
state request. Stepping `/done` emitted the adopted state report as an
assistant handoff without another HTTP request. The fourth wire request
was ordinary conversation and contained the pre-state context, the handoff,
and the next user turn, matching `toas llm-input`. The control-entry
fixture preserved a preceding standalone user turn.

The journal kept the earlier snapshots and transitions byte-for-byte.
The adopted lineage retained the state observation, `/done` turn, and
handoff. The next chat appended a normal assistant and `llm_call`.
Reading `llm-input` appended nothing. Baseline and repaired stdout,
request bodies, and journal snapshots are under
`/private/tmp/toas-state-episode-evidence-261204`.

Both regression cases failed at baseline and passed after the projection
fix. The full `./scripts/check.sh` passed with local socket access:
4,330 tests passed, nine skipped, 100.00% statement coverage with no
missing files, all 17 acceptance cases, Ruff, and mypy.

