Filed as: 261226-first-token-cancel-reports-failure
FKA:
AKA: Helix cancel traceback; OpenAI first token cancellation
Legacy index:

keywords: runtime, hardening, active, correctness, async, cancel, stream

Related: `261226-lsp-explicit-command-targets`; `261206-gemini-rest-cancellation-changes-to-failure`; `261015-host-stream-cancellation`

# Preserve cancellation during the first-token wait

## Intent

A cancellation that stops generation before the first answer must leave a
recognizable cancelled run, not a failed assistant turn full of traceback.
A real provider error must remain distinguishable.

## Verified on 2366ada2

Two stock Helix 25.07.1 trials with a loopback OpenAI-compatible SSE
stand-in reproduced this while testing document targeting. A finished
normally. The one cancel directed at B stopped its stream, but B's
assistant block displayed `[error: llm generation failed after 1 attempt(s):
run cancelled by user ...]` followed by a Python traceback. The B run
audit recorded `started`, then `failed` with that detail. No B assistant
message was committed. Both disk transcripts stayed byte-identical.

## Reproduce

Use the loopback and stdio host setup in
`tests/test_runtime_host_stdio_llm_standin_integration.py` with the
OpenAI-compatible provider and streaming enabled. Submit
`## TOAS:USER\n\nSay beta.\n` via `step_async.session_text`.
For the POST to `/v1/chat/completions`, send HTTP 200 and
`Content-Type: text/event-stream`, then hold the first SSE frame for
about three seconds. Send one `cancel` for this run during the first-token
wait, then release the stream with a reasoning delta, an answer delta and
`data: [DONE]`. Observe the completed subscription, watch and run records.
In Helix, the same action is available from the document's Cancel run
menu while the status line shows the first-token wait.

## Acceptance

Trace cooperative cancellation through generation error handling and the
async worker, including the distinction between the initial cancel and
forced termination. Verify one cancelled terminal outcome across fresh
watch, subscription, journal, board and editor. Keep the call diagnostic
separate, with no assistant reply or tool effects from the stopped call.
Check a genuine provider failure, a successful sibling and a fresh retry
from edited text. Preserve prior journal bytes and the saved transcript.
