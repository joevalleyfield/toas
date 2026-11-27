Filed as: 261126-toas-offline-runner
FKA:
AKA: offline runner; non-interactive runner; block-and-message runner; background TOAS run
Legacy index:

keywords: runtime, transport, tooling, config, inception, research, policy, ipc

Related: `261127-continue-on-error-in-multistep-offline` (adjacent: error propagation within a run; this is block-and-resume across the user boundary); `261010-rolling-tool-failure-memory`

# Non-interactive (offline) TOAS runner with user block-and-resume

One-line intent: TOAS needs an offline runner that runs without a
human at the keyboard, messages the user when it blocks, and resumes when
a response arrives — so work can make progress unattended and only surface
genuine decision points.

## Current Reality

TOAS operates as an interactive, editor/CLI-driven session. When the agent
hits a decision point it waits on the operator in the same live session.
There is no runner mode that detaches from the terminal, keeps a run
alive, notifies the user out-of-band on a block, and re-attaches on reply.

The 2026-11-27 "continue on error" task
(`261127-continue-on-error-in-multistep-offline`) covers a narrower, related
behavior: passing an error straight back to the model in the next turn so it
self-corrects, rather than staging a retry for the user. That task does not
address the out-of-band notification / resume-on-reply loop this task is
about.

## Desired Reality

A TOAS run can start in a non-interactive, non-editor mode. While it runs
unattended, when it reaches a block it needs a human on (a real decision,
a permission gate, or a hard stop — not a self-correctable error, which the
261127 task handles), it sends the user a message (e-mail or equivalent)
describing the block and the decision needed, then idles. When the user
responds, the run resumes from the block and continues.

## Gap Analysis

- A runner mode that does not require a live editor/terminal session.
- A definition of "block" distinct from "recoverable error": what actually
  stops the run and requires the human.
- An outbound channel for the block message (e-mail or message) and the
  minimal payload (what to show the user so they can decide quickly).
- A resume mechanism: how the user's response is captured and fed back into
  the paused run, and how the run knows to continue.
- State that survives the idle (the run must be resumable, not restartable).

## Known Facts / Assumptions / Unknowns

Facts:
- The source explicitly wants out-of-band notification ("send an e-mail or
  message the user") and proceed-on-response semantics.

Assumptions:
- "Message the user" starts as a single channel; the exact transport
  (e-mail vs. push vs. IM) is a later decision, not part of inception.
- The 261127 continue-on-error behavior composes with this: self-correctable
  errors stay inside the loop; only true blocks reach the user.

Unknowns:
- What the minimal "block" predicate is (permission, ambiguity, hard fail).
- How a paused run persists and resumes (checkpoint vs. session replay).
- Latency/idle semantics and how long a run may idle awaiting a reply.

## Investigations

- Read how TOAS currently models a turn/session to see where a "paused
  awaiting user" state could slot in.
- Check whether any existing transport or notification surface exists to
  reuse for the outbound block message.

## Models / Forecasts / Risks

- Risk: over- or under-scoping "block." Too broad and the user is pinged on
  every recoverable error; too narrow and the run dead-ends silently.
- Risk: resume semantics are the hard part — a run that must survive an
  arbitrary idle and re-attach cleanly is a state-management problem, not
  just a notification problem.

## Transformations

(None yet — inception. Leave inception once the block predicate and the
resume mechanism have a concrete shape and a next implementation slice.)

## Evidence

Inception exit criteria (not completion criteria):
- A named block predicate distinct from recoverable error.
- A chosen outbound channel and a draft message payload.
- A concrete resume mechanism with a first implementation slice scoped.

## Decisions

- 2026-11-27 (PM triage): filed as inception. Distinct from and composes
  with `261127-continue-on-error-in-multistep-offline`; that note's Related
  line already pointed at this handle, which did not exist on disk until
  now.

## Open Fronts

- Block predicate definition.
- Outbound channel selection and message payload.
- Pause/resume state model.

## Next Actions

- Investigate the current session/turn model for a "paused awaiting user"
  state and any reusable outbound-notification surface.
- Draft the block predicate (what stops a run and requires the human).
- When those two are concrete, scope the first implementation slice and
  leave inception.

## Sources

- `Journal/inbox.md#2026-11-26` — "TOAS offline runner"
