Filed as: 261118-native-tool-response-harvest
FKA:
AKA: native tool harvest; OpenAI tool_calls preservation; native response ingress
Legacy index:

keywords: runtime, implementation, active, correctness, native, ingress
Parent: `260803-tool-intent-ingress-separation`
Related: `260829-canonical-action-ingress-contract`

# Harvest native tool responses into the existing TOAS frontier

Status: Completed 2026-11-18

## Objective

Preserve native function calls from model responses and stage them as ordinary,
visible, editable TOAS requests for the next step. Do not lose call-only or
mixed responses, promote reasoning in place of calls, or execute native and
textual copies of an operation twice.

## Acceptance

- OpenAI JSON and SSE preserve function call ids, names, argument JSON, order,
  and interleaved/fragmented calls through the public model-response API.
- Call-only responses are successful without fabricated answer text; reasoning
  remains separate. Existing text-only and empty-response contracts remain.
- Incomplete/erroring native streams never become executable partial plans.
- Conversation generation projects valid native functions through canonical
  tool-plan normalization into one editable structured frontier. Execution
  remains a separate ordinary step under assistant capability authority.
- Native calls own operation intent in mixed responses. Preserve accompanying
  text as visibly inert content, including any competing textual call blocks.
- Invalid native arguments produce an inspectable non-executable diagnostic;
  no valid prefix of a malformed batch executes.
- Preserve raw native calls and original content in append-only `llm_call`
  evidence, including minimal trace mode and provider call ids. Existing Gemini
  normalized responses enter the same response/projection seam.
- Public-seam regression tests cover response states and ordinary-step execution;
  inspect an actual generated transcript and durable records. Full check gate
  passes with 100% coverage.

## State coverage before implementation

Cross text absent/present with calls absent/present and reasoning absent/present,
for JSON/SSE. Cover fragmented/interleaved indices, completion/error before
call completion, valid/invalid argument objects, multiple calls, mixed competing
text, and subsequent ordinary execution. Assertions: preserved calls equal
provider calls; call-only content stays empty at transport; native calls prevent
reasoning fallback; malformed/partial batches yield no executable requests;
mixed outputs expose only the native batch; generated requests execute once on
the next step and retain durable raw evidence.

## Boundaries

No default prompt changes, alignment experiments, outbound registry/schema
advertisement, hidden execution loop, or provider-native result-message
round-trip. This is an inbound adapter to the existing transcript action lane.
The large experiment remains solely on `codex/action-channel-experiments`.

## Completion evidence

- OpenAI JSON/SSE and the public response seam preserve native function calls;
  interleaved deltas reconstruct in provider index order. Call-only responses
  preserve empty answer text and separate reasoning. Missing/length terminal
  states and stream errors reject partial native batches, including the
  reasoning-parser fallback path.
- Generation stages one canonical structured request batch, preserves mixed
  text in a sized inert output block, and retains original calls/text in
  `llm_call.response` at minimal trace level. Gemini's existing normalized calls
  now survive the same public response seam.
- Public-seam integration tests cover actual ordinary next-step execution,
  assistant result origin, durable audit, malformed batches, competing text,
  multiple requests, and arguments containing nested fences/inert markers.
- Full `scripts/check.sh`: 4,155 unit tests passed, nine skipped, 17 deselected,
  100.00% statement coverage; all 17 acceptance scenarios, Ruff, and mypy pass.
- Actual `python -m toas step` generation and subsequent execution were run in
  disposable workspaces against a deterministic loopback native-response
  server, for JSON and SSE. Each flow made one provider request, staged without
  executing, then recorded exactly one native echo execution. `toas transcript`
  reconstructed the canonical staged content; audit retained `smoke_call_1`
  and the original competing text. This was implementation verification, not
  another model-alignment experiment. No large fixtures were imported.
- Operator inspection: the canonical projection explicitly says requests are
  staged for the next step, displays competing text as inert, and exposes the
  editable request arguments. Original provider ids are diagnostic provenance,
  not execution authority.
- Presentation observation: legacy flat-stdout streaming includes provisional
  answer text before the final canonical projection. Appending that combined
  progress/output stream verbatim can attach the provisional text to the prior
  user turn. Canonical durable assistant content and the typed/final projection
  are authoritative; general flat-stdout presentation repair is outside this
  inbound adapter. No duplicate execution occurred in the inspected flows.

## Allowed write surfaces

`src/toas/llm.py`, model-invocation/runtime projection code, graph audit writing,
associated public-seam tests, focused capability documentation, this task,
the parent task, and generated/manual current-priority workboard sections.

## Planning review

Working copy clean at task start. Roadmap and manual workboard were reviewed;
durable roadmap direction remains current. Native harvesting now precedes more
alignment experiments. Use Engineer skill to claim and implement this task.
