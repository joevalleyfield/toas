Filed as: 260803-tool-intent-ingress-separation
FKA:
AKA: native tool calling; alternate callable lanes; tool ingress adapters; harness separation
Legacy index:

keywords: runtime, decomp, inception, contract, tooling, native, ingress, harness

Related: `260803-language-exec-fenced-block-lane`; `260412-json-callable-lane-parser-and-policy`; `260803-seed-prompt-composition-study`; `260803-first-failure-plan-recovery`; `260628-gemini-endpoint-discovery`; `171`; `174`

# Tool-Intent Ingress And Harness Separation

Completed child: `261118-native-tool-response-harvest` implements inbound native
response preservation and projection into the existing editable TOAS frontier.
Selected 2026-11-18 ahead of further alignment experiments. Outbound schema
advertisement and native result round-tripping remain separate parent scope.
Active follow-on (2026-12-24) -> closed: `261224-native-lane-error-guidance-and-route-visibility`
aligned invalid-argument repair hints and execution/channel visibility with global
and route-coupled `[llm.wire.native_lanes]`.

Separate native provider tool calling, TOAS text-callable alternatives, shared
step/runtime semantics, and harness observation so any supported calling lane
can be selected without forking capability behavior or turning the harness into
production policy.

This is a requirements parent. It owns the canonical ingress boundary and the
shared-path guardrails, not the implementation of every individual
syntax or provider.

Active child: [Independent tool ingress](261224-independent-tool-ingress.md) owns ordinary conversation acceptance and advertisement evidence.

## Motivation

Native provider tool calling is the extreme happy path when a backend exposes
it faithfully. TOAS originated in environments where that channel was blocked,
rewritten, or captured by hidden provider policy, so its YAML/action and direct
shell lanes remain essential.

The desired architecture does not choose one history and discard the other:

- use native calling when it is genuinely available and reliable;
- retain multiple text/transcript call encodings for blocked or hostile paths;
- preserve TOAS's visible, one-layer-at-a-time step interaction regardless of
  how tool intent entered the runtime;
- keep model/provider probing and conformance measurement in the harness,
  orthogonal to production semantics.

## Separation Model

```text
model/provider or user surface
        |
        v
intent ingress adapter
  - native provider tool_calls
  - YAML / JSON structured fence
  - toas-tool call expression
  - executable language fence
  - direct user $ / slash intent
        |
        v
canonical ToolIntent / ToolPlan
        |
        v
origin + effective authority resolution
        |
        v
shared capability validation / execution
        |
        v
durable request/result facts
        |
        v
lane-appropriate transcript + next-model projection
```

Alongside, not inside, that path:

```text
harness
  - sends/records provider requests
  - captures raw responses
  - invokes or observes ingress adapters
  - compares normalized intent/results
  - reports capability and fidelity
```

The harness never decides production authority, frontier meaning, retry,
execution success, or which lane is active for an ordinary session.

## Current Repo Evidence

### Native transport is partially represented

- `src/toas/llm.py::BackendResponse` already has optional `tool_calls`.
- `GeminiRESTDriver` normalizes Gemini `functionCall` parts into an
  OpenAI-shaped `tool_calls` list in streaming and non-streaming responses.
- `OpenAIDriver` preserves native calls in JSON and streaming responses,
  including fragmented/interleaved function calls. Call-only responses are
  accepted without fabricating text or promoting reasoning.
- OpenAI-compatible conversation requests can advertise operator-selected
  registry tools through the provider request fields. A provider-neutral
  schema input on `LLMDriver.call` remains open.
- The public response API carries `tool_calls` to conversation generation,
  which stages native functions through the existing editable structured lane.
  Mixed accompanying text is visible but inert; malformed batches stage no
  requests. Raw calls and original text remain in durable `llm_call` evidence.
- Native result-message projection remains open. Subsequent calls use
  ordinary TOAS transcript/result context.

Inbound native calls now have a transport-to-frontier path. Complete
provider-native schema/result round-tripping remains open parent scope.

### OpenAI-compatible request and result trace (2026-11-26)

The live llama.cpp/Qwen capture in `3de59d2d` on
`codex/action-channel-experiments` is the provider reference. Inspect
`docs/experiments/261117-action-channels/results/base-native-auto-json.request.json`
and its corresponding `.wire.txt` with `jj file show -r 3de59d2d <path>`.
The request supplied one `probe_echo` definition and `tool_choice: auto`.
The endpoint returned a call-only JSON response with `finish_reason:
tool_calls`, one call ID, and arguments `{"text":"CHANNEL_7"}`. The live
`switch-native-bash-auto-failure-2` request at that revision also shows two
assistant call envelopes paired with `role: tool` messages by ID. Its result
shows HTTP 200 and the requested Bash fence. Those tool messages held
simulated observations. The experiment did not execute operations.

Replayed the captured JSON over localhost through three real `toas step`
invocations in a disposable workspace. The replay substituted only the callable
name `echo` for the experiment-only `probe_echo` in the first response. A
deterministic text reply completed the follow-up request. Inspected step stdout,
both HTTP requests, and the append-only journal at full trace level:

| Transition | Observed in TOAS |
| --- | --- |
| Initial user turn to model request | One HTTP request with one user message. Both `tools` and `tool_choice` were absent. This is the first missing transition relative to the native-auto capture. |
| Captured response to editable frontier | Step 1 printed `[READY] native tool calls: 1 request(s) staged for the next step.` and an editable YAML plan. The first `llm_call` retained the original call ID. No tool request or result was recorded. |
| Editable frontier to shared execution | Step 2 recorded exactly one related `tool_request` and `tool_result`, and printed `[OK] echo: CHANNEL_7`. Both tool records relate to the assistant message. They carry no individual provider call ID. The HTTP request count stayed at one. |
| Explicit user follow-up to next model request | Step 3 sent user, assistant, user. The staged YAML was assistant text and the result was user text. The request lacked both the assistant `tool_calls` envelope and a correlated `role: tool` message. |

The replay checks TOAS behavior with a historically observed call shape. It
does not establish that the live endpoint emits native calls on TOAS's current
unadvertised request or that it interprets TOAS's text result projection as a
native continuation. The replay assertions verified both HTTP requests and the
ordered call/request/result/call journal sequence. The focused native
driver and generation tests passed (32 tests).

#### Acceptance for the next native slice

- Start with one OpenAI-compatible `chat_messages` endpoint and one harmless
  typed registry operation. In an explicitly selected native test or session,
  inspect the first real request and its audit evidence for the effective
  schema and advertisement selection. Verify equivalent JSON and SSE request
  shaping.
- Filter the advertised set by the effective capability visibility and test
  an excluded tool. Default/text-only sessions must continue to send no native
  schemas or tool-choice controls. Keep authority checks in shared execution.
- Preserve one generation step and a separate executable frontier step. To
  verify the full native workflow, inspect a subsequent request accepted by
  the endpoint with the assistant call envelope and exactly one native tool
  result matched to its call ID from shared durable facts.
- Establish the identity rule for an edited plan, an omitted operation, and a
  repeated or branched occurrence before projecting results natively. Test that
  edits cannot send an unrelated result under an original provider call ID.

Operator direction, 2026-11-27: make advertisement configurable independently
of accepted lanes. Start by testing explicit native advertisement on the local
model. A live provider accepting TOAS-generated correlated results remains a
separate round-trip milestone.

The [native echo advertisement child](../closed/261127-native-echo-advertisement.md)
verified the first opt-in OpenAI-compatible request on the local model in
JSON and SSE. The [native tool selection follow-on](../closed/261127-select-native-tools.md)
generalized that probe to a configured list of visible registry tools and
verified `read_file` on the same local endpoint. Define provider-call identity
for edited, omitted, repeated or branched operations before projecting
correlated results.

### Native call occurrence and result selection (2026-11-27)

Replayed the captured Qwen JSON response through actual `toas step`
commands with local `echo` and `read_file` fixtures. Inspected stdout,
the durable journal, and the next request.

| Case | Observed |
| --- | --- |
| Unchanged plan | The model-call payload identifies the generated assistant message. The request and result share that message ID. No execution or operation occurrence ID is recorded. |
| Edited arguments or omitted plan | The edited assistant message is a sibling of the generated message. A surviving call runs on the sibling, and a completely omitted plan emits no tool facts. The sibling has no model call. |
| Identical calls | A batch with distinct provider IDs and identical arguments executes in order and prints two operation positions. Removing one call yields a sibling with one result. The surviving call's provider ID cannot be inferred from its name and arguments. |
| Repeated execution | Stepping twice without adding the first RESULT runs the same read twice. After the fixture changed, both contents were durable under the same assistant ID and visible result handle. Pasting only the first result into the transcript sent that first content on the next text-projected request. Journal recency would select the wrong result. |
| Failure with remainder | Success and failure printed before the remainder was staged. The [journaling fix](../closed/261128-journal-assistant-recovery-attempt.md) retains both attempts on the original assistant message and leaves the unexecuted item without a result. Replaying the visible retry after supplying the missing file exposed an independent syntax gap. The extracted JSON object ends with a trailing comma and the next step generated a response instead of retrying the read. |

The [verbatim retry child](../closed/261128-native-verbatim-retry.md) closed
the syntax gap. A live replay confirmed that adopting the generated retry
executes the repaired read without a second model request, then promotes
the inert remainder for a separate step.

#### First correlation slice

- Keep provider provenance scoped to the original durable generated assistant
  message and its ordered provider call position. Within a complete unchanged
  batch, identical requests with distinct nonempty IDs retain their separate
  positions. Treat duplicate or missing provider IDs as ineligible for native
  projection.
- Record the execution occurrence and each attempted operation position in
  the shared execution path. Require an exact ordered match against the
  generated batch, including argument types. A provider ID identifies a
  proposal. It does not select an execution attempt or confer authorization.
- An edited, reordered, or shortened staged plan on a sibling can execute
  normally and stay textual. An untouched source copied as a new message or
  a retry introduced by recovery likewise carries no original provider ID.
- First wire verification should use one complete outcome batch whose
  occurrence is unambiguously present on the active transcript and lineage.
  Verify the original assistant call envelope and exactly one durable result
  per provider ID in JSON and SSE with the local endpoint. Keep text
  projection for legacy journals without occurrence evidence, incomplete
  batches, and any unresolved repetition or branch ambiguity.
- When support for repeated executions is needed, prefer selecting the
  occurrence actually adopted into the active transcript. First or latest
  journal result defaults can disagree with that transcript. If adoption
  cannot be resolved from existing evidence, an explicit occurrence selector
  is a product choice. It does not gate the complete single-attempt slice.

The [native result correlation slice](../closed/261128-native-tool-result-correlation.md)
verified the complete single-attempt path on local Qwen in JSON and SSE.
When the original assistant turn remains on the working lineage and the
currently advertised names cover its batch, the next model request can pair
each call ID with its unchanged adopted result. Repeat-attempt selection,
other provider result envelopes, and broader cross-lane conformance remain
open.

#### Gemini REST advertisement boundary (2026-12-02)

Eleven fresh `toas step` processes against loopback fixtures compared Gemini
REST JSON and SSE with an OpenAI-compatible JSON control. All used
`chat_messages`, the full capability profile, and `native_tools = ["echo"]`.
The request/response captures, stdout, stderr, and step-by-step journal
snapshots are in `/private/tmp/toas-gemini-rest-cycle.gMDL8f`.

| Scenario | Wire and transcript evidence |
| --- | --- |
| Gemini REST, explicit `lane = "native"`, JSON and SSE | Step exited 1 before any HTTP request. Stderr cited the OpenAI-compatible target requirement. The durable failed `llm_call` recorded the selected lane, config provenance, and empty request fields. |
| Gemini REST, lane omitted, JSON and SSE | The first request contained neither `tools` nor `toolConfig`. A fixture `functionCall` normalized into `llm_call.response.tool_calls` with a TOAS-generated ID and staged one editable YAML `echo`. Appending that turn and stepping produced one successful RESULT and one request/result pair in the journal, with no additional HTTP request. Adopting the result verbatim and adding a user question produced a second HTTP request. Its `user`, `model`, `user` contents carried only text parts, including the staged YAML and echo RESULT. |
| OpenAI-compatible JSON, explicit `lane = "native"` | Initial and follow-up requests each advertised exactly `echo` with `tool_choice: auto`. The same three-step workflow sent the fixture call ID on both the assistant call and correlated tool response in the follow-up. |

The first missing Gemini REST transition is outbound advertisement. The
invocation builder only resolves native schemas for OpenAI-compatible chat
requests, and the Gemini REST request converter currently emits text parts.
Inbound staging and explicit execution already work for the replayed
`functionCall` in JSON and SSE.

Bound the next implementation slice to native advertisement. With an
explicit native lane and eligible visible tools, both Gemini REST request
modes should carry the selected function declarations and selection behavior,
and the `llm_call` should record the actual outbound fields and their config
source. Verify that hidden tools and non-native lanes emit no declarations,
an ineligible explicit selection fails before HTTP, the OpenAI-compatible
wire stays the same, and a replayed inbound call stages without execution
until the next explicit step. Keep Gemini result correlation separate. It
needs evidence of the provider metadata required to send a native call and
response pair from one unchanged adopted result, then a live provider run
that accepts that pair. This loopback probe establishes TOAS wire behavior
without a live Gemini selection or acceptance result.

The [advertisement follow-on](../closed/261202-advertise-gemini-rest-native-tools.md)
verified the implementation through JSON and SSE loopback. The live check below
establishes provider acceptance, staged execution, and the provider metadata
required for native result correlation.

#### Live Gemini REST advertisement and correlation probe (2026-12-17)

Ran fresh `toas step` processes (`TOAS_RPC_MODE=off`) against live
`https://generativelanguage.googleapis.com` (`provider = "gemini-rest"`,
`transport_mode = "chat_messages"`, `profile = "full"`, `lane = "native"`,
`native_tools = ["echo"]`) in disposable workspaces for both JSON
(`streaming_mode = "disabled"`) and SSE (`streaming_mode = "enabled"`).

- **Model availability**: `gemini-2.5-flash` and `gemini-2.5-flash-lite`
  returned HTTP 404 (`no longer available to new users`). `gemini-3.5-flash-lite`
  accepted the raw `tools`/`toolConfig` payload without `thinkingConfig`, but
  returned HTTP 400 (`Request contains an invalid argument.`) under TOAS's
  default `thinking_mode = "disabled"` (`generationConfig.thinkingConfig.thinkingBudget = 0`).
  `gemini-4-hydrogen` accepted TOAS's default configuration directly in both
  JSON and SSE.
- **Live `toas step` verification (`gemini-4-hydrogen`, JSON and SSE)**:
  1. Step 1 sent `tools[0].functionDeclarations[0]` (`echo` with
     `parametersJsonSchema`) and `toolConfig.functionCallingConfig.mode = "AUTO"`,
     recorded both outbound fields and config provenance in `llm_call`, and
     received a native `functionCall` for `echo`. TOAS staged one editable YAML
     plan (`[READY] native tool calls: 1 request(s) staged for the next step.`)
     without executing it or writing tool records.
  2. Step 2 executed the staged plan locally with zero HTTP requests, wrote one
     `tool_request`/`tool_result` pair, and emitted `[OK] echo: ...`.
  3. Step 3 adopted the result verbatim with a follow-up user turn, sent a
     second `llm_call` (text-projected history with the same `echo`
     declaration), and `gemini-4-hydrogen` returned the echoed value directly
     in prose.
- **Raw wire metadata and native correlation rules (`gemini-4-hydrogen`)**:
  Direct JSON and SSE captures of the same payload showed each `functionCall`
  part carries both a provider call ID (`part.functionCall.id`, e.g.
  `call_<numeric>`) and a sibling opaque `part.thoughtSignature` string (even
  with `thinkingBudget = 0`), alongside top-level `modelVersion` and
  `responseId`. In SSE, chunk 0 carried the `functionCall` + `thoughtSignature`
  part and chunk 1 carried an empty text part with `finishReason: "STOP"`.
  `GeminiRESTDriver` currently drops `part.thoughtSignature`, replaces
  `functionCall.id` with a synthetic local `call_<monotonic>_<idx>`, and leaves
  `actual_model` unset.

| Follow-up native correlation probe (`gemini-4-hydrogen`, JSON) | Result |
| --- | --- |
| Verbatim `model` part (`functionCall` with provider `id` + `thoughtSignature`) + `user` `functionResponse` (`name`, matching `id`, `response`) | HTTP 200; model answered from the tool result. |
| `model` `functionCall` with provider `id` but `thoughtSignature` omitted + `user` `functionResponse` | HTTP 400 (`INVALID_ARGUMENT`): `Function call is missing a thought_signature in functionCall parts.` |
| `model` `functionCall` with `thoughtSignature` preserved, `id` omitted on both sides (or matching synthetic `id` on both sides) | HTTP 200 in the single-call case. |

For the next Gemini native result correlation slice, `GeminiRESTDriver` and
durable `llm_call` evidence must preserve per-call provider metadata —
specifically `part.thoughtSignature` (hard-required by Gemini to avoid HTTP 400
on native `functionCall` replay) and `functionCall.id` (for multi-call
correlation) — before projecting `functionCall`/`functionResponse` pairs on
subsequent turns.

The [Gemini REST native result correlation follow-on](261216-gemini-rest-native-result-correlation.md)
implemented `modelVersion`, provider `functionCall.id`, and `part.thoughtSignature`
preservation in `GeminiRESTDriver` (JSON and SSE) and durable `llm_call` records,
enabled native result correlation for explicit Gemini REST native lanes, and
verified live HTTP 200 correlated follow-ups on `gemini-4-hydrogen` in both JSON
and SSE modes alongside deterministic unit/wire tests.

### Alternate ingress and shared execution already exist

- `src/toas/graph.py::normalize_tool_plan` owns canonical callable aliases,
  arguments, intention, and basic plan validation after YAML deserialization.
- `src/toas/runtime/intent_arbitration_edges.py` already orders multiple textual
  intent candidates.
- `src/toas/tools_cluster/registry.py` owns capability validation/dispatch.
- `src/toas/tools_cluster/execution.py` owns shared plan execution.
- Direct user shell intent and assistant-addressable shell capability already
  prove that equivalent operations can enter different authority contexts
  while retaining related result shapes.

### Harnesses currently probe, but do not own, semantics

- `src/toas/llm_harness.py` probes provider behavior, structured output, and
  protocol collisions and records raw/normalized observations.
- `docs/protocol-notes.md` correctly labels those observations non-normative.
- `src/toas/acceptance_harness.py` exercises operator behavior through external
  runs but should not become an alternate runtime implementation.

The architectural risk is not current harness overreach so much as future
pressure to put native/text lane translation into whichever harness first
needs to compare them.

## Canonical Tool Intent

Define one provider- and syntax-neutral intent shape sufficient for all ingress
adapters. At minimum it needs:

- callable name;
- normalized arguments;
- optional intention;
- ordered-plan position and grouping identity;
- origin role and ingress lane;
- source location or provider call identity;
- authority context requested, without granting it;
- provider-native metadata needed for result round-trip, such as call id;
- raw-source reference for diagnostics/audit without making raw syntax
  execution truth.

The current normalized `{"tool_name": ..., "args": ...}` shape is the starting
point, not necessarily the final domain object. Provider call identity and
source/provenance must not be smuggled into tool arguments.

Ingress adapters may produce different diagnostics, but equivalent valid calls
must converge before capability validation and execution.

## Ingress Adapter Contract

Each adapter owns only:

- recognizing its source envelope/body;
- parsing/deserializing it;
- preserving source identity and raw diagnostic context;
- normalizing into canonical `ToolIntent` / `ToolPlan`;
- reporting ambiguous or invalid source without executing it.

Adapters do not own:

- capability implementation;
- effective authorization;
- tool plan scheduling or first-failure behavior;
- durable result semantics;
- activity terminality;
- provider retry policy;
- transcript/history ownership.

## Native Provider Tool Calling

### Outbound advertisement

- Translate the effective live TOAS capability registry into provider-native
  tool schemas at the Model Invocation edge.
- Respect capability profiles, hidden tools, effective policy, and provider
  schema limitations.
- Record the exact schemas and native-tool selection policy sent in `llm_call`
  evidence.
- Keep the provider translation derived from the same registry truth used by
  textual capability guidance.

### Inbound normalization

- Normalize provider-native calls into canonical intents with stable provider
  call ids and origin metadata.
- Support tool-call-only responses without requiring fabricated assistant text.
- Handle native calls plus assistant text without losing either surface.
- Define deterministic conflict behavior when one response contains both
  native calls and text that itself parses as a TOAS callable lane; never
  execute both accidentally.
- Preserve provider-specific raw response material for diagnostics while
  keeping provider shapes out of capability execution.

### Tool results back to the model

- Preserve call ids/names needed to project shared `tool_result` facts into
  provider-native tool-result messages on a later model invocation.
- Native result projection is a Model Invocation adapter over durable/shared
  results, not a second result store.
- Native request/result envelopes may be omitted from the human transcript when
  a clearer TOAS projection exists, but they must remain inspectable.

## Preserve TOAS Step Interaction

Native tool calling must not silently introduce a hidden provider-style agent
loop.

The intended turn shape remains:

1. one model invocation produces conversation, synthesis, or tool intent;
2. TOAS records/projects that consequence;
3. one later `toas step` resolves the next layer—such as executing the tool
   plan;
4. results become durable facts and projected transcript content;
5. another step may invoke the model with those results.

Whether a narrowly configured convenience surface eventually collapses these
steps is a separate orchestration policy. Native calling itself does not own
looping.

## Tool Lane Configuration And Fallback

Resolve two independent settings for model-facing tool use:

- **Acceptance** controls which model output lanes may stage assistant tool
  intent. Multiple lanes can be enabled at once, with deterministic
  single-winner arbitration for mixed responses. Disabling a lane prevents
  staging through that lane. Direct operator commands retain their own
  authority and selection rules.
- **Advertisement** selects the surface on which TOAS offers tools to the
  model, such as provider-native schemas, textual instructions for a selected
  lane, or no advertisement. The existing capability profile and visibility
  settings determine which tools can be advertised on that surface.

| Advertisement | Accepted lanes | Expected behavior |
| --- | --- | --- |
| None | Native | An unsolicited native response can stage a call. |
| Native schemas | None | Send schemas for observation. Model output cannot stage a tool call. |
| Native schemas | Native and YAML | Teach native calling. Either enabled lane can stage, subject to mixed-response arbitration. |
| YAML guidance | YAML | Teach and accept YAML. Native output cannot stage through the native lane. |

These cases define independent behavior. Keep current acceptance defaults and
leave native advertisement opt-in for the first slice. The implementation
brief owns exact keys and the inventory of model-origin lanes.

Requirements:

- record the effective advertisement and acceptance settings and their
  provenance in model-call evidence;
- do not infer native availability merely from provider name;
- do not silently fall back after a response in a way that duplicates an
  already emitted call;
- allow native request failure to produce an explicit later retry/fallback
  decision rather than mutating the in-flight call shape invisibly;
- keep blocked-channel profiles free to avoid collision-prone words and native
  schemas entirely;
- let a reliable provider use the native happy path without still entraining it
  to emit YAML.

## Prompt Recomposition Boundary

Seed/prompt composition should follow the selected advertisement surface:

- native profile: role/stance plus provider-native schema advertisement; omit
  `no-provider-tools` and text-call few-shots unless needed as fallback;
- text profile: choose YAML/JSON/`toas-tool`/executable-fence activators and
  retain provider-deconfliction guidance;
- conversation-only profile: omit both tool advertisements while preserving
  the conversation/synthesis stance;
- transport-resilient text profiles may teach structural or unusual activators
  without changing runtime authority.

This may require the default template to separate stable stance layers from
lane-specific protocol/constraint layers more clearly than it does today.

### Advertisement settings and shared seed

Operator direction, 2026-11-27: make the prompt structure consistent across
advertisement lanes and streamline the settings that choose a lane. Keep
response acceptance independent.

Baseline evidence: `toas prompt default` in three disposable workspaces
rendered a tool catalog, text-callable protocol, and examples for
`prompt.ingress = "text-callable"`. The `native` and `none` renders were
byte-identical, and both still instructed the model to use local operations.
Separately, the OpenAI-compatible request builder reads `native_tools`
without consulting `prompt.ingress`. A caller can therefore teach the text
protocol while offering native schemas, or suppress textual tool guidance
while still offering them in conversation-only mode.

The [shared advertisement lane](../closed/261127-share-advertisement-lane.md)
uses `capability_advertisement.lane` to select `text-callable`, `native`,
or `none` for both prompt rendering and the conversation request. The
profile, hidden tools, and native registry-name selection remain capability
filters. With the new setting absent, TOAS honors shipped
`prompt.ingress`, `native_tools`, and `native_echo` combinations during
migration, including configurations with text guidance and native schemas.

Compose one ordered seed from shared role and conversation/synthesis
blocks, the selected lane's protocol and examples, then the output profile.
Keep operational instructions with the lane that offers the capability.

| Explicit selection | Seed | Conversation request |
| --- | --- | --- |
| Text-callable | Teach the selected text template's syntax, including the existing fence variant. | No native schemas or tool choice. |
| Native | Teach the native action channel without text-call examples or generic provider-tool prohibitions. | Offer the visible configured schemas on a compatible transport. |
| None | Shared stance and conversation/synthesis guidance without tool instructions. | No native schemas or tool choice. |

An explicit native selection with an incompatible transport or no visible
selected tools explains the reason and stops before sending the request.
Changes govern future renders and requests. Existing transcript prompt text
stays editable and may require an explicit refresh if the operator changes
lanes mid-session.

The default and fence seeds matched through the CLI, slash prompt,
bootstrap, and continuation. Captures verified native schemas and source
evidence in JSON and SSE. Tests covered legacy configuration, an unsupported
native target, and an unsolicited response. Correlated native results
remain a follow-on.

## Harness Boundary

Create conformance scenarios that can be applied across ingress adapters while
keeping harness code outside semantic ownership.

The harness may:

- declare a scenario's logical tool intent and expected result;
- send native schemas or text prompts through a selected provider/adapter;
- retain raw request, raw response, normalized intent, execution/result
  observations, timings, and provider identity;
- compare native, YAML, JSON, call-expression, and executable-fence fidelity;
- characterize proxies that strip or rewrite activators;
- report unsupported capabilities and expectation failures.

The harness must not:

- contain the only parser/normalizer for a production lane;
- synthesize semantic success when runtime evidence is absent;
- execute tools through a harness-only authority path;
- choose ordinary session ingress mode;
- own prompts, provider retries, step scheduling, or durable records.

Production adapters should be callable by the harness; production must not call
into harness modules.

## Shared-Path Guardrail Matrix

For representative tools and plans, guard the shared path while keeping
recognition and provider details lane-specific:

| Concern | Shared after ingress | Lane/provider-specific |
| --- | --- | --- |
| Tool name and arguments | yes | source spelling/schema |
| Capability validation | yes | parse/deserialization diagnostics |
| Effective authority | shared resolver | origin evidence/requested context |
| Execution and first-failure policy | yes | source-span/restaging syntax |
| Durable request/result facts | yes | provider call id/raw envelope metadata |
| Human transcript projection | shared semantic facts | ergonomic lane rendering |
| Next-model result projection | shared source facts | native tool message vs text result context |
| Harness expectations | shared logical scenario | raw transport/provider observations |

The matrix is a boundary guide, not a runtime equivalence relation. Shared
implementation is the primary protection; tests should catch a lane bypassing
the shared seam, changing authority by syntax, or creating a hidden loop.

## Acceptance Criteria

- [ ] One canonical tool-intent/plan contract represents native calls and every
  implemented text/direct-user lane without provider fields leaking into tool
  arguments.
- [ ] Ingress adapters stop at recognition/parsing/normalization and share
  capability validation, authority, execution, failure, and durable result
  semantics.
- [ ] The provider driver contract can accept effective tool definitions and
  return tool-call-only or mixed text/tool responses losslessly.
- [ ] OpenAI-compatible and Gemini-native call responses normalize to the same
  canonical intent shape, including stable call identity.
- [ ] Provider-native results can be projected back on a later invocation from
  shared durable result facts.
- [ ] Native calling preserves visible TOAS step boundaries and does not create
  an implicit internal agent loop.
- [ ] Advertisement and acceptance are independently configurable and carry
  provenance. Mixed output or fallback cannot execute an operation twice.
- [ ] Prompt composition can select native, text, or no-tool profiles while
  sharing the stable role/conversation/synthesis stance.
- [ ] Boundary/guardrail scenarios prove that native and alternate lanes enter
  the shared normalization, authority, execution, and durable-result seams
  without putting production parsers, authority, or execution inside a
  harness module.
- [ ] Model-call audit evidence records effective tool schemas, advertisement,
  accepted lanes, raw/normalized response shape, and relevant provider identity.
- [ ] Existing blocked-native-channel operation remains fully supported.

## Non-Goals

- Requiring native tool calling from every backend.
- Retiring YAML, JSON, direct shell, executable fences, or other resilient
  alternates when native calling works.
- Hiding repeated model/tool execution behind an automatic loop.
- Letting provider schemas or harness fixtures become capability authority.
- Flattening all lane-specific diagnostics and projections into one lowest-
  common-denominator text format.
- Treating a provider-advertised feature as proven working without observation.

## Likely Follow-On Split

1. Canonical `ToolIntent` / `ToolPlan` domain contract and ingress adapter port.
2. Provider-neutral tool-schema advertisement input on `LLMDriver`.
3. OpenAI and Gemini native request/response normalization parity.
4. Runtime consequence path for native tool-call frontiers and mixed outputs.
5. Native tool-result message projection from shared durable results.
6. Explicit ingress-mode policy, provenance, and fallback/arbitration.
7. Prompt-template profile separation for native/text/no-tool modes.
8. Cross-lane harness scenario schema and conformance reporting.

Open bounded children only after the canonical object and step-state transitions
are fixed enough that each slice has one owner and test story.

## Allowed Write Surfaces

- this task file and mechanically generated `tasks/WORKBOARD.md` sections
- related requirements tasks for relationship/profile corrections
- follow-on task artifacts opened from the requirements decisions

## Required Completion Evidence

- current native-tool request/response/runtime trace;
- canonical tool-intent schema and state transition examples;
- native/text/direct-user ingress ownership matrix;
- lane selection and mixed-output arbitration table;
- TOAS step sequence for a native tool call and result round-trip;
- harness dependency-direction rule plus representative shared scenarios;
- bounded follow-on task graph with allowed write surfaces and tests.

## Operator Input Welcome

Useful additions include a preferred native-call step projection, providers
where native calling is genuinely reliable, examples of blocked or rewritten
native channels, desired lane-selection controls, and existing harness artifacts
that should become shared conformance scenarios.
