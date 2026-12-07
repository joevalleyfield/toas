Filed as: 261206-gemini-rest-cancellation-changes-to-failure
FKA:
AKA: gemini rest cancellation changes to failure
Legacy index:

keywords: historical, runtime, hardening, correctness, async, watch, cancel, stream

Parent: `260614-architecture-follow-through-coordination`
Related: `261015-host-stream-cancellation`; `261205-subchannel-frontier-targeting-for-step-and-llm-input`

Status: CLOSED 2026-12-06; fixed and verified through the stdio host

# Preserve Gemini REST cancellation after a late packet

## Intent

Preserve the cancelled run outcome across stdio watch, subscription, and the journal when a late provider packet arrives.

## Operator impact

After cancelling an ordinary streaming step in the editor, a fresh watch or
subscription can report failure for the same run. The original terminal
event still says cancelled, and the journal records the run as failed.

## Reproduce

Use the stdio and loopback-server setup in
`tests/test_runtime_host_stdio_llm_standin_integration.py`. Point
`TOAS_LLM_BASE_URL` at the loopback origin, set `TOAS_LLM_PROVIDER=gemini-rest`,
`TOAS_LLM_MODEL=fixture`, `TOAS_LLM_API_KEY=not-needed`, and
`TOAS_RPC_MODE=off`. From a fresh workdir start
`python -m toas host serve --stdio-json --owner-pid <client-pid>` while
the client stays running. Keep a CRLF session file on disk, and submit
`## TOAS:USER\r\nSubmitted only\r\n` via `step_async.session_text`.

1. Return two SSE packets from POST
   `/v1beta/models/fixture:streamGenerateContent?alt=sse`. Flush the first
   and hold the second behind a gate. Each line ends in two newlines.

   ```text
   data: {"candidates":[{"content":{"parts":[{"text":"First chunk."}]}}]}

   data: {"candidates":[{"content":{"parts":[{"text":" Released chunk."}]}}]}
   ```
2. Subscribe until the first `llm_answer` delta. Send two `cancel` requests.
   Check for `cancelling`, then `cancelled`. Check that `watch` and a
   completed `stream_subscribe` now report `cancelled`.
3. Release the second packet, close the response and poll until the worker
   settles. Rewatch and start another subscription for the same run.

Both responses then report `failed`. The events contain one
`run_done:cancelled` followed by an `error`. The journal retains its original
bytes and adds a started run, an LLM call error containing
`run cancelled by user`, and a failed run record. It appends no assistant
message or tool facts and leaves the disk transcript byte-identical.
The same Gemini REST response succeeds without cancellation. The Engineer
also verified that an OpenAI-compatible stream remained cancelled in the
corresponding test. The replay used loopback endpoints and exercised the
editor's wire protocol. Live Gemini and Vim's behavior after the first
terminal notification remain unverified.

The synchronous Gemini REST stream registers a no-op closer and catches
the cancellation raised by the late delta. Shared generation also
classifies generic exceptions. The async worker can then overwrite
already-published terminal status. Inspect the worker and lifecycle
ownership together with the provider and generation error paths.

## Acceptance

1. After cancellation is terminal, release the gated second packet through
   the real stdio host. Repeated watch and subscriptions agree with the
   single `run_done:cancelled`. No later run failure event or conflicting run
   audit appears. The existing journal prefix and disk transcript survive,
   and the late packet produces no assistant turn or tool facts.
2. The normal two-packet control succeeds. A genuine provider failure
   before terminal cancellation still reports failure.
3. Keep the boundary between an LLM call diagnostic and the terminal run
   outcome explicit. Exercise the next fresh step with edited authored text
   to verify the cancelled reply was never adopted.

The Engineer saved the [probe](/private/tmp/toas-stdio-cancel-261206.sG2Rw7/probe.py)
and [wire frames](/private/tmp/toas-stdio-cancel-261206.sG2Rw7/gemini-rest-cancel/frames.json).
The PM independently replayed the
[cancellation](/private/tmp/toas-cycle-cancel.Ia4lVW/host-cancel.log)
and [success control](/private/tmp/toas-cycle-cancel.Ia4lVW/host-control.log).

## Completion evidence

The stdio worker now preserves the terminal outcome when a late exception
arrives after publication and persists that same outcome if its audit was
still pending. The LLM call diagnostic remains separately visible.

The gated Gemini regression failed on the baseline with
`["started", "failed"]` in the run audit. With the fix, the stdio regression
requires a single `run_done:cancelled`, matching post-release watch and fresh
subscription statuses, a cancelled audit, no late error event, and no
assistant or tool facts. The real host also passed a normal two-packet
control and reported failure for an HTTP 400 before cancellation.

A fresh CLI step against the same journal submitted only the edited authored
turn, returned both new answer chunks, and preserved the pre-retry journal
prefix. The cancelled answer did not appear in that request. The stand-in
exercised Gemini REST wire behavior over loopback.

`./scripts/check.sh` passed with 4,388 tests, 100% coverage, 17 acceptance
tests, Ruff, and mypy. The stdio regression also passed with
`TOAS_DAEMON_ASYNCIO=1`.
