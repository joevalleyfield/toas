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

## KV-cache measurement

**Verified on local Qwen 4 A3B Q8_K_XL, llama.cpp
`b12977-1579b0254` (baseline `f53722e5`).** Same-route replay preserved
the warm prefix and reused part of the previous generated turn in this
ordinary continuation. Both modes answered `19` then `21`. The opt-in
added 19–20 prompt tokens and required seven fewer new prompt token
evaluations per follow-up.

| Mode | Slot | Follow-up prompt tokens | Cached | Newly evaluated |
| --- | ---: | ---: | ---: | ---: |
| `off` | 2 | 500 | 464 | 36 |
| `same_route` | 3 | 520 | 491 | 29 |
| `same_route` | 2 | 519 | 490 | 29 |
| `off` | 3 | 500 | 464 | 36 |

To reproduce, use four separate scratch conversations on one endpoint/model
with full reasoning retention, thinking enabled, non-streaming requests,
`generation.cache_prompt = true`, and `generation.id_slot` pinned for each
conversation. Use a unique first-line marker for each run and the same body
(30 lines with the pattern `Row {i:03d} is synthetic filler for a cache
benchmark.`, numbered 000 through 029, followed by “Think briefly: what
is 14 + 5? Then answer with only the numeral.”). Adopt the first answer and step
“Think briefly: add 2 to your previous answer. Then answer with only the
numeral.” The JSON capture forwarded CLI messages unchanged and set
`reasoning_format = "deepseek"`, `temperature = 0`, and `seed = 42`
equally in both modes. All four first requests were cold (zero cached
tokens). On each follow-up, response `usage.prompt_tokens_details.cached_tokens`
agreed with `timings.cache_n`, and `timings.prompt_n` supplied the new
evaluations. Outbound prior reasoning exactly matched its journal record
only with the opt-in. Stepping preserved submitted transcripts and prior
journal bytes. Raw captures and probe are in
`/private/tmp/toas-cycle-261216-cache-evidence/`.

**Decided (cycle).** Ordinary same-route replay needs no cache repair on this
build and template. Other providers, templates, cache modes, and longer
conversations remain unmeasured.

## Remaining work

Use an explicit `/compact` handoff and `toas session continue --handoff` to
compare the existing handoff with one carrying an operator-reviewed
distillation of eligible reasoning. Use a case where a prior rejected
approach or unresolved constraint matters to the successor's first task.
Check whether the distillation changes that first action and measure the
cold successor request's prompt tokens. Add a runtime capability only if
the trial demonstrates an obligation the current handoff cannot meet.
Cross-route transfer remains open. Opaque items await an endpoint that
requires them.

## Acceptance

- [x] Verify same-route opt-in with live Qwen, envelope parity, and public-seam eligibility controls.
- [x] Measure live KV-cache reuse against `off` for ordinary same-route continuation.
- [ ] Establish whether a distilled handoff helps the operator resume correctly within a smaller prompt budget.
- [ ] Resolve cross-route and opaque provider item obligations.
