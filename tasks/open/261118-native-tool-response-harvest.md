Filed as: 261118-native-tool-response-harvest
FKA:
AKA: native tool harvest; OpenAI tool_calls preservation; native response ingress
Legacy index:

keywords: runtime, implementation, active, correctness, native, ingress
Parent: `260803-tool-intent-ingress-separation`
Related: `260829-canonical-action-ingress-contract`

# Harvest native tool responses into the existing TOAS frontier

Status: Ready; next implementation priority selected by the operator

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

## Allowed write surfaces

`src/toas/llm.py`, model-invocation/runtime projection code, graph audit writing,
associated public-seam tests, focused capability documentation, this task,
the parent task, and generated/manual current-priority workboard sections.

## Planning review

Working copy clean at task start. Roadmap and manual workboard were reviewed;
durable roadmap direction remains current. Native harvesting now precedes more
alignment experiments. Use Engineer skill to claim and implement this task.
