Filed as: 261226-pin-async-surface-target
FKA:
AKA: selected surface; async duplicate execution; board target
Legacy index:
Parent: `260626-transcript-parallelism-design-pressures`
Related: `261225-control-plane-snapshot-and-per-surface-concurrency`; `261226-board-host-visibility`

keywords: runtime, implementation, historical, correctness, async, transcript, concurrency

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

## Resolution (2026-12-26)

The [async worker](../../src/toas/runtime/async_step_runtime_worker.py)
now resolves implicit requests from the requested workspace's hot journal
and effective config before registering a run. It shares the [step
resolver](../../src/toas/runtime/request_ops.py) with the operator API.
The [guard](../../src/toas/runtime/control_plane.py) normalizes the admitted
path for the board and duplicate checks. Each turn receives the same path,
including when the editor supplies unsaved text. Recovery records the
submitted transcript and its destination.

Synchronous RPC previously forwarded only `max_turns`. With A selected,
both an explicit B and a host default B executed A. Both RPC paths now
extract the request and host target in the same order. A synchronous
request without a path uses normal step resolution, retaining that choice
through bounded turns. The [wire validators](../../src/toas/runtime/request_contract.py)
reject invalid paths, unsupported surface IDs and synchronous unsaved
submissions before execution.

The [channel step](../../src/toas/runtime/channel_step.py) previously
resolved the selection again before applying side effects. With A selected,
`toas step --session .toas/b.md` on a sidebar `/abridge --threshold 0`
overwrote A with B's abridged text. The channel now carries the stepped
path for workspace scope and writes. The same command preserved A byte for
byte and collapsed B's result.

## Verification

The original daemon reproduction showed alpha running, rejected the
duplicate with run ID `9faec702072a`, then showed alpha ready. The effects
file contained one A. In both start orders, selecting B admitted a second
run while A was active. The text and JSON boards showed both active then
ready. Each effect appeared once, the journal retained its original prefix,
board reads preserved its bytes and `toas recover` matched each recorded
projection.

A real `toas host serve --stdio-json` started outside the workspace honored
the request's workdir and unsaved editor submissions. Without a host
default it rejected an implicit duplicate of explicit A, then admitted
selected B. With `--session .toas/c.md` it used C despite selection A and
honored an explicit B. Both runs recovered on their own paths with saved
files intact.

Real synchronous stdio requests with no override, explicit C plus
`max_turns=1`, then `session` B produced A, C, B with A selected. With
host default B the same sequence produced B, C, B. Invalid target and
unsaved requests produced errors without additional effects. The
[daemon dispatcher](../../tests/test_daemon.py) and
[sparse kwargs tests](../../tests/test_daemon_ops.py) exercise this path.

Regression tests cover [both start orders](../../tests/test_control_plane.py),
[legacy overrides and selection changes between bounded turns](../../tests/test_run_recovery.py)
and [synchronous and asynchronous sidebar writes](../../tests/test_channel_step.py).

## Release Note

Step RPC honors explicit paths and host defaults, and async steps keep the
chosen transcript across duplicate checks, the board, bounded turns and
recovery. Sidebar `/abridge` writes to the transcript being stepped even
when another surface is selected.
