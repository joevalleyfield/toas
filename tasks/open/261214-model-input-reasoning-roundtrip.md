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

Enable explicit roundtripping and/or handoff-style reduction of unencrypted model reasoning (e.g. Qwen `reasoning_content` now retained in `events.jsonl`), while keeping the representation compatible with future opaque provider items.

## Context & Motivation

Ordinary model-input projection strips inline `<think>...</think>` blocks and omits the provider `reasoning_content` field. The journal retains that field by default. A reasoning-only stream can promote reasoning to visible assistant content, which follows transcript projection when adopted. The journal labels its provenance as `llm_call.payload.response_content_origin = "reasoning_fallback"`.

[Operator 2026-12-13] Commercial opaque/encrypted reasoning items are low priority; the real interest is **roundtripping unencrypted thoughts (e.g. Qwen)** and/or **reducing them handoff-style** — either inside full context, out of full context (e.g. during compaction/handoff), or in the original turn via prompt instructions.

## Candidate Mechanisms (to evaluate / choose)

1. **Direct / windowed plaintext roundtrip:** An explicit `generation.reasoning_roundtrip` policy (`strip` default | `include` | `recent_n`) that re-injects retained `reasoning_content` from `llm_call` into projected assistant messages (as `<think>...</think>` or message `reasoning_content`, depending on endpoint/chat-template expectations), optionally bounded to the last *N* turns to control token growth.
2. **Handoff-style / distilled thought carry-forward:** Feed retained `reasoning_content` into compaction/handoff (or an out-of-band reducer) so the successor or next turn inherits compact decision/hypothesis rationales without carrying raw multi-thousand-token scratchpads.
3. **In-turn via instructions:** Prompt-level guidance asking the model to emit a compact rationale/working-model block in its visible answer (analogous to TOAS's intention tail) so key reasoning survives projection with zero transport changes.
4. **Future compatibility (non-blocking):** Keep the policy enum and `llm_call` schema open to `preserve_opaque` / `reasoning_items` without letting commercial opaque endpoints gate local plaintext work.

## In Scope

- [ ] Define the explicit roundtrip policy axis (default `"strip"` preserved for safety) and decide which of the mechanisms above (direct/windowed roundtrip, handoff-style reduction, or both) to ship first.
- [x] Compare structured and inline assistant reasoning on the active Qwen chat template and measure the changed prompt prefix. Actual cache reuse remains to be measured for a configured slice.
- [ ] Account for `content_origin != "answer"` reasoning-only fallback turns so they are handled explicitly under `"strip"` and `"include"`.
- [ ] Implement the chosen slice with public-seam tests and live `toas llm-input --envelope` + Qwen inspection.

## Out of Scope

- Decoupling journal retention from `llm.trace` or CLI retrieval (shipped in `261214-journal-reasoning-retention-and-retrieval`).
- Live streaming display of thinking (`runtime.thinking_stream_mode`).

## Acceptance Criteria

1. Default `"strip"` preserves omission of the provider field and removal of inline `<think>` blocks. An adopted reasoning-only fallback follows ordinary transcript authority under current behavior. Any change to that contract needs an explicit decision.
2. The chosen plaintext roundtrip and/or handoff-reduction mode is explicitly configurable, reflected in `toas llm-input --envelope`, and verified against live Qwen turns.
3. Public-seam tests and `./scripts/check.sh` pass with 100.00% coverage, Ruff, and mypy.


## Cycle evidence (2026-12-15, baseline `c128d320`)

**Verified on live llama.cpp** at `127.0.0.1:8081`, whose `GET /v1/models`
reported `Qwen 4 A3B Q8_K_XL`. Post this body to `/apply-template`:

```json
{"messages":[{"role":"user","content":"First question."},{"role":"assistant","content":"First answer.","reasoning_content":"SYNTH_REASON_86789"},{"role":"user","content":"Answer OK."}]}
```

The history turn renders as `<think>SYNTH_REASON_86789</think>First answer.`.
Removing the field gives `<think></think>First answer.`. Putting the marker
inside literal `<think>...</think>` in `content` puts a second think block
after the template's empty block. Empty assistant `content` plus the field
gives a single think block and no answer. Adding a synthetic function schema
retained the same history rendering. Each variant also returned a completion
from `/v1/chat/completions` with `max_tokens: 2` and `cache_prompt: false`.
`/tokenize` with special-token parsing and completion usage gave 43 tokens
for the baseline, 53 for structured, 58 for inline, and 50 for field-only.
Structured shares the first 25 tokens with the baseline. This measures how
early the prefix diverges and how much input is added. Cache reuse and
latency under changing policy or turn windows remain unmeasured.

**Verified through fresh TOAS CLI processes** with an isolated workspace and
a deterministic local streaming fixture. Start from a single `TOAS:USER`
turn. Return an SSE delta with `reasoning_content: "FIELD_MARKER_71"`, then a
delta with `content: "<think>INLINE_MARKER_71</think> Visible answer."`, then
finish. Run `toas step`, adopt emitted assistant text and append a user turn,
then inspect `toas llm-input --envelope`, `toas reasoning`, the next actual
`toas step` HTTP request, and the prior journal bytes. The envelope and wire
assistant contain only `Visible answer.`. Retrieval shows `FIELD_MARKER_71`.
Repeating with a reasoning-only SSE response gives `FIELD_MARKER_71` as
ordinary assistant content in both the envelope and next wire request.
Retrieval labels it `origin=reasoning_fallback`, matching the durable call.
Both replays preserved prior journal bytes. A separate replay ran two steps
on the same unchanged draft, returning equal answers and different reasoning.
The ordinary path appended two different assistant message IDs. That case
establishes no ambiguous call match.

## Call attribution from a resumed transcript

**Verified on baseline `9ae16b8c` with fresh local CLI processes:** Configure
an isolated workspace and an OpenAI-compatible loopback SSE fixture. For
each POST return the same visible assistant answer and a distinct synthetic
`reasoning_content` marker. Run `toas step` on two drafts with different USER
seeds and save each draft with its printed answer. The journal records distinct
assistant IDs with one completed ordinary call each, and `toas reasoning <id>`
returns that call's marker. After stepping the second draft, resubmit the first
saved draft with a new USER turn. The new USER node's parent is the first
assistant ID. Replace that answer in the draft and step again. The edited
assistant node has a new ID and zero calls. The actual wire request contains
the edited text. Both cases omit the reasoning field. The steps preserve their
authored bytes and prior journal bytes.

`toas llm-input <id> --envelope` is a read-only view of the selected journal
lineage. Selecting the saved node after editing the draft still shows the saved
answer. Selecting the new node after stepping the edit shows the replacement.
Neither inspection sends a POST, changes the draft or journal, or adds reasoning.

Then replay the unedited saved draft against a second loopback URL with the
same requested model. The wire reaches the other server, while the new USER
node still descends from the original assistant ID. Both calls record
`requested_model = "qwen-probe"` and `api_protocol = "openai"`, with distinct
`endpoint_base_url` values. Both omit `target` and `endpoint_id` on this
directly configured route. Matching by answer or model name can therefore
attach another branch's thoughts or carry thoughts to another server.

**Decided (cycle):** The first bounded opt-in can use a unique completed
ordinary call joined on the canonical ID of an aligned assistant turn.
Compare the call's recorded protocol, effective endpoint URL, and requested
model with the resolved outgoing route. Skip missing route evidence,
ambiguous calls or alignments, authored edits, absent reasoning, and fallback
turns. The inspection command's latest-call lookup is for retrieval and does
not establish uniqueness. Keep the default omission and adopted fallback
behavior.

**Next engineering action:** Specify the explicit same-route opt-in and verify
the same eligibility in live generation and the envelope of the corresponding
selected journal lineage. Include the edit and endpoint-switch controls above,
plus cases with missing or ambiguous evidence. Confirm the configured path
on the live Qwen template before shipping. Keep handoff reduction and
cross-target transfer separate from this slice.

No runtime change. Mechanical verification on this baseline passed 5,054
tests, nine skips, 100.00% statements, 17 acceptance scenarios, Ruff, mypy,
workboard invariants, and design metrics.
