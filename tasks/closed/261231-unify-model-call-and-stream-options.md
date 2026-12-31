Filed as: 261231-unify-model-call-and-stream-options
FKA:
AKA: model transport options; provider stream callbacks
Legacy index:

keywords: runtime, decomp, active, maintainability, stream, compatibility

Related: `261224-consolidate-step-option-threading-across-operator-api-and-cli-session-commands`; `260627-release-process-and-weekly-release-lane`

# Unify model call options and streaming recovery

## Intent

Keep the selected model, token limit, provider options and live callbacks together
from generation to the wire. An operator must get one adoptable turn and a matching
audit record whether the model replies in JSON or streams chunks. Preserve the
existing public keyword calls, custom generation hooks and registered drivers.

## Evidence and scope

At `8f411c3b`, `src/toas/llm.py` has 1,516 lines and 10.46 debt. The same options
cross `GenerationRunner`, four public entry points, the driver protocol and three
providers. The delegated worker enters at `call_backend`. OpenAI chat repeats
response handling on a fallback stream. The Responses driver reads untyped
options. A local fixture split the assistant header across chunks. Both modes
rendered one "Blue sky." turn and logged the same normalized answer, with a
fresh follow-up preserving the journal prefix.

## Acceptance

- Use a shared typed call contract inside the transport. Consolidate duplicate
  stream handling with cohesive ownership. Keep provider-specific wire behavior,
  cancellation, native call correlation, partial responses and retry rules intact.
- Exercise normal and delegated generation, existing flat callers and provider
  seams. Inspect real `toas step` output and history with a local model fixture.
- Lower the metrics ratchet without new violations. Record actual progress and
  run the full project checks. Keep modules within the project's 500-line limit
  for new files.

## Completion

The generation runner selects the call options once per attempt. The transport
uses the same typed settings, token budget, body and callbacks across its three
built-in drivers. The generator and registered driver boundaries retain flat
keywords. The delegated worker passes its budget and cancellation hooks by
name. The chat retry starts with fresh response state and disables the
reasoning callback while keeping progress, token limits and cancellation.
Each attempt closes its stream even if a callback fails. A broken pipe takes
precedence over partial output on both attempts.

Verified with local HTTP and fresh `toas step` processes. Both modes sent
model `fixture`, `max_tokens=127` and `chat_template_kwargs.enable_thinking=false`.
The split header in the stream and the JSON header each rendered exactly
`## TOAS:ASSISTANT\n\nBlue sky.\n\n`. The assistant message and `llm_call`
both held `Blue sky.`. Submitting the rendered turn and `Thank you.` preserved
the original journal bytes and appended one user, one assistant and one
`llm_call` record. Targeted generation, state, delegation and provider tests
passed. The metrics ratchet removed 20 entries and lowered three. The only
remaining `llm.py` entry is its length, down from 1,516 to 642 lines.

Scratch verification on macOS reached 100% coverage (43,050 statements).
The release helper requires a Git checkout for `git tag`. With that single
test reserved for integration, 6,142 tests passed and 10 skipped. The
10-worker timing gate passed at 29.74 seconds. Acceptance passed 18 with
one skip. Ruff, mypy, workboard invariants and the metrics ratchet passed.

## Release Note

Model calls now share one set of generation options across providers. A chat
stream that retries without reasoning keeps its token limit, progress callbacks
and cancellation handling.
