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

**Decided (cycle).** Add an explicit same-route opt-in for ordinary
conversation. Use structured `reasoning_content` from a single completed
ordinary call linked to the aligned assistant turn's canonical ID. Require
the recorded endpoint URL, protocol, and requested model to match the
resolved route. Skip authored edits, fallback output, absent reasoning,
and missing or ambiguous attribution. The default projection stays as
described above. Handoff reduction and cross-route transfer remain open.

**Verified.** Live llama.cpp Qwen rendered structured reasoning as one
thinking block. Fresh CLI runs preserved the original call link on resume
and gave an edited answer a new turn with no linked call. Two fixture
servers accepting the same model name recorded distinct endpoint URLs.

**Unverified.** The CLI replay did not exercise multiple calls linked to
one turn. Cache reuse under the opt-in is also unmeasured. Probe details
are in revisions `a2a024d3` and `3efdeb48`.

## Acceptance

Verify the explicit opt-in on live Qwen. The request and
`toas llm-input --envelope` for the corresponding journal lineage should
agree. Cover the default, edited turns, endpoint changes, and missing or
ambiguous attribution through public seams. Run `./scripts/check.sh`.
