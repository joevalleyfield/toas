Filed as: 261226-board-bounded-step-visibility
FKA:
AKA: toas step N; board lifecycle; bounded CLI visibility
Legacy index:
Parent: `260626-transcript-parallelism-design-pressures`
Related: `261226-board-journal-live-run-visibility`

keywords: runtime, implementation, follow-on, correctness, concurrency, journal

# Show bounded CLI steps on the board

## Intent

An operator supervising another terminal should see the actual transcript
running and know whether it finished or needs attention. The documented
multi-turn CLI coverage in 0253e190 misses the ordinary command.

## Verified on f1589017

In a disposable workspace with a local chat endpoint returning "Done.",
set TOAS_RPC_MODE=off and write to .toas/session.md

```
## TOAS:USER

$ sleep 2; echo tested
```

Run `toas step 2` and from a second terminal run `toas board --local`
during the sleep and after completion. Both show zero rows, although the
shell and model ran. The journal has no run records. An explicit
`--session chosen.md` behaves the same. With a final `/step 2` in the
transcript and plain `toas step`, the board shows running then ready and
the journal contains started and succeeded for one run.

## Acceptance

- Both budget sources give one lifecycle per actual bounded step on the
  resolved surface. Check local and daemon execution, selected and explicit
  paths, terminal outcomes including failure and an exhausted budget.
- A second process can observe the start and the outcome. Preserve stdout,
  authored text, append-only history and the next step's alignment. Preview
  and single stepping add no lifecycle. Async and offline owners retain
  their own run identities without nested records.

## Next action

Dispatch is waiting on authorization for the shared plaintext journal.
At 819229db, route the explicit CLI budget through the same lifecycle as
the directive. `cli._run_step` currently calls `step_bounded` directly,
which reduces each inner call to one turn before `run_step` can record it.
Check the daemon route before changing ownership. Map the actual stop
reason to the board so a turn limit or block cannot look like success.
