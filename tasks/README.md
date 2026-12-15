# Tasks

This directory holds active, closed, and recurring task files.

## Local Intake

PM reviews [`tasks/in/`](in/README.md) at the start of triage alongside
the workboard and existing tasks. Each triaged note becomes a tracked task
or is recorded on the task that already owns the work. Act or defer in
`tasks/open/`. Record rejections in `tasks/closed/`. The generated workboard
inbox reads `tasks/open/inbox.md`, so list `tasks/in/` directly for local notes.

## Filename Naming Scheme

Use `YYMMDD-short-intent.md` for all new task files.

```text
tasks/open/260606-task-naming-scheme.md
tasks/closed/260606-test-coverage-cleanup.md
```

Rules:

- `YYMMDD` = year (2-digit) + month + day of creation. Easy to mint, gives chronology.
- `short-intent` = kebab-case slug describing the task. Keep it under ~40 chars.
- Same-day same-slug collision is rare; when it happens, disambiguate the slug or merge/split the tasks.
- Do not use `tk_` prefix. Do not use random ids by default.
- Random suffixes (e.g. `zrbftqzi-...`) are an escape hatch for intentionally exploratory or hard-to-name work only.

## Continuity Fields

Include these near the top of every task file:

```markdown
Filed as: 260606-task-naming-scheme
FKA:
AKA: task handles; task ids
Legacy index:
```

- `Filed as:` records the original handle at creation. Never change this line.
- `FKA:` lists previous handles after renames, separated by semicolons.
- `AKA:` lists search-friendly aliases and alternate phrasings, separated by semicolons.
- `Legacy index:` holds old numerical task ids (e.g. `681`) for backward search continuity.

Renames are acceptable when task intent drifts. Preserve the original name via `Filed as:` and prior names via `FKA:`.

## Relationship Fields

Tasks may be linear when the work is genuinely independent, but active planning
should preserve tree or graph shape when the work has structure.

Use lightweight relationship lines in prose near the top of the file:

```markdown
Parent: `260614-architecture-follow-through-coordination`
Depends on: `260614-example-prerequisite`
Blocks: `260614-example-dependent-task`
Blocked by: `260614-example-prerequisite`
Related: `260614-example-adjacent-task`; `400`
```

Guidelines:

- `Parent:` means the task is a child of an umbrella or coordination task.
- `Depends on:` means this task has a real prerequisite or causal dependency,
  whether that prerequisite is still open or already resolved.
- `Blocked by:` means the unresolved subset of `Depends on:`; the task cannot
  currently proceed or close until those items are addressed.
- `Blocks:` means other tasks are still actively gated on this task.
- `Related:` means adjacency matters, but order does not.
- Prefer explicit manual relationships for active architecture or coordination
  work; do not wait for automation to infer them.
- Avoid forcing a tree when the work is really a graph. A task can have one
  parent for navigation while still naming multiple related or blocking tasks.
- Keep relationship fields light for inception tasks; name only the links that
  would help a future reader choose or sequence work.
- When a blocker closes, remove it from `Blocked by:`. Keep it under
  `Depends on:` if the causal prerequisite still matters; otherwise drop it or
  demote it to `Related:` if only adjacency/history remains.

## Migration

- Apply the new scheme to all newly created tasks.
- When touching an existing numerical task, add `Legacy index:` and optionally rename if the task is already being edited.
- Do not bulk-migrate existing tasks unless it clearly reduces friction.

## Keyword Convention

Use a single `keywords:` line near the top of each task file.

Format:

```md
keywords: runtime, implementation, active, compatibility, async, transport, watch, cancel
```

Rules:

- keep values flat and comma-separated
- use lowercase tokens
- make the value set disjoint where practical
- include one lifecycle token so open/inception/parked/historical state is
  grep-friendly
- prefer stable topic keywords over prose

## Controlled Vocabulary

Use these values for the structured portion of `keywords:`

- `domain`: `runtime`, `projection`, `config`, `transport`, `tooling`, `surface`, `docs`, `exploration`
- `mode`: `implementation`, `hardening`, `decomp`, `migration`, `governance`, `investigation`, `explore`
- `lifecycle`: `active`, `inception`, `parked`, `blocked`, `follow-on`, `historical`
- `objective`: `correctness`, `maintainability`, `contract`, `usability`, `performance`, `compatibility`, `research`

## Open Themes

These are freeform theme keywords that can be used as needed:

- `async`
- `transport`
- `watch`
- `cancel`
- `stream`
- `transcript`
- `frontier`
- `projection`
- `graph`
- `shell`
- `vim`
- `config`
- `parity`
- `coverage`
- `decomposition`
- `logging`
- `search`
- `patch`
- `workboard`
- `naming`
- `docs`
- `ipc`
- `provenance`
- `authority`
- `boundaries`
- `defaults`
- `policy`

## Lifecycle Notes

Stages are a progression one task goes through, not a classification of
tasks. An inception task is an implementation-ready task that is not yet
implementation-ready.

- `inception` means a task captures a known pressure or intended future work
  area before it is ready to declare an operating status, owner, sequence, or
  implementation plan.
- Inception tasks should be light. They should explain why the pressure exists
  and what evidence would let the task leave inception.
- Elaboration is the task's own work, not a follow-on's. Design truth,
  rejected candidates, and confirmed facts land in this task's file by
  refinement and replacement. An elaborated task should look visibly
  different from the one that was filed.
- Implementation-ready means the change request names an owner seam, has a
  test story through a public entrypoint, and has acceptance criteria
  describing the finished behavior rather than the design question.
- Implementation progress is recorded in the task file as the change lands.
- Exit means the task's acceptance criteria are met with evidence. Meeting
  the design criteria of a task that has not yet been implemented does not
  close it.
- Do not pair `inception` with `active` or `parked` unless the task has been
  explicitly promoted or deferred after a real triage pass.

Task files are living documents: refine and replace their sections as
understanding sharpens, and do not preserve a filed draft for its own sake.
A follow-on exists to close a gap in code, docs, or tests -- not to
continue the thinking this task should be doing.

## Requirements Parent Pattern

Some work areas benefit from a named split between design truth and
implementation slices:

```text
requirements parent / gap-closing follow-ons
```

Use this pattern when one task is primarily defining:

- a user-facing model
- a contract or invariant
- an audit/mismatch matrix
- a design decision that multiple smaller changes may implement later

Under this pattern:

- the parent task owns the requirements, object model, mismatch analysis, and
  prioritization logic
- follow-on tasks own bounded code/docs/tests that close one concrete gap
- the parent stays the design reference instead of becoming the implementation
  bucket

Guidance:

- keep work in the parent task while the main output is still "what should this
  area mean?" or "what are the gaps?"
- open a follow-on when one seam has a clear owner, acceptance shape, and test
  story
- prefer multiple focused follow-ons over one broad "implement the design"
  child. "Focused" means a cohesive change request -- a feature or a
  contiguous group of slices -- not one stage of one
- the design work a follow-on needs belongs to the parent. A follow-on
  refines its own shape as the gap becomes concrete, but it does not
  re-derive the requirements it is closing
- update the parent task with links/disposition notes as follow-ons are opened
  so it remains the dispatch point

Relationship guidance:

- follow-ons should usually declare `Parent:` back to the requirements parent
- the parent may list important implementation children under `Related:` or
  prose notes if they are not strictly blocking one another

Live example:

- `260627-history-surface-user-intent-alignment` acts as a requirements parent
  for history-surface semantics, while implementation slices should land as
  narrower follow-ons once the per-surface gaps are concrete.

## Release Note Section

When closing a task, add a short `## Release Note` section (1–2 operator-facing
sentences, or `none` for pure internal chores) while full context is fresh.
`scripts/draft_release_notes.py` projects those sections over `<last_tag>..HEAD`
into the next release draft so release-note prose stays out of
`tasks/WORKBOARD.md`.

## Notes

- Use the [PM-engineering cycle runbook](../docs/pm-engineering-cycle.md)
  for a scheduled or manual cycle.
- Keep `tasks/WORKBOARD.md` as the operational board.
- Use this file as the canonical vocabulary reference for task-file `keywords:`.
