Filed as: 261126-toas-offline-runner
FKA:
AKA: offline runner; non-interactive runner; block-and-message runner; background TOAS run
Legacy index:

keywords: runtime, transport, tooling, config, active, research, policy, ipc

Related: `261127-continue-on-error-in-multistep-offline` (adjacent: error propagation within a run; this is block-and-resume across the user boundary); `261010-rolling-tool-failure-memory`

# Non-interactive (offline) TOAS runner with user block-and-resume

One-line intent: TOAS needs an offline runner that runs without a
human at the keyboard, messages the user when it blocks, and resumes when
a response arrives — so work can make progress unattended and only surface
genuine decision points.

Status: active. Refine the existing bounded `n`-step loop into a
rule-driven offline mode. The first [command-error feedback slice](261127-continue-on-error-in-multistep-offline.md#single-command-slice)
is available through `toas step N --offline`. The
[command-decision task](261128-pause-for-command-decision.md) owns the
separate operator handoff when a rule requires input.

The runner adopts step consequences into the working transcript before
advancing or waiting. A delivered reply enters the transcript before the
next ordinary step interprets it. The journal records the consequences
of stepping. Initially, assistant prose with no callable action remains
quiescent.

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
continue-on-error task handles), it sends the user a message (e-mail or equivalent)
describing the block and the decision needed, then idles. When the user
responds, the run resumes from the block and continues.

## Gap Analysis

- A runner mode that does not require a live editor/terminal session.
- A definition of "block" distinct from "recoverable error": what actually
  stops the run and requires the human.
- Its complement: suppression of **interactive-only stops** — the points
  that stop the run because an operator is assumed present (deferential
  quiescence, default single-turn, error-halt, deference prompts, SystemExit
  give-up, short timeouts). See the Premature Acquiescence catalogue; this is
  the larger half of the work.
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
- The continue-on-error behavior composes with this: self-correctable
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
   and continue-on-error do not contend for one seam, and a shared "is-it-recoverable"
   predicate is unnecessary:
   - **Layer 1 — transport-transient.** `step_generation_runtime.py:275`
     already classifies LLM-call failures `transient` vs `permanent` and
     auto-retries transient ones below the turn (`plan.attempts`,
     `retry_delay_s`). Not model-visible, already exists.
   - **Layer 2 — model-recoverable (continue-on-error's lane).** A `permanent`
     generation failure or a `tool_result` error the model can see and
     renegotiate next turn. Model-visible, stays in-loop.
   - **Layer 3 — human-block (this task).** A stop-cause behind operator
     authority (the denied grant) that no model turn can clear. Escalates
     here only because Layers 1–2 cannot own it.
   An event descends the ladder; it never belongs to two layers. The
   earlier "one shared classification point" framing is superseded by this
   ladder — the only new code is the Layer-3 escalation, caught where the
   denial is raised today.
7. **The multi-step driver loop ALSO already exists — as
   `operator_api.step_bounded`.** (Correcting an earlier draft of this
   finding that said the loop was missing.) `vim`'s `<leader>s` maps a count:
   `4\s` → `ToasStep(4)` → `max_turns=4` (`vim/plugin/toas.vim:740`) →
   `run_operator_step_bounded` vs `step_once` for count≤1 (`cli.py:241`).
   `step_bounded` (`operator_api.py:258`) is documented as "run up to
   max_turns operator steps sequentially until quiescence, turn limit, or
   error": it loops `step_once`, threads the transcript forward, honors an
   `is_cancelled` callback, and returns a `StepOutcome` with a `stop_reason`
   taxonomy — `quiescent` (nothing left to resolve), `turn_limit`, `error`,
   `interrupted`. So the sequential loop, the natural-stop signal
   (`quiescent`), and cooperative cancel are all already here. The earlier
   plan to write a new loop over `start_async_step` was redundant with this.
8. **The detached wrapper is the async-step worker.**
   `runtime/async_step_runtime_worker.py` runs a step *off the terminal* as a
   subprocess with a durable run-status lifecycle (`running → succeeded |
   failed | cancelled`, `finalize_terminal_state`) plus watch/stream/cancel
   (`async_activity_store_api`). The daemon (`server_lifecycle.serve_one`) is
   a one-request-at-a-time RPC *transport* adapter; it does not drive steps.
   Detached execution + the multi-step loop both exist; the offline runner is
   the composition plus a block/resume boundary on top.
9. **The real gap is a stop_reason, not a loop.** Today a permission denial
   surfaces inside `step_bounded` as `stop_reason="error"` (the `RuntimeError`
   from `tools.py:290` → `not completed`/`error`), indistinguishable from a
   Layer-2 model-recoverable failure. The runner's genuine new seam is to
   **split that `error` stop into a new `stop_reason="blocked"` (Layer 3,
   authority boundary) vs. `error`/continue (Layer 2, continue-on-error)** — and a thin
   outer wrapper that, on `blocked`, notifies and idles, then re-invokes
   `step_bounded` from the new head on resolution. Much narrower than a new
   driver.

## Models / Forecasts / Risks

- Risk (still live, now bounded): over- or under-scoping "block." The
  Premature Acquiescence catalogue reframes this: the failure is not only
  pinging too often but equally the run acquiescing *silently* on any of
  S1-S6. Mitigation: escalate only the sharpest already-typed instance (the
  permission gate); treat S1-S6 as non-blocks to suppress, not blocks to
  notify. continue-on-error owns "recoverable error stays in-loop," so the boundary is
  "does the model get to see and renegotiate it?" If yes, not a block.
- Risk (new): the deep acquiescence sources (S1 deferential quiescence, S4
  deference prompts) need *judgment* — distinguishing "done" from "stopped to
  ask" from "stopped out of caution." Getting this wrong either loops
  forever on a finished task or stalls on a cautious pause. This, not the
  permission gate, is the task's real difficulty.
- Risk (retired by Investigation Finding 2): "resume is the hard part /
  state-management problem." Durable replayable history makes an idle run
  cost only a stored `block` record; resume is re-entering `step` from the
  block head, not re-attaching live process state.
- Risk (new, reframed): double-handling. A failure continue-on-error feeds back to the
  model must not also fire a block. Resolved by the three-layer ladder
  (Investigation Finding 6): transport-transient (exists) → model-recoverable
  (continue-on-error) → human-block (this task). An event escalates to Layer 3 only when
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
   Finding 6) and the exact complement of continue-on-error's Layer 2. Instances, in
   intended implementation order:
   - **permission gate** — the denied grant that `tools.py:290` raises today
     under `_EXECUTION_AUTHORITY == "assistant"`. The model cannot widen its
     own grant; the operator can (`/config set shell.allowed …`). First slice.
   - **explicit decision request** — the model emits a decision/ambiguity
     record rather than a tool_request (later);
   - **hard stop** — unrecoverable fault or a safety cutoff (repeated
     identical failure, budget/cap exhaustion). Note: continue-on-error explicitly
     deferred loop detection and retry cutoff; the hard-stop predicate is
     where that deferred safety floor lands, so this is a real seam, not a
     duplicate of continue-on-error.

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

4. **Runner driver** — NOT a new loop. The sequential loop is
   `operator_api.step_bounded` (Investigation Finding 7); the detached wrapper
   is the async-step worker (Finding 8). The offline runner is three narrow
   additions on top of them, in order:

   a. **A `blocked` stop_reason in `step_bounded`.** Today the loop's
      `stop_reason` is one of `quiescent | turn_limit | error | interrupted`
      (`operator_api.py:373-402`). Add `blocked`: when a `step_once` stops at
      the authority boundary (the `tools.py:290` denial under assistant
      authority), the loop returns `stop_reason="blocked"` plus the block
      detail instead of folding it into `error`. This is the one semantic
      change, and it lands exactly where Layer-2/Layer-3 already diverge.

   b. **A block/resume wrapper around `step_bounded`.** A thin runtime piece
      (e.g. `runtime/offline_runner.py`) calls `step_bounded(max_turns=…)`;
      on `stop_reason="blocked"` it writes the `block` record, projects the
      decision packet to the channel, and idles; on `quiescent`/`turn_limit`
      it finishes; on `error` it defers to the continue-on-error policy. On a `block_resolution` it re-invokes `step_bounded` from the
      new head. Resume is a plain re-invocation — the transcript/head come
      from durable history, so a fresh process works; no re-attach.

   c. **Detached hosting (optional for the first slice).** `step_bounded`
      already runs under the async-step worker for the `4\s` async path, so
      "unattended, off the terminal" is reused, not built. The daemon stays a
      transport adapter; it only needs to route a `resume` RPC. A resident
      runner is an optimization, not a requirement.

   Design decisions this settles:
   - **Natural-stop is already defined:** `stop_reason="quiescent"` is the
     "nothing left to resolve" signal. No need to reinvent it from
     `frontier_resolution.py` — the earlier open question is closed.
   - **`is_cancelled` is the precedent for external control.** The loop
     already accepts a cooperative callback each turn; a block/resume check
     slots in the same way rather than needing new plumbing.
   - **Block state lives in history, not the loop.** The `block` record and
     `run status=blocked` make an idle cost only a stored record; the loop
     process may exit between block and resume.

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
  {"run_id", "answer"}}`. For `permission`, bind `answer=allow` to the
  exact blocked operation for a single attempt. Keep the workspace checks
  and leave configured grants unchanged.

The [command decision implementation](261128-pause-for-command-decision.md)
records denial evidence before publication. Its replay probe stepped the
unchanged assistant frontier. The next comparison adopts the denial and
the reply into the working transcript before calling ordinary step.

### Historical proposal

The proposal below preserves the original design exploration. The current
transcript handoff and sequencing are described in Next Actions.

Narrowest end-to-end: **permission-gate block as a new `step_bounded`
stop_reason, local sink, replay resume.** Builds on the existing multi-step
loop; no new loop.
- Split the authority-boundary denial (`tools.py:290`,
  `_EXECUTION_AUTHORITY == "assistant"`) out of `step_bounded`'s `error` stop
  into a new `stop_reason="blocked"` carrying the block detail (driver §4a).
- A thin `runtime/offline_runner.py` calls `step_bounded`; on `blocked` it
  writes the `block` record (kind=permission, denied argv, head) and projects
  the decision packet to a local sink; on `quiescent`/`turn_limit` it
  finishes (§4b).
- `toas resume <head>` (or an appended `block_resolution`) supplying
  allow/deny re-invokes `step_bounded` from the block head (a fresh process is
  fine — transcript and head come from durable history).
- Explicitly out of this slice: real transport, non-permission block kinds,
  idle/expiry policy, a resident/daemon-hosted runner, and the `error`-vs-
  continue (continue-on-error) loop policy. Those are named follow-ons once the stop is
  proven.

This slice names a block predicate, a channel + payload, and a concrete
resume mechanism — the three inception exit criteria below.

## Premature Acquiescence (interactive-only stops)

The block predicate above answers "what *should* reach the human." Its
necessary complement is "what stops the run interactively but must **not**
silently stop it unattended." Interactive TOAS is tuned for a present
operator who supplies three things for free: **forward motion** (re-pressing
`\s`, answering a question), **cheap retries** (re-running after a blip), and
**judgment** (reading prose and deciding next). Remove the operator and each
of these turns into premature acquiescence — the run stalls, dies, or pings
the user on something it should have handled. The runner is defined as much
by what it *suppresses* here as by what it escalates.

Sources found in the code (`234512ff`), each sensible with an operator
hovering, a bother or a failure otherwise:

| # | Source (code) | Interactive rationale | Unattended failure | Runner disposition |
| --- | --- | --- | --- | --- |
| S1 | **Deferential quiescence** — `quiescent = not has_callable` (`cli_session_commands.py:366`): the loop stops whenever the model emits prose instead of a tool call. | Operator reads the prose and types the next intent. | Conflates three cases: task-complete, model-asking-a-question, and model-stopping-out-of-caution — all look identical. | Classify the quiescence: complete → stop; cautious-defer → re-prompt "no operator present, proceed / state assumptions"; genuine question needing authority/info only the human holds → **block**. This is the hard one. |
| S2 | **Default `max_turns = 1`** (`cli_session_commands.py:203`, `else (extracted_count or 1)`). | A hovering operator drives the loop by hand with a count. | Bare run does one turn and acquiesces. | Offline profile defaults to an open bound (run until quiescent-complete or block), not 1. |
| S3 | **Error-stop halts the whole bounded loop** on a brittle `[ERROR]`/`error:` string scan or any non-completed step (`cli_session_commands.py:350-384`; `step_bounded` error branch). | Operator sees the error and retries or fixes. | One stringy error ends the entire run. | Route to continue-on-error (feed the error back to the model) rather than stop; replace the string-scan detector. |
| S4 | **Prompt-induced deference** — start/role prompts instruct the model to withhold motion: `blank-page_v1` ("clarify what you need from me… one concrete step at a time"), `spec-first_v1` / `requirements-interrogator_v1` ("Do not propose solutions yet… until fully specified"), `conversation-synthesis-execution_v1` ("answer directly when execution would be premature"). | Right posture when a human is co-driving. | The model stops to ask / defers by design → S1 quiescent stop. | An offline-mode prompt posture that neutralizes deference: "unattended; make the most reasonable assumption and record it; do not stop to ask; escalate only true authority blocks." |
| S5 | **Generation give-up** after a permanent error or exhausted attempts. | The CLI reports the error and the journal records failed `llm_call` attempts. | The bounded decision runner adopts completed results before reporting the model error. | Verified in [terminal generation failure](#terminal-generation-failure). |
| S6 | **Assistant shell timeout** — `shell.assistant_timeout_s` defaults to 5 seconds in both modes. Model requests have their own transport timeout. | Short shell commands return promptly or yield a retry. | Offline shell work can use a workspace timeout or an explicit per-operation override. | See [offline timeout probe](#offline-timeout-probe). A different offline default needs evidence from an operator workload. |

Principle: **the runner supplies the forward motion, retries, and
last-resort judgment the absent operator used to provide, so that only true
authority/information blocks surface.** S1 and S4 are the deep ones
(judgment and posture); S2, S3, S5, S6 are a configuration/plumbing profile
("offline mode") plus the continue-on-error hand-off. None of these is the permission
gate — they are the far larger set of *non-blocks* the runner must stop
treating as stops. This also resolves the long-standing over/under-scoping
risk: the danger was never only pinging too often; it was equally the run
acquiescing silently on any of S1-S6.

## Evidence

Inception exit criteria (not completion criteria), with status:
- [x] A named block predicate distinct from recoverable error — defined in
  Transformations §1, anchored on `ExecutableGrantDecision(allowed=False)`.
- [x] A chosen outbound channel and a draft message payload — Transformations
  §3: transport-abstract projection of the `block` record to a local sink
  first; decision-packet payload drafted.
- [x] A concrete resume mechanism with a first implementation slice scoped —
  Transformations §2 (replay-from-head) and the first-slice box.

All three criteria are met. The operator approved starting with a blocked
command and requested a local messaging implementation for CI.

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
  classification point" and cleanly divides this task from continue-on-error. Drafted a
  `block` / `block_resolution` record-schema pair against `graph.py`'s
  existing control-record writers.
- 2026-11-27 (runner-driver elaboration, same claim): the detached
  single-step primitive already exists (`async_step_runtime_worker`,
  run-status lifecycle, watch/cancel); the daemon is transport only.
- 2026-11-27 (correction, prompted by the `4\s` / `12\s` vim multi-step
  observation): the **sequential multi-step loop already exists** as
  `operator_api.step_bounded` (`max_turns`, `stop_reason ∈ {quiescent,
  turn_limit, error, interrupted}`), reached via `<leader>s` with a count.
  The prior "write a new driver loop over `start_async_step`" plan was
  redundant and is retracted. The runner's real seam is **a new
  `stop_reason="blocked"` in `step_bounded`** at the authority boundary, plus
  a thin block/resume wrapper. This also closes the natural-stop open
  question (`quiescent` is the signal) and shrinks the first slice.
- 2026-11-27 (premature-acquiescence pass, prompted by the operator's
  observation that many stops only make sense with a human hovering): added a
  catalogue of six interactive-only stop sources (S1 deferential quiescence,
  S2 default single-turn, S3 error-halt, S4 deference prompts, S5 SystemExit
  give-up, S6 short timeouts), each with a code anchor and a runner
  disposition. Reframes the task: the runner is defined as much by the
  non-blocks it must **suppress** as by the blocks it escalates, and the real
  difficulty is S1/S4 (judging done vs. asked vs. cautious), not the
  permission gate. The permission-gate first slice stays the right *first*
  step, but the acquiescence profile is now a named sibling workstream.
- 2026-11-27 (twin promoted): the continue-on-error sibling
  (`261127-continue-on-error-in-multistep-offline`) existed only as a local
  intake note; it is now a promoted open task owning Layer 2 (error fed back
  to the model) and S3 of the acquiescence catalogue. References here now use
  its full slug handle, not the bare date-stamp, since same-day stamps are not
  unique.

## Open Fronts

- Which command failures a model can recover from given the current result
  projection and step budget.
- Which deterministic stop rules the runner needs and the smallest visible
  transcript form for an operator reply.
- Integrate the live messaging project extracted from Agent Boundaries.
  Keep the local inbox bundled for offline simulation, mocks, and CI.
- Select idle and expiry policy and additional block kinds when a
  concrete workflow needs them.

## Terminal generation failure

Claimed the S5 slice on 2026-11-29. A scratch run executed a harmless
shell operation before the loopback model endpoint refused the next
request. Both offline entry points exited nonzero and recorded the
failed `llm_call`. Counted step emitted the completed result to
stdout, but `decision start` left the original executable frontier
in the transcript despite having completed the operation.

Preserve the projected results from completed steps when the next
model request fails terminally. Counted step should
continue to emit those results and fail with an actionable diagnostic.
`decision start` should adopt the same results before it returns the
failure, with no permission request. Keep the existing journal
failure record and interactive failure behavior.

Implemented and verified on 2026-11-29. The bounded offline API returns a
`generation_error` outcome with the previous projection and the model
diagnostic. Counted step prints the completed shell result to stdout,
and `decision start` saves it to the transcript. Both exit with status 1
and the diagnostic on stderr. A fresh `decision start` retried generation
without rerunning the shell operation or changing the saved transcript.
The journal showed one tool request, one tool result, and a failed
`llm_call` for each failed generation. The inbox stayed empty.
`scripts/check.sh` passed with 4,310 tests, 9 skips, 100% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.

## Offline timeout probe

On 2026-11-29, exercised eight fresh scratch transcripts with
`TOAS_RPC_MODE=off` and streaming disabled. A loopback JSON completion
fixture held each response for 5.6 seconds. Both `toas step 2 --offline`
and `toas decision --state-dir inbox start 1` accepted the response and
recorded a successful `llm_call`. Counted step printed the assistant
turn. Decision start saved it in the transcript and reported quiescence.
The fixture used TOAS's unchanged OpenAI client transport defaults. The
installed SDK (2.30.0) uses a 5-second connect timeout and a 600-second
read timeout.

Each entry point also ran a direct assistant `shell` operation using
an explicitly allowed scratch `sleep`. A 5.6-second operation hit
the inherited 5-second limit. A 1.6-second operation hit a workspace
`[shell]` setting of `assistant_timeout_s = 1` in `.toas/config.toml`
and completed when the authored YAML arguments included `timeout_s: 3`.
Each run wrote one `tool_request`
and its corresponding `tool_result`. Each timeout exposed an editable
retry, exited zero, and produced no model request or inbox entry.
Counted step emitted the failure and retry on stdout. Decision start
saved them in the transcript and printed `error`.

The S6 probe supports using the existing workspace or per-operation
setting for a known long shell command. Keep the default pending an
observed workload where it prevents useful unattended operation.

## Offline retry stop observability

Six fresh CLI starts on 2026-11-29 used local RPC-off scratch sessions
with streaming disabled. Both entry points exited zero with empty
stderr in each case.

| Frontier | Counted offline step stdout | Decision start stdout and adoption |
| --- | --- | --- |
| Allowed shell operation times out with turns still available | Failed result and editable retry | `error`, with both turns appended to the working transcript |
| Existing assistant prose is quiescent | Empty user turn | `quiescent`, with the empty user turn appended |
| Allowed shell operation succeeds with a one-turn limit | Successful result | Literal `None`, with the result appended. The one-step outcome has no explicit stop reason. |

Counted offline step left the source transcript byte-identical in all
three cases. The timeout journal contained one tool request and one
failed tool result with `failure_kind=timeout`. The successful runs
recorded one successful tool result each. The quiescent runs recorded
no tool activity. None of the six starts made a model request or
created an inbox.

For each timed-out session, explicitly adopted the retry where needed,
edited the retry operation, and invoked ordinary `toas step` in a fresh
process. The edited operation ran successfully. Each journal retained
the original byte prefix and appended the successful retry without a
model call or inbox request.

An exit-code-only caller cannot distinguish these outcomes. A caller
that captures the decision-start stdout can distinguish the observed
retry from quiescence, and the adopted transcript carries the remedy.
The counted-step stdout carries the remedy for callers that adopt that
projection. The repository search found no unattended CLI supervisor
consuming these outcomes. The
[coordination trial](260428-cross-repo-intent-routing.md#two-project-permission-handoff-trial)
used explicit declarations and evidence, and the messaging transport
handles permission requests and replies. Keep this as evidence until
a named caller needs a stable stop signal or a different recovery path.

## Slice 1: Layer-3 Block-and-Resume Spine with Local Sink (2026-12-17)

Implemented the offline Layer-3 block-and-resume spine on top of `step_bounded`
and structured `StepError`:

- **`src/toas/runtime/offline_runner.py`**:
  - `classify_layer3_block` distinguishes Layer-3 human-authority blocks
    (`grant_denial` / `command_decision_id` / `stop_reason="blocked"` as
    `block_kind="permission"`, and `StepError(kind="authorization")` as
    `block_kind="authorization"`) without double-handling Layer-2
    model-recoverable errors (`StepError.recoverable == True`).
  - Persists append-only control records (`kind="block"` and
    `kind="block_resolution"` plus companion `kind="run"` status transitions)
    in `events.jsonl` via `graph.append_nodes` and `graph.write_run_record`
    without mutating prior history or allocating message-event IDs.
  - Projects a compact, actionable JSON notification payload (`BlockPacket`)
    with `block_id`, `run_id`, `head_id`, `block_kind`, `response_shape`,
    `summary`, `decision`, bounded transcript `context`, `session_path`, and
    `resume_hint` to a local sink (stdout and/or JSON file or directory path).
  - `resume_offline` reconstructs state from `events.jsonl` (rebuilding the
    working transcript from `project_transcript` if absent on disk), delivers
    the operator's `allow`/`deny` (via one-shot `/decision allow <id>` or deny
    reply) or free-text reply into the transcript, records `block_resolution`,
    and re-enters `run_offline`.
- **Thin CLI wiring (`src/toas/cli_dispatch.py`)**:
  - `toas offline run [--max-turns N] [--session PATH] [--sink PATH] [--quiet]`
    (exits `2` on Layer-3 block, `0` on quiescent/turn-limit, nonzero on error).
  - `toas offline status` (lists pending blocks from `events.jsonl`).
  - `toas offline resume [BLOCK_ID] --reply TEXT [--max-turns N] [--session PATH] [--sink PATH] [--quiet]`.
- **Verification**:
  - `tests/test_offline_runner.py`: 100.00% statement coverage on
    `toas.runtime.offline_runner` (280/280 statements) covering permission-gate
    `allow`/`deny` resume, replay-from-history when `session.md` is absent,
    `authorization` free-text resume, non-double-handling of Layer-2
    model-recoverable `command_error`, and full CLI `run` / `status` / `resume`.
  - End-to-end CLI artifact inspection verified `toas offline run` (exit 2) ->
    local JSON sink notification -> `toas offline status` ->
    `toas offline resume <id> --reply allow` (exit 0, 2 turns to quiescence,
    directory created, transcript adopted).
  - `ruff check`, `mypy`, and `scripts/check_metrics.py` all pass with zero
    new design-metric violations.

## Slice 2: Pluggable Notification Hooks, Block Expiry, and CLI Usage (2026-12-17)

Extended the Layer-3 offline runner with external notification hooks, durable
block expiry semantics, and CLI help integration:

- **Pluggable notification hook (`src/toas/runtime/offline_runner.py`)**:
  - Added `NotificationSink` protocol, `NotificationOutcome`, and
    `CommandNotificationSink` (`--notify-cmd <cmd>`, `--notify-timeout <sec>`),
    plus `dispatch_block_notification` and `write_block_notification_record`.
  - Runs the external notification command with the serialized block JSON on
    UTF-8 stdin under a bounded timeout; failures (non-zero exit, timeout, or
    custom sink exceptions) are recorded as append-only `kind="block_notification"`
    control records and warned on stderr without crashing or mutating the
    durable `block` record.
- **Block expiry / idle timeout semantics (`src/toas/runtime/offline_runner.py`)**:
  - Added `--expire-after <sec>` (`OfflineRunOptions.expire_after_s`) with
    deterministic `clock` injection, persisting `expires_at` on `BlockPacket`
    and the durable `block` record.
  - Added `is_block_expired`; `BlockPacket.notification_payload` and
    `toas offline status` surface `"state": "pending"` vs `"state": "expired"`
    and append `--force` to `resume_hint` once expired.
  - `resume_offline` / `toas offline resume` refuses expired blocks unless
    `--force` is supplied (recording `"forced": true` on `block_resolution`).
- **CLI usage wiring (`src/toas/cli_usage.py`)**:
  - Added `OFFLINE_USAGE` and registered `"offline"` in `_SUBCOMMAND_HELP`
    (`toas offline --help` and `toas help offline`), keeping `cli.py` untouched.
- **Verification**:
  - Targeted 100.00% statement coverage on `toas.runtime.offline_runner` and
    `toas.cli_usage` (371/371 statements, 322 tests passed across
    `tests/test_offline_runner.py` and `tests/test_cli.py`).
  - `ruff check src tests`, `mypy`, and `scripts/check_metrics.py` all pass
    with zero new violations (`offline_runner.py` at 489 lines, under the
    500-line C0302 ceiling).
  - End-to-end CLI artifact inspection verified `toas offline --help`,
    `toas offline run --expire-after 0.5 --notify-cmd ...` (exit 2, stdin JSON
    delivered to external hook), `toas offline status` (`pending` -> `expired`
    with `--force` hint), and expired `toas offline resume` refusal without
    `--force` (exit 1).

## Slice 3: Paused Transcript Edit Guard (2026-12-17)

Guarded `toas offline resume` against silent stale-transcript overwrites when the
operator edits `session.md` while a run is paused on a Layer-3 block:

- **Durable paused transcript digest (`src/toas/runtime/offline_runner.py`)**:
  - `_record_and_emit_block` computes SHA-256 of `read_text_preserve_newlines(session)`
    and persists `"transcript_sha256"` on the durable `kind="block"` record payload
    (keeping `BlockPacket` at 10 attributes under Pylint `R0902`).
  - `_block_entry_from_record` / `_pending_block_entries` / `_find_block_entry`
    retrieve both `BlockPacket` and optional `transcript_sha256`, preserving
    compatibility with legacy `block` records that omit `transcript_sha256`.
- **Atomic stale-transcript guard on `resume_offline`**:
  - Inside `journal_write_lock(session)`, if `session.exists()` and the block
    record's `transcript_sha256` differs from the current file digest:
    - Without `--force`, `resume_offline` raises `ValueError` before modifying
      `session.md`, executing the blocked operation, or writing
      `block_resolution` / `run(running)` records.
    - With `--force`, `resume_offline` proceeds and records `"forced": true`
      and `"transcript_edited": true` on `block_resolution`.
  - When `session.md` was deleted (`not session.exists()`), replay-from-history
    via `project_transcript(events, head_id=packet.head_id)` continues to work
    for both `deny` and `allow` without requiring `--force`.
- **Status, unblock guard, and usage alignment**:
  - `toas offline status` surfaces `"transcript_edited": true` and appends
    `--force` to `resume_hint` only when the paused transcript on disk differs
    from `transcript_sha256` (omitted when unedited).
  - `_ensure_session_unblocked` flags edited paused transcripts with
    `--force` resume guidance.
  - Updated `--force` help text in `offline_runner.py`, `OFFLINE_USAGE` in
    `src/toas/cli_usage.py`, and `docs/capabilities.md`.

## Next Actions

- Use the verified [stopped-plan result feedback](261127-continue-on-error-in-multistep-offline.md#stopped-plan-feedback)
  as the offline continuation baseline. Let observed failures determine
  which additional cases to handle.
- Use the verified [combined offline handoff](261128-pause-for-command-decision.md#combined-offline-handoff)
  as the baseline. It recovered from a command error, paused at a grant
  denial, then adopted a reply from a separate process. Scope any
  additional supervision from observed restart or lifecycle pressure.
- Use the observed outcomes to choose one bounded change to the loop or
  transcript affordances. Defer inference-based interpretation of prose.

## Sources

- `Journal/inbox.md#2026-11-26` — "TOAS offline runner"
