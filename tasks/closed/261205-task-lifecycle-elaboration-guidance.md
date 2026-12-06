Filed as: 261205-task-lifecycle-elaboration-guidance
FKA:
AKA: task stage progression; elaboration in-task vs follow-on; task sizing norm
Legacy index:

keywords: docs, governance, active, maintainability, tasks, lifecycle, elaboration, sizing, conventions

# Task lifecycle and sizing guidance

Make `tasks/README.md` state how a task transforms from inception to exit,
so elaboration refines the task file itself instead of being deferred to a
follow-on.

## Current Reality

`## Lifecycle Notes` defines only `inception` and its promotion rule;
nothing states the stages between inception and exit, or where design work
belongs. `## Requirements Parent Pattern` says "prefer multiple focused
follow-ons over one broad 'implement the design' child" without defining
"focused".

2026-12-05 in-session: a task filed as `inception` with design-scoped
acceptance criteria was declared closeable once those criteria were
checked. It was not closeable — it was elaboration-complete and
implementation-ready. The false completion claim reached a commit and had
to be corrected. Task granularity was separately re-derived from operator
pushback three times because no doc states the sizing norm.

## Desired Reality

`tasks/README.md` states the stage progression, states that elaboration
refines the task file by replacement rather than deferring to a follow-on,
and defines follow-on granularity as a cohesive change request.

## Gap Analysis

Two omissions in the discipline layer, both of which produced wrong moves:

- No stage progression, so "design criteria checked" was read as
  "task complete". Exit needs the task's own acceptance criteria met with
  evidence; design criteria are an intermediate stage.
- No sizing norm, so "focused follow-on" was read as "narrow", pushing
  design work into children and inviting one-stage tasks. The norm is
  change-request sized: a feature or a contiguous group of slices.

## Transformations

- Rewrite `## Lifecycle Notes` to state the progression (inception ->
  elaboration -> implementation-ready -> implementation progress -> exit),
  and that stages are a progression one task goes through, not a
  classification of tasks.
- State that elaboration is the task's own work: design truth, rejected
  candidates, and confirmed facts land in the file by refinement and
  replacement, and task files are living documents.
- State that meeting a task's design criteria does not close a task that
  has not been implemented.
- Define "focused" in the Requirements Parent Pattern as a cohesive change
  request rather than one stage, and state that the design work a
  follow-on needs belongs to the parent.

## Evidence

- A reader can determine from `tasks/README.md` alone whether a task is
  implementation-ready or exit-eligible.
- The sizing norm is stated once, so granularity is not re-derived per
  session.

## Open Fronts

- Whether the child's stale `inception` lifecycle keyword needs a broader
  vocabulary pass beyond `261205-model-help-operator-command-seam`.

## Next Actions

- Edit `## Lifecycle Notes` and the Requirements Parent Pattern guidance.
- Run the workboard sync after keyword changes.

## Progress Evidence

Closed: `tasks/README.md` states the stage progression (inception ->
elaboration -> implementation-ready -> implementation progress -> exit),
states that elaboration refines the task file by replacement rather than
deferring to a follow-on, and defines "focused" follow-ons as a cohesive
change request rather than one stage. A reader can now determine from the
README alone whether a task is implementation-ready or exit-eligible, and
the sizing norm is stated once instead of being re-derived per session.

The README update and this closure land in the same change, per the
requirement that a commit achieving a task's ends stitches progress to it.

Not addressed: the broader lifecycle-keyword vocabulary pass named in Open
Fronts. `261205-model-help-operator-command-seam` was promoted from
`inception` to `active` during this work; whether other open tasks carry
stale lifecycle keywords is unexamined.
