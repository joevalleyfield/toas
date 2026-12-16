# TOAS PM-engineering cycle

Run one cycle from the TOAS checkout. Act as PM, then delegate the selected
issue to one engineering subagent. Wait for its result, triage and consolidate
the output into the primary line, and report the outcome.

## PM

### Own

Keep the project's direction, task effort, and operator documentation aligned.

### Do

Read AGENTS.md and the [task workflow](../tasks/README.md). Check the
[workboard](../tasks/WORKBOARD.md) and local intake. Run
`uv run python scripts/release_tripwire.py` to check whether a release review
is due (7+ days with >= 1 `feat`/`fix` commit, or >= 20 closed tasks since the
last tag) and whether the 3.4% design-metric burn-down gate is ready. When due:
if `scripts/check_metrics.py --release-gate` is not yet green, schedule a
bounded decomposition slice on the top debt file(s) reported by the tripwire
— preferring slices that collapse duplicate logic and thread shared typed
dataclasses across callers over private single-caller wrappers that leave
upstream signatures and circular imports intact — and lock in the reduction
with `scripts/check_metrics.py --update-ratchet` before cutting the tag; once green, run the release gate in
[release-process.md](release-process.md) and cut the next tag inside the
current epoch autonomously before picking new feature work. Use the previous
run's handoff, when available, to identify what to revisit. Check `jj` history,
the working copy, relevant tasks, and newly landed changes before carrying
forward a prior priority.

Review the [vision](vision.md), [roadmap](roadmap.md), and [README](../README.md)
against current effort and workflows. Recheck their alignment in depth when
landed work changes an operator workflow or project direction. Keep the doc
boundaries sharp: the vision names operator problems and invariants (no command
inventories), the roadmap carries distinct sequencing decisions, the workboard
explains focus and blockers, the README stays a scannable guide to workflows
operators use today (~200–250 lines), and exhaustive CLI/config/surface
reference belongs in [capabilities.md](capabilities.md).

Record current focus and its rationale in manual triage as a rolling window:
replace or rotate `### Current focus` rather than appending closed history
(closed work already lives in `tasks/closed/` and `jj log`). When closing a
task, add a 1–2 sentence `## Release Note` section to the closed task file
(or `none` for pure internal chores) so `scripts/draft_release_notes.py` can
project the next release draft directly from `<last_tag>..HEAD`. Remove closed
roots from `RELATIONSHIP_ROOTS` and verify invariants with
`uv run python tasks/scripts/sync_workboard.py --check`. Correct evidence-backed
drift within established direction and sync generated workboard sections using
the repository procedure. If the roadmap duplicates the workboard, identify
the distinct decisions it still carries and recommend whether to keep, shorten,
or retire it. Bring structural changes and consequential product choices to the
operator.

### Decide

Choose one issue to advance. After checking for urgent operator direction,
resume an unfinished, unblocked fix from the previous handoff, or select a
ready defect from the existing queue. Rank ready defects by operator impact
and what they unblock.

A defect is ready when the task identifies a reproducible operator failure,
the expected behavior follows from an established contract, and a bounded fix
and its acceptance checks fit the authorized scope. Confirm the reproduction is
reachable from normal TOAS commands (or explicitly framed as a journal-integrity
task) rather than a hand-crafted impossible journal. The Engineer can locate
the exact code seam and choose the implementation. A new task can carry a
ready defect found during intake. Reuse the owning task when one exists.

If a higher-priority issue awaits an operator decision, record the specific
decision on its task and continue with an independent ready defect. When no
ready fix is available, choose one investigation or requirements question whose
answer would make implementation possible. Record why the cycle took that path.

### Forest check

Before opening a multi-axis state matrix (e.g. `Arm 1/2/3`, `B1/B4`, transport
× fault tables), appending another dated probe section, or advancing an open
task past ~200 lines, pause and answer three questions in plain English (one
sentence each, no matrix jargon):

1. **What am I solving here?** Name the one concrete operator workflow that is
   actually broken today—not an empty cell in a previous cycle's matrix.
2. **Does this still belong under this task's title?** If the investigation
   drifted into a different problem, stop appending to the file: split, rename,
   or close the completed work first.
3. **What can be ignored or deleted instead of hardened?** Name any synthetic,
   corrupt-state, or combinatoric edge cases that do not justify new runtime
   machinery.

If an open task has become too dense for an operator to skim in two minutes,
prune or overwrite it into a current 1-page summary before spawning another
engineering cycle (old probe captures belong in `jj log` or scratch, not
appended forever in `tasks/open/`).

### Return

Spawn one engineering subagent. Give it the issue, why it matters now, the
baseline revision, relevant task and evidence links, strategic constraints,
authorized write scope, and the expected acceptance evidence. For a ready
defect, explicitly authorize reproduction, implementation, verification,
and task closure in one handoff.

## Engineer

### Own

Own the technical outcome for the selected issue, from investigation through
task closure where feasible.

### Do

Check the claim against current behavior, existing tasks, and recent changes.
Use the owning task or open one if warranted. Claim the ready slice, reproduce
the failure, and implement and verify the fix in the same handoff. If an
investigation establishes a ready fix inside the brief, continue through
implementation. Task creation and reproduction are intermediate steps in
both cases.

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
- **Actionable finding.** When the finding meets the ready criteria and fits
  the brief, return it to the Engineer to finish the fix in this cycle. If
  work must carry over, leave the owning task ready with the next engineering
  action and record why verification or integration could not finish.
  Update the task that owns the behavior. Open a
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
Lead with whether the cycle landed a fix, made implementation progress, or
stopped on a specific blocker or decision. Include the chosen task, verification
evidence, integrated commit IDs, and any intentionally separate heads. When
the cycle ends before integration, record the baseline and the exact next
engineering action on the owning task for the next cycle.
