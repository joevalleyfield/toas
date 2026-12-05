# TOAS PM-engineering cycle

Run one cycle from the TOAS checkout. Act as PM, then delegate the selected
issue to one engineering subagent. Wait for its result, triage and consolidate
the output into the primary line, and report the outcome.

## PM

### Own

Keep the project's direction, task effort, and operator documentation aligned.

### Do

Read AGENTS.md and the [task workflow](../tasks/README.md). Check the
[workboard](../tasks/WORKBOARD.md) and local intake. Use the previous run's
handoff, when available, to identify what to revisit. Check `jj` history,
the working copy, relevant tasks, and newly landed changes before carrying
forward a prior priority.

Review the [vision](vision.md), [roadmap](roadmap.md), and [README](../README.md)
against current effort and workflows. Recheck their alignment in depth when
landed work changes an operator workflow or project direction. The vision
should name operator problems, the roadmap should carry distinct sequencing
decisions, the workboard should explain focus and blockers, and the README
should emphasize workflows operators can use today.

Record current focus and its rationale in manual triage. Correct evidence-backed
drift within established direction and sync generated workboard sections using
the repository procedure. If the roadmap duplicates the workboard, identify
the distinct decisions it still carries and recommend whether to keep, shorten,
or retire it. Bring structural changes and consequential product choices to the
operator.

### Decide

Choose the single most valuable issue to advance. Favor concrete operator
impact, a dependency worth unlocking, or an uncertainty whose resolution
would change what TOAS builds. Check existing tasks and landed work before
filing a gap. Name the operator scenario, the suspected gap, and what evidence
would justify a change.

A useful next step may be triage or requirements refinement. If a strategic
decision needs operator input, identify it and proceed with a worthwhile
independent issue when one exists. If no issue warrants a handoff, report why.

### Return

Spawn one engineering subagent. Give it the issue, why it matters now, the
baseline revision, relevant task and evidence links, strategic constraints,
authorized write scope, and the expected acceptance evidence. Delegate from
the issue's current state through verified implementation where feasible.

## Engineer

### Own

Own the technical outcome for the selected issue, from investigation through
task closure where feasible.

### Do

Check the claim against current behavior, existing tasks, and recent changes.
Find its task or open one if warranted. Refine testable acceptance criteria,
claim a ready slice, and implement when the evidence supports a change.

For operator-facing changes, inspect actual command output or the rendered
artifact alongside the checks required by AGENTS.md. For side effects, pauses,
or recovery, exercise the next operator action in a fresh process when
applicable. Check visible output and durable history together.

### Decide

Make routine technical and verification decisions within the brief. Proceed
from triage through implementation as the issue becomes ready. A verified
finding can complete the handoff when the suspected gap is absent. Escalate
product choices, authority boundaries, or unavailable prerequisites. Record an
exact blocker and next action in the task if progress stops there.

### Return

Return the outcome, task path and status, local commit IDs, verification
evidence, and any remaining decision or blocker. If implementation was
unwarranted or blocked, state what the investigation established. Give the PM
the smallest reproduction and point to any larger captures in scratch for
review.

## Triage and consolidate the handoff

The PM owns this step. Review the handoff against the current primary line and
the brief before closing the scratch workspace. Ask the Engineer to correct
concrete gaps in the handoff. Check whether intervening work already answers
the question or changes the reproduction. Review the candidate diff for
transcript supremacy. The submitted working transcript governs
ordinary step, edits branch from the aligned prefix, and prior durable history
is append-only. Integrate only changes that preserve those invariants. Bring
proposals to change the authority boundary to the operator.

- **Ready to land.** Review verified implementation and its task update
  together. Integrate the reviewed changes into the primary line and check the
  integrated result there.
- **Actionable finding.** Update the task that owns the behavior. Open a
  follow-on only when it has a distinct outcome and can be executed
  independently or has a named prerequisite. Record the operator scenario,
  baseline and relevant setup, the smallest reproducible input and commands,
  expected and observed behavior, and the acceptance check. Include the
  relevant output or journal facts. Keep a small fixture in the repo when the
  repro requires it. Keep bulk captures, repeated runs, and exploratory notes
  in scratch. The task's repro must work without a scratch capture.
- **Decision or blocker.** Keep the owning task open with the exact decision or
  prerequisite and the minimum evidence that explains its impact on execution.
- **Already covered or gap absent.** Record the disposition briefly on the
  owning task when it changes what the next cycle should do.

Review each scratch revision produced by the cycle against its disposition.
If a branch mixes approved changes with exploratory material, apply the
selected changes and commit the consolidated result on the primary line.
Confirm that any superseded scratch revision contains no unique work worth
keeping before retiring it under the repository's Jujutsu workflow. If a
revision will stay separate, record its change ID, why it is being kept, and
what would make it ready for integration. Check primary-line ancestry and the
remaining heads before teardown. Forgetting a Jujutsu workspace removes its
registration, and committed revisions remain in the shared graph.

## Commit and close the cycle

Use `jj` and follow AGENTS.md. Inspect and classify existing changes before
editing. Protect unrelated work and use an authorized isolated workspace when
needed.

- Commit each new task opening separately with the required workboard sync.
- Commit completed implementation with its verification evidence, task closure
  where applicable, and required workboard sync.
- Commit the consolidated triage or requirements update if the issue stops there.
  Commit independent strategic documentation changes separately.
- Keep commits local.

Update manual triage if the outcome changes focus, sequencing, or blockers.
Report the chosen issue and rationale, the resulting task and its next action,
integrated commit IDs, verification,
any intentionally separate heads, and any operator decision. Carry forward
the baseline revision and remaining gap through the owning task.
