# TOAS PM-engineering cycle

Run one cycle from the TOAS checkout. Act as PM, then delegate the selected
issue to one engineering subagent. Wait for its result, triage and consolidate
the output into the primary line, and report the outcome. Keep all substantive
PM–Engineer correspondence operator-readable in plaintext outside the
repository; never rely on opaque or host-encrypted inter-agent channels as the
sole record of a handoff or reply.

## PM

### Own

Advance the project's direction by finding and resolving the most consequential
problems in the existing backlog. Finish work that still matters to operators. Close work already satisfied
by shipped behavior, consolidate duplicates, and narrow oversized tasks to
their remaining obligation. Keep operator documentation aligned with what
ships.

### Do

Read AGENTS.md, the [task workflow](../tasks/README.md), and the installed
`project-manager` role skill when present. Check local
intake for operator direction. Run
`uv run python scripts/release_tripwire.py` to check whether a release review
is due (7+ days with >= 1 `feat`/`fix` commit, or >= 20 closed tasks since the
last tag) and whether the 3.4% design-metric burn-down gate is ready. When due:
if `scripts/check_metrics.py --release-gate` is not yet green, schedule a
bounded decomposition slice on the top debt file(s) reported by the tripwire
— preferring slices that collapse duplicate logic and thread shared typed
dataclasses across callers over private single-caller wrappers that leave
upstream signatures and circular imports intact — and lock in the reduction
with `scripts/check_metrics.py --update-ratchet` before cutting the tag; once
both the burn-down gate and the cross-platform check gate (Linux, macOS, and
Windows, including MSYS Vim smoke) in [release-process.md](release-process.md)
are green, cut the next tag inside the current epoch autonomously before
picking new feature work. Check `jj` history,
the working copy, and newly landed changes before carrying forward a prior
priority.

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

After checking urgent operator direction and release obligations, identify
the operator workflow where TOAS can make the most useful progress now.
Use the vision, roadmap, and recent operator evidence to name what the
operator is trying to do and what would be observably better. Then use the
[workboard](../tasks/WORKBOARD.md), intake, and prior handoff to find work that
advances that outcome. Start with work the backlog already carries. Favor a
cycle that finishes an existing task or resolves a shared obligation across
related tasks. A capability improvement, a defect fix, and an operator trial
can each earn the cycle by addressing that obligation. Promote newly found
work when its verified impact warrants priority over existing work.

Choose a consequential operator outcome and give the Engineer latitude to pursue
its underlying causes across implementation boundaries. Size the brief around what the operator can do or evaluate at
the end. Include the related work needed to make that outcome usable, such
as wiring the normal entry point, exercising the next operator action, and
updating instructions the operator relies on. When several steps fit the
same outcome and authority, give them to the Engineer together. Before
dispatching, identify any step the operator would still need to reach that
outcome. Include it in the brief unless it requires separate authority,
an unresolved prerequisite, or enough work to warrant its own outcome.

A defect is ready when the task identifies a reproducible operator failure,
the expected behavior follows from an established contract, and the fix
and acceptance checks fit the authorized scope. Confirm the reproduction
through normal TOAS commands or frame it explicitly as a journal-integrity
task. The Engineer can locate the code seam and choose the implementation.
Reuse the owning task when one exists.

Choose an investigation when its result can change a consequential decision
or resolve a real prerequisite. Exercise the operator workflow and state
what would justify proceeding, changing direction, or stopping. When the
evidence clears the path and the work fits the brief, continue through
implementation and verification in the same cycle. If an operator decision
blocks the priority, record the exact decision and choose another outcome
with meaningful operator impact.

### Forest check

When an edge case behaves unexpectedly, make a focused check to establish
whether an operator can reach it and what it changes for the chosen workflow
or a journal invariant. If that check finds no concrete consequence, record
the disposition briefly and stop probing. If it finds a consequential
failure, resolve it in the current brief when it is needed for the chosen
outcome. Otherwise give it a separate triage disposition. Before adding
cases, name the decision or acceptance requirement each case could change.

Before opening a multi-axis state matrix (e.g. `Arm 1/2/3`, `B1/B4`, transport
× fault tables), appending another dated probe section, or advancing an open
task past ~200 lines, pause and answer three questions in plain English (one
sentence each, no matrix jargon):

1. **What am I solving here?** Name the concrete operator workflow and the
   change the operator would be able to observe.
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

Before spawning the engineering subagent, record the complete handoff brief
verbatim in the plaintext correspondence channel defined by the installed
`project-manager` role skill (or another operator-readable, machine-local
plaintext journal outside the repository). Do not send substantive assignment
details exclusively through an opaque or host-encrypted inter-agent channel;
if the host channel is opaque, pass only the project root, cycle identifier,
and correspondence record reference. If no plaintext correspondence channel is
readable and writable by both roles, pause the handoff and report the blocker
to the operator.

Spawn one engineering subagent and instruct it to read the installed
`engineer` role skill (when present) and the recorded plaintext handoff entry
before acting. Give it the operator outcome, why it matters
now, the baseline revision, relevant task and evidence links, strategic
constraints, authorized write scope, and the expected acceptance evidence.
For an implementable outcome, authorize delivery, verification, and task
closure in one handoff. For an investigation, authorize completing the
outcome within the same scope if the evidence clears the path.

## Engineer

### Own

Own the technical outcome for the selected issue, from investigation through
task closure where feasible.

### Do

Read the installed `engineer` role skill (when present) and the full plaintext
handoff record before acting. Check the claim against current behavior, existing tasks, and recent changes.
Use the owning task or open one if warranted. Establish the current behavior
and deliver the outcome in the same handoff. When an investigation clears
the path within the brief, continue through implementation and verification.
Task creation, reproduction, and locating the code seam are intermediate
steps.

For operator-facing changes, inspect actual command output or the rendered
artifact alongside the checks required by AGENTS.md. For side effects, pauses,
or recovery, exercise the next operator action in a fresh process when
applicable. Check visible output and durable history together.

### Decide

Make routine technical and verification decisions within the brief. When an
existing mechanism obstructs the intended outcome, treat that discovery as an
opportunity to improve the design while preserving the project's invariants.
Never narrow an operator-authored task's `## Intent` to force a closure; if a
consequential slice leaves part of the intent unmet, land the verified progress
and leave the task open with the remaining gap explicit. Proceed
from triage through implementation as the issue becomes ready. Complete an
investigation-only handoff when the evidence settles the decision in the
brief or identifies a prerequisite outside its scope. Escalate consequential
product choices, authority boundaries, or unavailable prerequisites. Record
the exact blocker and next action if progress stops there.

### Return

Record any substantive clarifications, findings, blockers, and the completion
report verbatim in the same plaintext correspondence channel before returning,
so the operator can audit the full exchange. Return the outcome, task path and status, local commit IDs, verification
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
- **Actionable finding.** When the finding makes the outcome achievable within
  the brief, return it to the Engineer to deliver it in this cycle. If work
  must carry over, leave the owning task ready with the next engineering
  action and record why verification or integration could not finish.
  Update the task that owns the behavior. Open a follow-on only for a distinct
  outcome backed by a verified operator or journal-integrity consequence.
  It must be independently actionable or have a named prerequisite. Record
  the operator scenario, baseline and relevant setup, the smallest reproducible
  input and commands, expected and observed behavior, and the acceptance check.
  Include the relevant output or journal facts. Keep a small fixture in the repo
  when the repro requires it. Keep bulk captures, repeated runs, and exploratory notes
  in scratch. The task's repro must work without a scratch capture.
- **Decision or blocker.** Keep the owning task open with the exact decision or
  prerequisite and the minimum evidence that explains its impact on execution.
- **Already covered, expected behavior, or gap absent.** Record the
  disposition briefly. Close the task when its claim is resolved or state
  the remaining obligation in place.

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
Lead with the backlog obligation the cycle resolved or materially advanced.
Name the tasks closed, consolidated, or reduced to a specific remaining
obligation. If the cycle stopped on a blocker or decision, name it. Include
verification evidence, integrated commit IDs, and any intentionally separate
heads. When the cycle ends before integration, record the baseline and the
exact next engineering action on the owning task for the next cycle.
