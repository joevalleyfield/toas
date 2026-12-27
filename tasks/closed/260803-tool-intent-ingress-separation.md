Filed as: 260803-tool-intent-ingress-separation
FKA:
AKA: native tool calling; alternate callable lanes; tool ingress adapters; harness separation
Legacy index:

keywords: runtime, implementation, historical, contract, tooling, native, ingress, harness

Related: `260803-language-exec-fenced-block-lane`; `260412-json-callable-lane-parser-and-policy`; `260803-seed-prompt-composition-study`; `260803-first-failure-plan-recovery`; `260628-gemini-endpoint-discovery`; `171`; `174`

# Tool-Intent Ingress And Harness Separation

Use native calls where the provider supports them and retain text encodings
where the channel is blocked, rewritten or unreliable. Recognition belongs
to the source adapter. Capability, authority, execution, failure recovery
and durable results belong to the shared path. The harness may observe a
production adapter and compare outcomes. Production must never import the
harness for recognition, authority, scheduling or retry policy.

## Contract and current evidence

- The [canonical ingress contract](../closed/260829-canonical-action-ingress-contract.md)
  and [action plan](../closed/260829-action-plan-envelope.md) separate
  normalized names, typed arguments, intentions and ordered groups from
  origin, source spans and requested authority. Provider identity and raw
  evidence stay outside tool arguments. [Assistant candidates](../closed/260829-assistant-candidate-convergence.md)
  and [structured toolsets](../closed/260829-structured-fence-toolset-provenance.md)
  share execution with authored plans. Direct user shell and operator
  commands retain their own authority.
- [Native harvest](../closed/261118-native-tool-response-harvest.md)
  preserves call-only and mixed replies. [Editable views](../closed/261220-separate-operator-llm-and-comms-views-for-staged-tool-calls.md)
  and [safe prose](../closed/261223-unfence-safe-native-tool-call-prose-and-use-minimal-inert-fallback.md)
  keep the operator projection distinct from the wire envelope. Native
  batches stage one editable frontier. A later step executes it and records
  shared requests and results. A subsequent invocation may return those facts
  to the model. A generated proposal grants no permission to execute.
- [Shared advertisement](../closed/261127-share-advertisement-lane.md)
  selects native, text or no tool instruction beside the stable role and
  conversation stance. [Visible tools](../closed/261220-default-native-tools-to-visible-profile-tools-when-lane-is-native.md)
  constrain provider schemas. [Route visibility and repairs](../closed/261224-native-lane-error-guidance-and-route-visibility.md)
  follow the active lane. Existing seed text is authored and can be refreshed.
- [Independent acceptance](../closed/261224-independent-tool-ingress.md)
  implements the operator's 2026-11-27 direction. Advertisement selects
  what is offered. Acceptance selects what stages. Both are recorded with
  source. Native calls, even malformed batches, take priority when enabled.
  A failed request allows an explicit later fallback, never a second
  execution by switching lanes inside one reply.
- [Captured live output adoption](../closed/261224-captured-live-output-adoption.md)
  aligns live LLM stdout streaming with `cli_tool_progress()`: captured non-TTY
  CLI `stdout` suppresses raw provisional deltas even under `TOAS_STREAM_STDOUT=1`
  so captured adoption always produces one generated turn, while interactive
  terminals (`sys.stdout.isatty()`, subject to `ModelToolPolicy.stream_raw_stdout`)
  and typed async/editor callbacks (`on_llm_answer_delta` / `on_projection_delta`)
  retain incremental live feedback.
- [Chat Completions correlation](../closed/261128-native-tool-result-correlation.md),
  [Gemini REST correlation](../closed/261216-gemini-rest-native-result-correlation.md),
  [Responses API](../closed/261222-openai-responses-api-and-native-lane-dogfood.md),
  and [Transcript-authoritative native projection](../closed/261225-transcript-authoritative-native-tool-result-projection.md)
  project native tool results directly from the working transcript's `### RESULT`
  turns across `openai`, `openai-responses`, and `gemini-rest` without requiring
  `events.jsonl` execution-digest matching. Edited or hand-authored results,
  identical repeated attempts and genuinely unrun tails retain native results.
  [Native result attribution](../closed/261227-native-result-attribution.md)
  resolves `/run` against the adopted plan, maps matching retries and their
  promoted suffixes to original IDs, and preserves independent actions and
  diagnostics as text. Changed retries and added instructions can require
  text for the whole batch.
  Omitted batches, mutated assistant plans, unadvertised tools, and non-native
  lanes stay textual. [Retries](../closed/261128-native-verbatim-retry.md) carry
  their own source. Gemini requires the retained thought signature.

### Gemini REST advertisement boundary (2026-12-02)

The [advertisement follow-on](../closed/261202-advertise-gemini-rest-native-tools.md)
replaced the original unsupported-target refusal with explicit native
declarations and AUTO on compatible chat requests. Without schemas the
wire sends NONE. A live Gemini 4 Hydrogen run verified correlated JSON and
SSE follow-ups. Other providers need their own evidence.

## Closure

1. **Shared conformance.** Compare equivalent native, YAML, JSON, toolset,
   XML, executable fence and direct user tasks through production seams.
   Check source, normalized arguments, authority, first-failure policy,
   durable outcomes, next-model projection and blocked-channel behavior.
   Preserve differences in diagnostics and provider metadata. The harness
   records fidelity and transport observations without deciding runtime policy.
   [Continued plan progress](../closed/261225-preserve-continued-plan-progress.md)
   covers interactive YAML, JSON, Python toolsets, direct USER and references.
   Fresh CLI steps with a loopback Chat Completions endpoint verified the
   ordinary stopped sequence across native JSON, mixed and Python views.
   For echo, missing read, echo, correcting the path ran only the read
   and then the suffix. The next request carried the changed plan and both
   completed results as text. Restoring the missing file and adopting the
   unchanged retry retained native IDs for all three results.
   Native schemas expose tool arguments and spill controls. The plan-level
   `continue_on_error` flag has no native argument equivalent.
   [Blocked-channel and authority conformance](../closed/261225-ingress-blocked-channel-and-authority-conformance.md)
   compared blocked native channels (`lane`, `model_tool_acceptance`, empty
   `native_tools`, HTTP 400 fallback), equivalent text encodings (`yaml`, `json
   exec`, `python exec toolset=toas`, XML `<tool_call>`, `bash exec`, `python
   exec`), assistant grants (`.toas/policy.py` and allowlist), `/run` /
   `/run --bounded`, `toas flip-view`, and explicit `USER` / `CONTROL` authority
   across fresh CLI steps, fixing `TOAS:CONTROL /run` `command_request`/
   `command_result` durability and `toas flip-view` parity for auto-staged and
   `.toas/policy.py` disallow frontiers. Harness-level multi-lane parity
   certification remains conditional on a concrete gap or consumer.
2. **Adapter boundary.** The registry supplies one argument schema per tool.
   `native_tool_advertisement.py` adapts it to each provider. The original
   response and provider IDs remain in `llm_call`, while normalized calls
   enter the same plan execution and result recording path as authored tools.
   The harness observes provider behavior. Runtime recognition, authority,
   scheduling and retry decisions use production adapters.

Verified on `cc8ab321` with fresh CLI steps and a loopback Chat Completions
endpoint. A failed read retained its error after an independent shell write.
The write occurred once and its result stayed with the command. An invalid
JSON `p2` preserved the selector error. Mixed-view `p2` updated only the
second call. Matching retries returned the completed suffix under its own ID.
Changed reads and added instructions remained visible in text. Public tests
also cover Responses and Gemini REST. The existing conformance cases satisfy
this contract. Future provider or harness work needs a specific failing
workflow or consumer. State packets and inline channels have separate contracts.

## Release Note

Native and text tool calls share execution and recovery. Operators can
configure which calls to offer and accept independently, and inspect how
the adopted transcript maps results to provider call IDs.
