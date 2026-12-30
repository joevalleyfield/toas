Filed as: 261230-standalone-async-run-ownership
FKA:
AKA: cold CLI; local-first async; orphaned run
Legacy index:
keywords: runtime, implementation, active, correctness, async, watch, cancel, recovery
Related: `543-session-owned-warm-runtime-lifecycle-for-cli-shell`; `534-local-first-async-default-policy-and-cutover-controls`; `261230-mcp-bounded-dispatch`

# Keep a standalone async run observable after the CLI exits

## Intent

From a shell, start a background step and use the returned ID in a fresh
process to observe, cancel or recover the outcome. A successful admission
must have an owner that survives the launching command. Refuse before
admission if the requested mode cannot provide one.

## Verified on 4e60cdec

In a new empty workspace with default local async mode, run these as
separate processes. Substitute the printed run ID for RUN.

```sh
mkdir .toas
printf '## TOAS:USER\n\n$ echo once >> effects\n' > .toas/session.md
toas step --async
toas board --local --json
toas watch RUN
toas recover RUN
```

Two trials returned success with `status=running backend=local host=...`.
The local board showed `orphaned` after the CLI exited, including for
run `925e981e834f`. The sole journal record was `run` with
`status=started` and `host_pid` equal to the departing CLI PID.
No effects file or completed transcript appeared. Watch raised
`RuntimeError: unknown run_id` with a traceback. With a running daemon
and `runtime.async_backend_mode = "rpc"`, the same command on a fresh
transcript wrote once and yielded a ready row.

## Next action

Trace the owner selected in `cli_async_commands.py` through the local
worker and watch/cancel. The session host record identifies a different
process from the one running the daemon thread. The existing acceptance
test calls the lifecycle in one interpreter. Exercise fresh CLI processes
and verify actual ownership before choosing the fix. Preserve local-first
and explicit RPC choices, editor ownership and journal recovery. Verify
a completed side effect exactly once, a separate cancellable run, no
silent fallback after admission, and useful diagnostics for an unknown
or orphaned run. Check the same outcome in the board and recovery views.
