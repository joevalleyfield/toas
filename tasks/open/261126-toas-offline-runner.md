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
predicate, outbound payload, resume mechanism, and the runner-driver
architecture now have a concrete, code-grounded shape (see Investigation
Findings and Transformations); a first implementation slice is scoped around
a new `runtime/offline_runner.py` loop over the existing detached async-step
primitive, with no daemon/worker changes on the happy path. Ready to leave
inception pending owner sign-off on the permission-gate-first sequence.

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
5. **The block predicate is already mechanical in the code: the authority
   boundary.** `tools.py:_authorize_resolved_runtime` raises `RuntimeError`
   on a denied grant *only* when `_EXECUTION_AUTHORITY == "assistant"`
   (`tools.py:289-293`). The model cannot clear this itself — widening a
   grant is an operator action (`/config set shell.allowed …`,
   `step.py:209`). So the predicate is not a heuristic: **a block is a
   stop-cause whose resolution lives behind operator authority, not model
   authority.** The `_EXECUTION_AUTHORITY` check is literally that boundary.
6. **Classification is a three-layer ladder, not one switch** — so this task
   and 261127 do not contend for one seam, and a shared "is-it-recoverable"
   predicate is unnecessary:
   - **Layer 1 — transport-transient.** `step_generation_runtime.py:275`
     already classifies LLM-call failures `transient` vs `permanent` and
     auto-retries transient ones below the turn (`plan.attempts`,
     `retry_delay_s`). Not model-visible, already exists.
   - **Layer 2 — model-recoverable (261127's lane).** A `permanent`
     generation failure or a `tool_result` error the model can see and
     renegotiate next turn. Model-visible, stays in-loop.
   - **Layer 3 — human-block (this task).** A stop-cause behind operator
     authority (the denied grant) that no model turn can clear. Escalates
     here only because Layers 1–2 cannot own it.
   An event descends the ladder; it never belongs to two layers. The
   earlier "one shared classification point" framing is superseded by this
   ladder — the only new code is the Layer-3 escalation, caught where the
   denial is raised today.
7. **The detached single-step primitive already exists; only the driver
   loop is missing.** `runtime/async_step_runtime_worker.py` already runs a
   step *off the terminal* as a subprocess and finalizes it to a durable
   run-status lifecycle `running → succeeded | failed | cancelled`
   (`wait_for_process`, `finalize_terminal_state`), with a watch/stream/cancel
   API (`async_activity_store_api`) and cooperative cancel wired into the LLM
   stream (`_RunCancelledBrokenPipe`). The daemon
   (`server_lifecycle.serve_one`) is a one-request-at-a-time RPC *transport*
   adapter — it serves incoming `step`/`status` calls; it does **not** drive
   steps. So "a runner that does not require a live editor" is ~80% present:
   what is missing is a loop that re-enters `start_async_step` after each
   `succeeded` run until the frontier stops or blocks. Terminal status today
   is exit-code-driven (`code == 0 → succeeded`, else `failed`;
   `async_step_runtime_worker.py:255-260`), so a `blocked` outcome is cleanest
   as a *history read* by the driver (the step writes the `block` record
   before exiting; the driver inspects the frontier after each run) rather
   than a new exit code — leaving the proven worker untouched.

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
- Risk (new, reframed): double-handling. A failure 261127 feeds back to the
  model must not also fire a block. Resolved by the three-layer ladder
  (Investigation Finding 6): transport-transient (exists) → model-recoverable
  (261127) → human-block (this task). An event escalates to Layer 3 only when
  the layer above cannot own it, so no shared switch is needed — only a
  Layer-3 escalation at the authority boundary where the denial is raised
  today (`tools.py:290`). The residual risk is keeping the ladder's boundaries
  crisp as new block kinds (ambiguity, hard-stop) are added.
- Risk (new): a block fired into a dead channel strands the run silently
  (the under-scoping failure mode the Gap Analysis named). The first slice's
  local sink keeps the block visible even before real transport exists.

## Transformations

The three inception unknowns now have named designs.

1. **Block predicate** — *a block is a stop-cause whose resolution lives
   behind operator authority, not model authority.* Mechanically grounded:
   the model cannot clear it from durable state plus its own turn because the
   resolution is an operator act (grant a capability, answer an ambiguity,
   lift a stop). This is Layer 3 of the classification ladder (Investigation
   Finding 6) and the exact complement of 261127's Layer 2. Instances, in
   intended implementation order:
   - **permission gate** — the denied grant that `tools.py:290` raises today
     under `_EXECUTION_AUTHORITY == "assistant"`. The model cannot widen its
     own grant; the operator can (`/config set shell.allowed …`). First slice.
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

4. **Runner driver** — a new, thin multi-step loop over the existing
   detached single-step primitive. It is neither daemon code (transport) nor
   worker code (single step); per the ownership map it is a runtime/operator
   concern, e.g. `runtime/offline_runner.py`, driving
   `async_step_runtime_worker` by repeated `start_async_step`:

   ```
   head = starting_head
   while True:
       run = start_async_step(head)        # existing detached primitive
       await terminal(run)                 # existing run-status lifecycle
       frontier = read_head(events.jsonl)  # durable history, not run state
       if frontier is a `block` record:    # Layer 3 — human needed
           project_block(frontier); return # stop; idle lives in history
       if run.status == "failed":          # Layer 2 — hand to 261127 policy
           continue_or_stop_per_policy(); ...
       if frontier is a natural stop:       # no new intent to resolve
           return
       head = frontier                      # advance; loop
   ```

   Design decisions this settles:
   - **`blocked` is terminal for the async *run*, non-terminal for the
     logical *offline run*.** The worker process exits; the `run` record
     carries `status=blocked`; resume spawns a *fresh* `start_async_step`
     from the block head. This preserves the durability win (an idle costs
     only a stored record, no resident process per idle run) and avoids
     teaching the worker a new suspended state.
   - **No change to the proven worker.** The driver determines "blocked" by
     reading the frontier after a run finalizes, not by a new worker status
     or exit code. The one worker-adjacent follow-on (optional) is a reserved
     exit code purely as an optimization, not a correctness requirement.
   - **Daemon role stays transport.** The daemon only needs to route a new
     `resume` RPC (and may host the driver as a long-lived process if a
     resident runner is wanted); the loop semantics live in runtime.
   - **Resume is driver re-entry, not re-attach.** Because the loop reads the
     head from history, resume can be a brand-new driver process; it does not
     reconnect to the original. A resident driver is an optimization, not a
     requirement.

   Open design question for the slice: natural-stop detection ("the frontier
   has no unresolved intent") — reuse the frontier/intent resolution the
   interactive step already computes (`runtime/frontier_resolution.py`,
   `intent_arbitration_edges.py`) rather than inventing a stop signal.

### Record schema sketch (grounded in `graph.py`)

Control records in `graph.py` share `{"kind": …, "payload": {…}}`, appended
via `append_nodes` without allocating message-event IDs (e.g.
`write_run_record` → `{"kind": "run", "payload": {"run_id", "status",
"workdir", "detail"}}`). The `append_state_step_records` allow-list
(`graph.py:1020`) constrains *state-step* kinds only; top-level control
writers append freely, so new kinds are low-friction and follow the same
shape. Proposed pair:

- `write_block_record(path, *, run_id, head_id, kind, decision, context)` →
  `{"kind": "block", "payload": {"run_id", "head_id", "block_kind"
  ("permission"|…), "decision": {the gated thing, e.g. denied runtime argv +
  grant source}, "response_shape" ("allow_deny"|"pick_one"|"free_text"),
  "context": transcript tail}}`. A companion `run` record moves to
  `status="blocked"` so run state is self-describing.
- `write_block_resolution_record(path, *, run_id, block_id, answer)` →
  `{"kind": "block_resolution", "related_to": <block record>, "payload":
  {"run_id", "answer"}}`. For `permission`, `answer=allow` applies the same
  effect as the operator's `/config set shell.allowed …` before re-entry.

Resume reads cleanly from history: the runner re-enters `step` iff the head
run status is `blocked` *and* a matching `block_resolution` exists;
otherwise it idles. No sidecar; survives arbitrary idle.

### First implementation slice (to leave inception)

Narrowest end-to-end: **permission-gate block, local sink, replay resume,
driven by a thin loop over the existing async-step primitive.**
- A new `runtime/offline_runner.py` loops `start_async_step` from the head,
  reading the frontier after each run (driver design §4). No daemon or worker
  changes for the happy path.
- In a non-interactive run, hitting a default-denied executable
  (`tools.py:290`, `_EXECUTION_AUTHORITY == "assistant"`) writes a `block`
  record (kind=permission, denied argv, head); the driver sees it on the
  frontier read and stops re-entering instead of looping on a `failed` run.
- The block is projected to a local sink as the decision packet above.
- `toas resume <head>` (or an appended `block_resolution` record) supplying
  allow/deny re-enters the driver loop from the block head (a fresh process is
  fine — state is read from history).
- Explicitly out of this slice: real transport, non-permission block kinds,
  idle/expiry policy, a resident driver, and the optional reserved-exit-code
  optimization. Those are named follow-ons once the loop is proven.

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
- 2026-11-27 (deeper elaboration, same claim): sharpened the predicate to the
  **authority boundary** — a block is a stop-cause behind operator authority,
  mechanically the `_EXECUTION_AUTHORITY == "assistant"` denial at
  `tools.py:290`. Classification is a **three-layer ladder** (transient /
  model-recoverable / human-block), which supersedes the earlier "one shared
  classification point" and cleanly divides this task from 261127. Drafted a
  `block` / `block_resolution` record-schema pair against `graph.py`'s
  existing control-record writers.
- 2026-11-27 (runner-driver elaboration, same claim): the detached
  single-step primitive already exists (`async_step_runtime_worker`,
  run-status lifecycle, watch/cancel); the daemon is transport only. The
  **runner is a thin new driver loop** (`runtime/offline_runner.py`) over
  that primitive, not daemon or worker code. `blocked` is terminal for the
  async run but non-terminal for the offline run — resume spawns a fresh
  `start_async_step` from the block head, so no resident process and no new
  worker status are required. The driver reads the frontier from history to
  detect a block, leaving the proven worker untouched.

## Open Fronts

- Promotion decision: owner sign-off to leave inception and open the
  first-slice follow-on (permission-gate block + resume).
- Ladder-boundary upkeep: keep the transient / model-recoverable /
  human-block layers crisp as new block kinds (ambiguity, hard-stop) land
  (supersedes the earlier "shared classification point" front).
- Second-slice unknowns: non-permission block kinds; idle/expiry policy on an
  unanswered block; real transport selection.
- Record-kind registration: confirm no global node-kind validation gate
  rejects `block` / `block_resolution` (state-step allow-list at
  `graph.py:1020` is scoped to state-step kinds only; top-level writers
  append freely — low risk, worth a grep before coding).
- Natural-stop detection for the driver loop: whether to reuse the existing
  frontier/intent resolution (`frontier_resolution.py`,
  `intent_arbitration_edges.py`) as the "no unresolved intent → stop" signal,
  or define a runner-specific stop. Prefer reuse.
- `failed`-run policy inside the loop: on a Layer-2 `failed` async run, does
  the driver re-enter (let the model see the error, 261127) or stop? This is
  the 261126/261127 contract made operational and should be settled jointly.

## Next Actions

- Get owner sign-off on the permission-gate-first sequence; if accepted,
  leave inception and open a gap-closing follow-on for the first slice
  (`block` record schema + stop-clean + local-sink projection + `toas
  resume`), with this task as its `Parent:` (requirements-parent pattern).
- Scope the first-slice follow-on around `runtime/offline_runner.py`: the
  driver loop over `start_async_step`, the frontier-read block detection, and
  `toas resume <head>`. Daemon/worker stay unchanged on the happy path.
- Firm up the `block` / `block_resolution` record schemas (sketched in
  Transformations) into writer signatures matching `write_run_record` style,
  and grep for any node-kind validation gate before coding.
- With 261127's owner, confirm the three-layer ladder boundary (Layer 2 vs
  Layer 3) so the `permanent`-error path and the authority-denial path do not
  overlap. This replaces the earlier "define one shared classification point."

## Sources

- `Journal/inbox.md#2026-11-26` — "TOAS offline runner"
