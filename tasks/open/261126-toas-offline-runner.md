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

Status: INCEPTION — claimed 2026-11-27 for requirements elaboration. Block
predicate, outbound payload, and resume mechanism now have a concrete,
code-grounded shape (see Investigation Findings and Transformations); a
first implementation slice is scoped. Ready to leave inception pending
owner sign-off on the permission-gate-first sequence.

Claimed for requirements elaboration on 2026-11-27: investigate the
session/step model and notification surface, then convert the three
inception unknowns (block predicate, resume model, channel) into named
designs with a first slice.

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
- `toas step` is single-layer by design ("The system is not a hidden loop" —
  CLAUDE.md): it accepts transcript state, synchronizes it into history, and
  resolves one layer of consequence. Today the operator *is* the loop by
  re-invoking `step`. An offline runner is therefore a new driver that
  re-enters `step` on the run's behalf, not a new execution engine.
- `events.jsonl` is canonical, append-only, and fully replayable: `toas
  rebuild` / `toas transcript [head_id]` reconstruct run state from a head.
  Run state is already durable; an idle run is reconstructable, not held in
  memory. (See Investigation Findings.)
- A detached process surface already exists: `src/toas/daemon/` plus
  `TOAS_RPC_MODE` routing. "A runner that does not require a live editor" has
  a home — it is a daemon-hosted driver, not a greenfield process model.
- Permission gating is already typed: `ExecutableGrantDecision(allowed:
  bool, source, prefix, matcher_index)` with a default-deny policy
  (`ExecutableGrantPolicy.default = False`). A default-denied capability is a
  concrete, already-structured "needs the human" signal the model cannot
  resolve itself.

Assumptions:
- "Message the user" starts as a single channel; the exact transport
  (e-mail vs. push vs. IM) is a later decision, not part of inception. The
  first slice uses a local sink (stdout/file) so the record+resume loop is
  provable without wiring real transport.
- The 261127 continue-on-error behavior composes with this: self-correctable
  errors stay inside the loop (a failure payload fed back to the model next
  turn); only true blocks reach the user. The two are complementary halves
  of the same unattended-run story and must not double-handle the same event.

Unknowns (narrowed):
- Resolved shape, open parameters: the block predicate, resume path, and
  channel now have named designs (Transformations). What remains open is
  tuning, not existence — which capability classes count as blocks beyond
  permission denial, and the idle/expiry policy for an unanswered block.
- Latency/idle semantics: how long a run may idle awaiting a reply and what
  happens on no-reply (expire-and-abandon vs. park-and-notify). Deferred to
  the second slice; the durable-replay model means an idle costs only a
  stored block record, so long idles are cheap and not a blocker to the
  first slice.

## Investigation Findings (2026-11-27)

Grounded in `src/toas/` at `234512ff`:

1. **Where a "paused awaiting user" state slots in — as a durable record,
   not sidecar state.** History already distinguishes message events, control
   records (`jump` / `head` / `anchor`), tool records (`tool_request` /
   `tool_result`), and `llm_call` records (success *or* explicit-error
   payloads). A block is a new *control record* kind in this family:
   `block` (what stopped the run + the decision shape) and a resolving
   `block_resolution` (the user's answer, recorded as a user-intent input at
   the frontier). This honors "prefer new durable records over sidecar
   state" and keeps the run resumable from history alone.
2. **Resume is replay, not checkpoint.** Because `events.jsonl` is canonical
   and `rebuild`/`transcript` already reconstruct from a head, a paused run
   does not need an in-memory checkpoint to survive an arbitrary idle. The
   runner idles by simply *not* re-entering `step` while an unresolved
   `block` record is at the head; it resumes when a `block_resolution` for
   that block lands, re-entering `step` from that head. This retires the
   task's stated "resume is the hard part / state-management problem" risk.
3. **The block message is a projection of the block record,** the same way
   `RESULT` blocks are projected output rather than durable message events.
   The outbound notification serializes the `block` record's decision packet;
   no sidecar message store is needed.
4. **Reusable detached surface:** `src/toas/daemon/` (`server_lifecycle.py`,
   `process_control.py`, `facade_*`) already keeps a run alive off the
   terminal under RPC. No standalone outbound-notification surface exists yet
   — the channel is genuinely new — but the host/keep-alive half is not.

## Models / Forecasts / Risks

- Risk (still live): over- or under-scoping "block." Mitigation: start with
  the single sharpest, already-typed instance — a default-denied permission
  gate — and only widen the predicate when a concrete second class appears.
  261127 owns the "recoverable error stays in-loop" half, so the boundary is
  "does the model get to see and renegotiate it?" If yes, it is not a block.
- Risk (retired by Investigation Finding 2): "resume is the hard part /
  state-management problem." Durable replayable history makes an idle run
  cost only a stored `block` record; resume is re-entering `step` from the
  block head, not re-attaching live process state.
- Risk (new): double-handling. A failure that 261127 would feed back to the
  model must not also fire a block notification. The two paths need one
  shared classification point so an event is either model-visible-recoverable
  *or* human-block, never both.
- Risk (new): a block fired into a dead channel strands the run silently
  (the under-scoping failure mode the Gap Analysis named). The first slice's
  local sink keeps the block visible even before real transport exists.

## Transformations

The three inception unknowns now have named designs.

1. **Block predicate** — *a run blocks when the next layer of consequence
   cannot be resolved from durable state plus a model turn alone, because it
   requires an authority or input the model does not possess.* This is the
   exact complement of 261127's recoverable error (which the model *can*
   renegotiate next turn). Instances, in intended implementation order:
   - **permission gate** — `ExecutableGrantDecision(allowed=False)` under a
     default-deny policy (the first slice);
   - **explicit decision request** — the model emits a decision/ambiguity
     record rather than a tool_request (later);
   - **hard stop** — unrecoverable fault or a safety cutoff (repeated
     identical failure, budget/cap exhaustion). Note: 261127 explicitly
     deferred loop detection and retry cutoff; the hard-stop predicate is
     where that deferred safety floor lands, so this is a real seam, not a
     duplicate of 261127.

2. **Resume mechanism** — replay from history. A `block` control record at
   the head pauses the runner (it declines to re-enter `step`); a
   `block_resolution` record for that block, carrying the user's answer as a
   frontier user-intent input, un-pauses it and the runner re-enters `step`
   from that head. No checkpoint, no sidecar, survives arbitrary idle.

3. **Outbound channel + payload** — transport-abstract, single channel to
   start. The block message is a projection of the `block` record: a minimal
   decision packet of { run/head id, block kind, the exact gated thing (e.g.
   the denied argv, or the ambiguity question), transcript tail for context,
   and the response shape that will unblock (allow/deny, pick-one, or
   free-text that becomes a user message event) }. First slice writes this to
   a local sink (stdout/file); real e-mail/push/IM is layered on once the
   record+resume loop is proven.

### First implementation slice (to leave inception)

Narrowest end-to-end: **permission-gate block, local sink, replay resume.**
- In a non-interactive run, hitting a default-denied executable writes a
  `block` record (kind=permission, denied argv, head) and stops the run
  cleanly instead of failing it.
- The block is projected to a local sink as the decision packet above.
- `toas resume <head>` (or an appended `block_resolution` record) supplying
  allow/deny re-enters `step` from the block head.
- Explicitly out of this slice: real transport, non-permission block kinds,
  idle/expiry policy. Those are named follow-ons once the loop is proven.

This slice names a block predicate, a channel + payload, and a concrete
resume mechanism — the three inception exit criteria below.

## Evidence

Inception exit criteria (not completion criteria), with status:
- [x] A named block predicate distinct from recoverable error — defined in
  Transformations §1, anchored on `ExecutableGrantDecision(allowed=False)`.
- [x] A chosen outbound channel and a draft message payload — Transformations
  §3: transport-abstract projection of the `block` record to a local sink
  first; decision-packet payload drafted.
- [x] A concrete resume mechanism with a first implementation slice scoped —
  Transformations §2 (replay-from-head) and the first-slice box.

All three met; task is ready to leave inception on owner sign-off of the
permission-gate-first sequence.

## Decisions

- 2026-11-27 (PM triage): filed as inception. Distinct from and composes
  with `261127-continue-on-error-in-multistep-offline`; that note's Related
  line already pointed at this handle, which did not exist on disk until
  now.
- 2026-11-27 (requirements elaboration, claimed): block predicate =
  "cannot be resolved from durable state + a model turn alone." Resume =
  replay from a `block`/`block_resolution` control-record pair, not a
  checkpoint (retires the state-management risk). Channel = projection of the
  `block` record, transport-abstract. First slice = permission-gate block +
  local sink + `toas resume <head>`. The step model and durable history were
  read directly to ground these (Investigation Findings).

## Open Fronts

- Promotion decision: owner sign-off to leave inception and open the
  first-slice follow-on (permission-gate block + resume).
- Shared classification point so a single event is either 261127-recoverable
  or a human block, never both (new-risk mitigation).
- Second-slice unknowns: non-permission block kinds; idle/expiry policy on an
  unanswered block; real transport selection.

## Next Actions

- Get owner sign-off on the permission-gate-first sequence; if accepted,
  leave inception and open a gap-closing follow-on for the first slice
  (`block` record schema + stop-clean + local-sink projection + `toas
  resume`), with this task as its `Parent:` (requirements-parent pattern).
- Specify the `block` / `block_resolution` record schemas against
  `graph.py`'s existing control-record writers before any runtime change.
- Define the one shared classification point where an event is routed to
  261127 (model-visible) vs. this task (human block).

## Sources

- `Journal/inbox.md#2026-11-26` — "TOAS offline runner"
