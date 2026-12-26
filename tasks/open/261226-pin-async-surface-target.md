Filed as: 261226-pin-async-surface-target
FKA:
AKA: selected surface; async duplicate execution; board target
Legacy index:
Parent: `260626-transcript-parallelism-design-pressures`
Related: `261225-control-plane-snapshot-and-per-surface-concurrency`; `261226-board-host-visibility`

keywords: runtime, implementation, active, correctness, async, transcript, concurrency

# Pin the async step target at admission

## Intent

An operator stepping a selected transcript should see that transcript running
and be protected from starting the same command twice in the same host.
The admitted path must govern execution, board identity and recovery even
if the selection changes before or during the run.

## Verified on 9767d0f6

In a disposable workspace with a fresh journal, put this in `.toas/a.md`.

```markdown
## TOAS:USER

$ echo A >> effects && sleep 10 && echo done
```

Use the same format with `$ echo DEFAULT >> effects` in `.toas/session.md`.

```sh
export TOAS_ASYNC_BACKEND_MODE=rpc TOAS_RPC_MODE=on
toas surface bind alpha .toas/a.md
toas surface select alpha
toas daemon start
toas step --async
toas board
toas step --async --session .toas/a.md
toas board --json
# Wait for completion, inspect effects and .toas/events.jsonl, then stop.
toas daemon stop
```

With a three-second sleep the first board showed `.toas/session.md` running
and alpha idle. The second request was accepted. Both runs succeeded with
recovery on `.toas/a.md`, two tool results for one user message and two A
lines in effects. The [guard](../../src/toas/runtime/control_plane.py)
uses the file default while the [worker](../../src/toas/runtime/async_step_runtime_worker.py)
passes an unresolved target to step.

## Acceptance

Use the [existing precedence](../../docs/capabilities.md) for implicit
requests, including durable config overrides and legacy journals. Preserve
explicit path and host defaults. Resolve once for the target workspace and
retain that choice through bounded turns, including unsaved submissions.
Confirm the active and ready rows, one A effect, explicit duplicate rejection
with the active ID, and exact recovery. Exercise the reverse order, distinct
surfaces, selection changes and the stdio host. Keep the board read-only
and preserve transcript authority and prior journal bytes.
