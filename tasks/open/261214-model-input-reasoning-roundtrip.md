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

**Decided (cycle):** For a bounded structured spike, use a selected target
that explicitly opts in and a uniquely attributable completed ordinary answer
on the selected transcript lineage. Wire and envelope should show the same
eligibility and structured value. Skip fallback, edited or omitted turns,
calls with absent reasoning, and any ambiguous match. Prove the association
with real branches, including edited and resumed transcripts, before using
journal evidence to enrich an outgoing message. `toas reasoning` chooses
a call by message ID for inspection. That lookup alone cannot establish
which call occurrence supplied an adopted transcript turn. Keep the
current strip and fallback behavior as the baseline in the regression
cases.

**An idea of mine:** Start with the current target, a unique ordinary answer,
and explicit same-target opt-in, since the live template evidence is
target-specific and this avoids moving private reasoning between models.
Only broaden it after a separate decision on cross-target transfer or on
changing the adopted fallback contract. Handoff reduction remains open.

No production change in this investigation. The scratch full check passed
5,003 tests, nine skips, 100.00% statement coverage, 17 acceptance cases,
Ruff, mypy, workboard and design metrics.
