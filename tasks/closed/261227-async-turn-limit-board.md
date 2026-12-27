Filed as: 261227-async-turn-limit-board
FKA:
AKA: bounded async runs; board attention; recovery
Legacy index:
Parent: `260626-transcript-parallelism-design-pressures`
Related: `261226-board-bounded-step-visibility`; `261226-recover-closed-editor-runs`

keywords: runtime, implementation, follow-on, correctness, concurrency, journal

# Show an exhausted async budget on the board

## Intent

A supervisor should see which transcript needs a decision when a background
step stops with executable work pending. The operator must still be able to
recover the exact transcript and decide whether to proceed.

## Verified on e0f33cce

In a new workspace configure a local chat endpoint to stream an assistant
reply containing a bash exec fence with `echo pending`. Put this in
`.toas/session.md`:

```
## TOAS:USER

$ echo tested
```

Set `TOAS_RPC_MODE=auto` and `TOAS_ASYNC_BACKEND_MODE=rpc`. Start
`toas daemon start`, then `toas step --async 2` and
`toas watch <run_id> --follow`. After the run, `toas board` and
`toas board --local` both report ready. The journal has one started and
one succeeded record. `toas recover <run_id>` returns the shell result
and the unexecuted assistant command. On fresh copies, `toas step 2`
and `toas offline run --max-turns 2` both show turn_limit under attention.
A normal single async step and a two-turn run ending in plain prose
correctly show ready.

## Acceptance

- Show the exhausted explicit multi-turn budget and turn count under
  attention in live host and journal-backed views, including after restart.
  Check a normal single step and a quiescent bounded run still show ready.
- Preserve one run identity, terminal delivery, exact recovery and the
  next step on the adopted transcript. No repeated effects, hidden advance,
  modified input or rewritten journal prefix.
- The async worker currently converts the step outcome into a recovery
  payload before finalization. Carry the stop reason through the live
  and durable paths without losing the successful delivery contract.

## Delivered

An exhausted explicit multi-turn async step retains the executed count
as `turn_limit` on the live run and successful terminal record. The board
projects both sources under attention. Watch, terminal events and recovery
retain `succeeded`. Legacy runs without the count remain readable.

Vim formerly dropped the blank line between the submitted text and the
first projected header, so the board rejected an unedited buffer as
diverged. Final insertion now matches recovery with or without a trailing
blank line. Board jumps and steps check adoption on `turn_limit` rows.
VS Code treats these rows as terminal.

Verified with a loopback model and a shell command that appends once to
a counter. Both daemon and local boards showed `turn_limit (2 turn(s))`
for the same run. The count survived daemon exit and restart. The
submitted file and journal prefix stayed intact. A fresh process stepped
the recovered transcript, executed the pending command and left the
counter at one. A single step and a bounded prose reply showed ready.
Real Vim `:ToasStep 2` followed by a board step ran the pending command
once with both input endings. Regression tests cover stale and edited
buffers, adoption, terminal delivery and journal projection.

## Release Note

The board shows exhausted multi-turn background steps under attention with
their turn count. Vim can continue from the board after adopting the
completed transcript, including when the input ended without a blank line.
