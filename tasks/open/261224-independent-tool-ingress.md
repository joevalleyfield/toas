Filed as: 261224-independent-tool-ingress
FKA:
AKA: model tool acceptance; observation-only; native and text arbitration
Legacy index:

keywords: runtime, implementation, active, contract, config, ingress, provenance

Parent: `260803-tool-intent-ingress-separation`

# Choose which returned actions may stage

Claimed for implementation. At e1a085aa a local OpenAI-compatible response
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
