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

Today model-input projection hardcodes stripping reasoning (`project_llm_input_from_messages` strips inline `<think>...</think>` blocks and provider `reasoning_content` never enters `messages`). With `261214-journal-reasoning-retention-and-retrieval` landed, `llm_call.payload.response.reasoning_content` is now durably retained by default.

[Operator 2026-12-13] Commercial opaque/encrypted reasoning items are low priority; the real interest is **roundtripping unencrypted thoughts (e.g. Qwen)** and/or **reducing them handoff-style** — either inside full context, out of full context (e.g. during compaction/handoff), or in the original turn via prompt instructions.

## Candidate Mechanisms (to evaluate / choose)

1. **Direct / windowed plaintext roundtrip:** An explicit `generation.reasoning_roundtrip` policy (`strip` default | `include` | `recent_n`) that re-injects retained `reasoning_content` from `llm_call` into projected assistant messages (as `<think>...</think>` or message `reasoning_content`, depending on endpoint/chat-template expectations), optionally bounded to the last *N* turns to control token growth.
2. **Handoff-style / distilled thought carry-forward:** Feed retained `reasoning_content` into compaction/handoff (or an out-of-band reducer) so the successor or next turn inherits compact decision/hypothesis rationales without carrying raw multi-thousand-token scratchpads.
3. **In-turn via instructions:** Prompt-level guidance asking the model to emit a compact rationale/working-model block in its visible answer (analogous to TOAS's intention tail) so key reasoning survives projection with zero transport changes.
4. **Future compatibility (non-blocking):** Keep the policy enum and `llm_call` schema open to `preserve_opaque` / `reasoning_items` without letting commercial opaque endpoints gate local plaintext work.

## In Scope

- [ ] Define the explicit roundtrip policy axis (default `"strip"` preserved for safety) and decide which of the mechanisms above (direct/windowed roundtrip, handoff-style reduction, or both) to ship first.
- [ ] Check how Qwen's local chat template (`llama.cpp` / OpenAI-compatible `chat_messages`) treats `reasoning_content` vs. inline `<think>...</think>` on assistant history turns, including KV-cache impact.
- [ ] Account for `content_origin != "answer"` reasoning-only fallback turns so they are handled explicitly under `"strip"` and `"include"`.
- [ ] Implement the chosen slice with public-seam tests and live `toas llm-input --envelope` + Qwen inspection.

## Out of Scope

- Decoupling journal retention from `llm.trace` or CLI retrieval (shipped in `261214-journal-reasoning-retention-and-retrieval`).
- Live streaming display of thinking (`runtime.thinking_stream_mode`).

## Acceptance Criteria

1. Default `"strip"` preserves current behavior (neither plaintext `reasoning_content` nor inline `<think>` blocks enter subsequent model requests).
2. The chosen plaintext roundtrip and/or handoff-reduction mode is explicitly configurable, reflected in `toas llm-input --envelope`, and verified against live Qwen turns.
3. Public-seam tests and `./scripts/check.sh` pass with 100.00% coverage, Ruff, and mypy.
