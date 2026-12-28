# TOAS Vim Host Stdio Protocol

For operator-facing stall diagnosis and the distinction between structured
health observations and opt-in wire traces, see
[`docs/activity-health.md`](../activity-health.md).

## Lifecycle

Vim owns the host lifecycle. `toas host` is a child process of Vim.

Owner and recorded-host liveness checks must not signal the process. On Windows,
the shared runtime query uses OpenProcess/GetExitCodeProcess rather than
`os.kill(pid, 0)`, whose zero signal has console-control semantics. The daemon
retains its existing query import as a public facade. See
[CPython's Windows implementation](https://github.com/python/cpython/blob/3.12/Modules/posixmodule.c#L8381-L8406).

For native Windows and POSIX terminal verification, see the
[Vim driver notes](../../tests/vim/README.md).

## Stream Purity

Stdout is protocol-pure newline-delimited JSON. Every complete line on stdout must be exactly one JSON frame. No logs, banners, tracebacks, progress text, or human-readable diagnostics may be written to stdout.

Stderr is diagnostic side-channel output only. Stderr has no protocol semantics.

Stdout ownership is exclusive to the protocol serializer.

Only the protocol framing layer may write to stdout. All library logging, print/debug output, subprocess stdout, and traceback text must be redirected, captured, suppressed, or rerouted away from protocol stdout before frame emission.

Subprocesses invoked by the host must default to:
- stdout captured
- stderr captured or inherited intentionally
- no inherited direct access to protocol stdout

## Framing and Encoding

Frame boundary is `\n`.

Frame encoding is UTF-8 JSON text.

NUL bytes are transport noise and should be ignored, not treated as delimiters.

The host must flush stdout after each emitted frame.

## Reader Model (Vim)

Vim reads in timer-sliced callbacks. Parsing must be resumable:
- append incoming bytes to RX buffer
- strip/discard NUL bytes
- split complete newline-terminated frames
- retain incomplete trailing bytes
- decode complete frames only

## Frame Types and Semantics

Request/response commands and async pushed stream events may share the same stdout frame stream.

Frames must include enough fields to distinguish request responses, stream events, completion, errors, and shutdown/fault reporting.

Completion of streamed output is semantic only when an explicit terminal frame is received.

EOF means host death or transport closure, not successful completion.

### Event Semantics Model

Stream events are modeled as a 2D semantic space:
- lifecycle phase: `begin | delta | end`
- lane: `llm_prompt_progress | llm_reasoning | llm_answer | tool | projection | run`

Legacy `event.type` values remain supported, but producers should include lane/phase
semantics when known by call path. Consumers should prefer explicit lane/phase over
content inference from merged text.

Example `push_event` payload:

```json
{
  "kind": "push_event",
  "run_id": "r1",
  "event": {
    "type": "tool_progress",
    "lane": "tool",
    "phase": "delta",
    "payload": {"text": "## RESULT\n"}
  }
}
```

Current lane/phase mapping reference:

| `event.type`      | lane                  | phase |
|-------------------|-----------------------|-------|
| `prompt_progress` | `llm_prompt_progress` | delta |
| `llm_reasoning`   | `llm_reasoning`       | delta |
| `llm_delta`       | `llm_answer`          | delta |
| `tool_progress`   | `tool`                | delta |
| `tool_done`       | `tool`                | end |
| `projection_delta`| `projection`          | delta |
| `projection_done` | `projection`          | end |
| `llm_done`        | `llm_answer`          | end |
| `run_done`        | `run`                 | end |
| `error`           | `run` or `llm_answer` | end |

### `stream_subscribe` Lifecycle Frames

`stream_subscribe` follow sessions use this lifecycle on stdout:
- `push_ack` once, after the first successful upstream read
- zero or more `push_event` frames
- exactly one `push_complete` terminal frame

If the upstream read fails before the first successful read, the host emits the
single upstream error response frame and terminates the subscribe request
without synthetic `push_ack`/`push_complete`.

Transport adapter boundary:
- adapter-generated terminal fallback must not impersonate producer-owned
  semantic lanes

Ownership guardrail:
- semantic lane/phase events are producer-owned; host-stdio frames are transport
  projections of those semantics
- `tool_done`, `projection_done`, and `llm_done` close child lanes only
- `run_done` closes the outer runtime activity. A terminal outer status also
  suffices, including a read after the final event. A complete window carries
  the run outcome. When status is missing, only an observed outer run ending
  can supply it. A child ending never supplies it.
- `push_complete complete=false` closes only the subscription window. Resume
  from the last delivered sequence on timeout. A new request has its own ID.
- The host forwards new producer events by sequence. For direct `stream_read`
  requests, see [client migration](../protocol-notes.md#read-windows-and-display).

Forwarding requirement:
- every emitted subscribe frame must be written and flushed immediately
- hosts must not accumulate a full subscribe frame batch before writing

## Ordering

Frames are transport-ordered by emission sequence.

Per-stream `seq` values must be monotonic and replay-stable.

Consumers may use `seq` for:
- dedupe
- gap detection
- deferred render ordering
- replay validation

Transport order alone must not be assumed sufficient for semantic reconstruction across deferred/coalesced rendering.

## Backpressure

Backpressure means producer output exceeds Vim’s ability to parse/render promptly.

Track it with:
- pending frame count
- RX buffer bytes
- deferred frame count
- render latency
- dropped/coalesced frame count, if applicable

Policy:
- bound per-tick parsing/rendering work
- defer remaining complete frames
- preserve control-frame order
- allow content-frame coalescing only when final rendered text is preserved
- never let completion pass earlier content


## Transcript snapshots

Host `status` responses advertise `step_async.session_text` in a `capabilities`
array. Editors must check this before submitting a snapshot. An older host can
ignore an unknown request field, so an unchecked snapshot request can execute
saved file content instead of the intended prefix.

`step_async` and `step_async_cold` accept optional `payload.session_text` containing
an exact transcript snapshot. It must be a JSON string, including the empty
string when an empty snapshot is intended. The existing `session`/`session_path`
field retains the original transcript path and runtime identity. The snapshot
is forwarded to the bounded operator API in both worker modes. Omission retains
normal file-based input. The transport itself never truncates the session file.

For example, a client can save a complete editor buffer, capture its prefix
through a chosen line, then submit that prefix as `session_text` while streaming
the result before the preserved suffix. Normal runtime history, tool execution,
and cancellation semantics apply.
