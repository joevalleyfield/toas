Filed as: 261224-independent-tool-ingress
FKA:
AKA: model tool acceptance; observation-only; native and text arbitration
Legacy index:

keywords: runtime, implementation, historical, contract, config, ingress, provenance

Parent: `260803-tool-intent-ingress-separation`

# Choose which returned actions may stage

At e1a085aa a local OpenAI-compatible response
to `toas step` with `capability_advertisement.lane = "none"` returned a native
echo and a YAML echo. The first step staged the native echo, and adopting the
output in a fresh step ran it once. This default is intentional. An operator
needs a separate switch to suppress either channel even when offering tools.

## Acceptance

- Resolve native and text acceptance independently of advertisement. Preserve
  defaults and legacy settings, support route overrides and expose provenance.
- Choose one winner before assistant projection, including completion and live
  output. Preserve raw evidence and explain suppressed actions. Test adoption,
  alternate text encodings, malformed native batches and direct user actions.
- Record actual advertisement and acceptance with their sources in llm_call,
  including defaults and Gemini NONE. Correlate only eligible native results.
- Inspect real requests, transcript, execution and follow-up history. Preserve
  explicit fallback and the separate state/channel contract.

Scope: conversation configuration, invocation, transport, projection, operator
help, tests, metrics ratchet, this task, parent reconciliation and board sync.

## Delivered

Decided (cycle) `extraction.model_tool_acceptance` defaults to `both`.
`native` accepts provider calls only, `text` accepts the existing text
ingress only, and `none` observes both. Sparse endpoint and target tables
override the operator setting. `/config show ... --sources` reports the
winning key. The request plan captures acceptance, source, native view and
the actual provider fields together. A native tool declaration is required
for correlation. Gemini NONE and ignored native calls do not qualify.

Generation projects once before completion and adoption. Suppressed actions
are explained and kept inert. Raw text and calls remain in `llm_call.response`.
Preview shows raw and changed projected content. The setting governs new
ordinary conversation output. Explicit edits and user commands retain their
authority. State and channel packets have their own response rules.

## Reproduction and verification

Use an OpenAI-compatible loopback endpoint and this workspace configuration.

```toml
[capability_advertisement]
profile = "full"
lane = "native"
native_tools = ["echo"]

[extraction]
model_tool_acceptance = "none"
```

Start with `## TOAS:USER` and a request to echo. Return one function call
`c1` for `echo` with `{"text":"native-test"}` and assistant content
````yaml\noperation: echo\nargs: {text: text-test}\n````. Run
`toas step`, append stdout, and run `toas step` again in a fresh process.
Repeat in clean sessions with each mode. The wire sent the same schema
and auto choice. The journal kept both raw proposals and the mode source.
Adoption produced zero tool records for none, one text echo for text, and
one native echo for native or both. Append the result unchanged and ask
a follow-up. Only an eligible native execution returned a correlated
`role: tool` result for c1. Matching text arguments still projected as text.
Direct user YAML echo ran under none.

Verified with fresh CLI processes and captured requests, stdout and journal,
including SSE with explicit live stdout, Gemini NONE, mixed and plain replies,
target overrides, prompt and previews. A native HTTP 400 produced one request.
Changing the configuration to text-callable/text and rerunning issued one
schema-free request. The [parent](../open/260803-tool-intent-ingress-separation.md)
retains the unsolicited live stdout case for explicit streaming under the
unadvertised default. Leave `TOAS_STREAM_STDOUT` unset for captured adoption.

`tests/test_cli_session_commands.py` and
`tests/test_target_coupled_generation_settings.py` cover adoption, correlated
follow-ups, malformed batches, suppressed syntax, source and preview.
`./scripts/check.sh` passed including full coverage and acceptance.

## Release Note

Choose which model actions can stage in ordinary conversation with
`extraction.model_tool_acceptance`, independently of tool advertisement.
Model-call history now records the effective setting and provider tool fields.
