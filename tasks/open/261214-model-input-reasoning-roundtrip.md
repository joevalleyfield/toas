Filed as: 261214-model-input-reasoning-roundtrip
FKA:
AKA: model-input reasoning roundtrip
Legacy index:

keywords: active, feature, reasoning, roundtrip, opaque, projection, responses-api

Parent: `261214-reasoning-lifecycle-contract`
Depends on: `261214-journal-reasoning-retention-and-retrieval`
Related: `261214-journal-reasoning-retention-and-retrieval`

# Model-input reasoning roundtrip

## Intent

Let operators explicitly carry retained plaintext reasoning into later Qwen
requests. The operator also wants to explore distilled reasoning for handoffs.
Opaque provider items have lower priority.

## Contract

Provider reasoning is ancillary to an assistant turn. The visible answer and
its parent determine the branch. Distinct calls can carry different reasoning
for the same turn. A turn alone cannot choose among those calls.

Ordinary projection omits the provider reasoning field and strips inline
`<think>` blocks. If TOAS emits reasoning as the answer and the operator
adopts it, it follows the normal transcript rules. Its call records
`response_content_origin = "reasoning_fallback"`.

## Next slice

**Implemented & verified (same-route opt-in).** Added `llm.reasoning_roundtrip`
(`off` | `same_route`, default `off`). When set to `same_route`,
`resolve_same_route_reasoning_by_message_id` and `project_llm_input_from_messages`
(shared between `resolve_model_invocation` and `toas llm-input --envelope`)
carry structured `reasoning_content` onto ordinary assistant turns linked to a
single completed ordinary answer `llm_call` whose recorded `endpoint_base_url`,
`api_protocol`, and `requested_model` match the resolved route. Authored/edited
turns, `reasoning_fallback` / non-answer origins, absent/blank reasoning,
route/endpoint/protocol/model mismatches, and missing or ambiguous (`>1`
linked calls) attribution remain stripped. Default (`off`) behavior is unchanged.

**Verified.** Live Qwen (`http://localhost:8081/v1`, `qwen4-35b-a3b`) accepted a
2-turn `same_route` request carrying turn-1 `reasoning_content` and returned
turn 2 cleanly; `toas llm-input --envelope` and `toas step --preview-request-pretty`
agreed with the outgoing request messages. Public-seam tests cover all
eligibility, mismatch, ambiguity, HTTP serialization, and CLI `--envelope`
cases.

**Remaining open.** KV-cache reuse under `same_route` opt-in is unmeasured.
Handoff reduction (distilled reasoning), cross-route transfer, and opaque
provider item pass-through remain open for future slices.

## Acceptance

- [x] Implement and verify the explicit same-route opt-in (`llm.reasoning_roundtrip = "same_route"`) on live Qwen, matching `toas llm-input --envelope` and covering default, edited turns, endpoint/protocol/model changes, and missing or ambiguous attribution through public seams.
- [ ] Measure KV-cache reuse under `same_route` opt-in and resolve remaining handoff reduction / cross-route / opaque slices before closure.
