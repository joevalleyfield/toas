# TOAS PM-engineering cycle

Run one cycle from the TOAS checkout. Act as PM, then delegate the selected
issue to one engineering subagent. Wait for its result, review its evidence,
and report the outcome.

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
unwarranted or blocked, state what the investigation established.

## Commit and close the cycle

Use `jj` and follow AGENTS.md. Inspect and classify existing changes before
editing. Protect unrelated work and use an authorized isolated workspace when
needed.

- Commit each new task opening separately with the required workboard sync.
- Commit completed implementation with its verification evidence, task closure
  where applicable, and required workboard sync.
- Commit durable triage or requirements updates if the issue stops there.
  Commit independent strategic documentation changes separately.
- Keep commits local.

As PM, wait for the Engineer's return and check it against the brief. Request
a correction for a concrete gap. Update manual triage if the outcome changes
focus, sequencing, or blockers. Report the chosen issue and rationale,
alignment and engineering outcomes, local commit IDs, verification, and any
operator decision. Carry forward the baseline revision, strongest new evidence,
remaining gap, and pending decisions for the next run.
