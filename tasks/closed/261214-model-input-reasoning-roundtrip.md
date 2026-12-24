Filed as: 261214-model-input-reasoning-roundtrip
FKA:
AKA: model-input reasoning roundtrip
Legacy index:

keywords: historical, feature, reasoning, roundtrip, opaque, projection, responses-api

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

## Resolution

**Decided (cycle).** Plaintext replay is off by default. `same_route`
replays eligible reasoning on OpenAI Chat Completions `chat_messages` when
the endpoint URL, protocol, and requested model match the recorded call.
`cross_route` adds replay from other routes only when the resolved receiving
URL and exact requested model appear in
`llm.wire.reasoning_roundtrip_destinations`. A route alias and a pending
model selection confer no permission. Configuring a receiving route is
explicit consent to send it eligible retained plaintext from the branch.

Both modes require a single successful linked ordinary answer call with
recorded route provenance and nonempty reasoning. Authored or edited turns,
fallback output, and ambiguous calls are excluded. Inline thinking stays out
of the request. Gemini REST and `single_user_blob` omit structured reasoning.
`openai-responses` carries opaque items through faithfully adopted native tool
batches under full retention, independently of plaintext policy.

## Verified evidence

**Cross-route continuation (2026-12-23).** Started with a real Muse-Glimmer
answer on one endpoint, stepped and adopted `/model select qwen`, then ran
`toas step --preview-request-pretty`, `toas step`, and
`toas llm-input <follow-up-id> --envelope`. The authorized Qwen 4 A3B Q8_K_XL
request carried exactly the Muse reasoning retained in the journal. The
preview messages and captured wire agreed, and the envelope displayed the
same reasoning. A subsequent selection of the same Qwen model on a different,
unlisted URL omitted prior reasoning from preview, envelope, and wire. The
models answered `19`, `21`, and `22`. Every step preserved the submitted
transcript and prior journal bytes. See
`/private/tmp/toas-cycle-261223-2156-engineer/final/` for the runnable probe and
captures. In a separate PM control, real Qwen returned `LAGOON-4097` when the
code appeared only in the carried reasoning and `UNKNOWN` with replay off.
See `/private/tmp/toas-cycle-261223-2156-pm/qwen_trial.log`.

**Full check.** 5,775 unit tests passed with 9 skips and 100% statement
coverage. The 17 acceptance cases, timing, Ruff, mypy, workboard, and design
metrics gates passed.

**Same-route and handoff evidence (prior slices).** Live Qwen accepted
same-route replay and agreed with the preview and envelope. In a pinned
llama.cpp KV-cache experiment, replay added 19–20 prompt tokens and saved
seven newly evaluated tokens for the follow-up. Operator-reviewed
distillation using `toas reasoning`, `/compact`, and
`toas session continue --handoff` saved 30.5%–36.5% of cold prompt tokens
and avoided a first-step stall when the standard handoff left a filesystem
constraint open. The existing operator-reviewed workflow covers that intent.

## Acceptance

- [x] Verify same-route opt-in, envelope parity, and eligibility exclusions.
- [x] Measure live KV-cache reuse against `off` for ordinary same-route continuation.
- [x] Verify the operator-reviewed distilled handoff and measure its prompt budget.
- [x] Resolve opaque provider item continuity on adopted `openai-responses` tool batches.
- [x] Verify explicit cross-route plaintext transfer and omission on an unapproved destination.

## Release Note

Operators can opt in to carrying retained plaintext reasoning across model routes.
Cross-route transfer requires the receiving Chat Completions URL and model to be explicitly approved.
