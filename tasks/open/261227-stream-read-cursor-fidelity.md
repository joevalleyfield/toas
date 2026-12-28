Filed as: 261227-stream-read-cursor-fidelity
FKA:
AKA: demo async client; stream_read poll; follow replay
Legacy index:

keywords: transport, implementation, active, correctness, stream, watch, projection

# Show each async result once across read windows

Parent: `260614-legacy-and-fidelity-adapter-precedence`
Related: `261227-stream-projection-and-terminal-precedence`

## Intent

An operator observing an async step can follow progress and distinguish it
from the final transcript. Poll, follow and a fresh read must agree on the
result. Repeated empty reads must never present old output as new work.

## Verified on b9dc7b4c

In a disposable Unix workspace put this in `.toas/session.md`.

```markdown
## TOAS:USER

$ printf first; sleep 1; printf second
```

Set `TOAS_RPC_MODE=auto`, `TOAS_ASYNC_BACKEND_MODE=rpc` and
`TOAS_STREAM_STDOUT=1`. Start `toas daemon start`. Run
`python -m toas.cli_demo_async_client --transport daemon-rpc --mode poll --poll-interval-s 0.2`.
The run reports `terminal_status=succeeded` with no result. Repeat in a fresh
workspace with `--mode follow`. The client prints `first` dozens of times
during the pause. Stop the daemon with `toas daemon stop`.

For comparison use `toas step --async`, `toas watch RUN --follow`,
`toas watch RUN` and `toas recover RUN` on a fresh run. The live watcher
prints raw `firstsecond` and the rendered RESULT with `firstsecond`.
The completed watch shows only the result. Recovery shows one result and
the original input. The same live duplication occurs with a delayed model
answer. The earlier batch fix covers only a single read window.

## Acceptance

- The public stream_read poll returns a coherent snapshot with ordinary
  requests. Respect explicit bounds, sequence resumption and the opaque
  output watermark. A terminal status must not strand unseen events.
- New events drive rendering. Empty windows cannot replay cumulative out.
  Preserve intentional legacy fallback and genuine live progress. Distinguish
  provisional text from the final rendered transcript on append-only output.
- Check the neighboring CLI and host/editor read paths for the same cause.
  Verify real poll and follow, split model and shell output, terminal handling,
  fresh watch and recovery, unchanged submission and append-only history.
  Record remaining adapter obligations on the parent.
