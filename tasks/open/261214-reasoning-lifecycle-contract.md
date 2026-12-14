Filed as: 261214-reasoning-lifecycle-contract
FKA:
AKA: reasoning lifecycle contract
Legacy index:

keywords: active, feature, reasoning, thinking, retention, roundtrip, contract, parent

Related: `261213-per-endpoint-generation-knob-mapping`; `261213-effort-behavioral-effect-unmeasured`

# Reasoning lifecycle contract

## Intent

Anchor the four orthogonal reasoning axes (generation, live display, journal retention/retrieval, and model-input roundtrip) so each intent has its own control without accidental coupling.

## Context & Motivation

Grounded in `docs/notes/2026-12-12-reasoning-retention-state-of-things.md` and `docs/notes/2026-12-12-segmenter-and-retention-handoff.md`. Model reasoning currently spans four distinct concerns that are unevenly controlled or accidentally coupled:

| Axis | Question | Control / shapes | Current state (verified 2026-12-13) |
| --- | --- | --- | --- |
| **1. Generation** | Should the model deliberate, and how hard? | `generation.thinking_mode`, `thinking_budget_tokens`, `effort` | Scalar slice shipped; dialect mapping & effort measurement tracked in `261213-per-endpoint-generation-knob-mapping` and `261213-effort-behavioral-effect-unmeasured`. |
| **2. Live Display** | Watch thinking arrive live? | `runtime.thinking_stream_mode`, `## TOAS:THINKING` skip region | Works; purely ephemeral (`durable=False`). |
| **3. Journal Retention & Retrieval** | What durable artifact is stored in `events.jsonl`, and how is it read back? | `storage.reasoning_retention` (`none` \| `presence` \| `full`, default `full`) + `toas reasoning [ref]` | Coupled to `TOAS_LLM_TRACE=full` (which also dumps quadratic `request_messages`) and write-only (no in-tree reader). |
| **4. Model-Input Roundtrip** | Hand prior reasoning back on later requests? | `strip` (default) \| `preserve_opaque` \| `include` | Hardcoded strip (`project_llm_input_from_messages` strips inline `<think>` blocks; provider `reasoning_content` never enters `messages`; no opaque-item pass-through). |

### Key Invariants

- **Journal retention has zero roundtrip risk.** `events.jsonl` is durable state, never sent raw to the model; gating it on `llm.trace=full` or conflating it with transcript display is accidental coupling.
- **Retention depth is artifact depth, not legibility.** Plaintext `reasoning_content` and future opaque/encrypted provider payloads (`reasoning_items`) must share the same retention axis without assuming human-readable text.
- **Account for `content_origin != "answer"`.** Reasoning-only streams promoted to `content` (`src/toas/llm.py`) must remain distinguishable from ordinary answers in both retrieval and roundtrip.
- **Inline `<think>...</think>` stripping is verified.** `src/toas/graph_message_edges.py` (`project_llm_input_from_messages`) strips inline reasoning blocks via `strip_reasoning_blocks`.

## Child Sequence

1. `261214-journal-reasoning-retention-and-retrieval` — Axis 3: independent inline journal retention (default `full`) + `toas reasoning [ref]` retrieval across hot and rotated journals.
2. `261214-model-input-reasoning-roundtrip` — Axis 4: explicit roundtrip policy and verbatim opaque-item pass-through when an endpoint needs it.
3. Existing Axis 1 follow-ons: `261213-per-endpoint-generation-knob-mapping`, `261213-effort-behavioral-effect-unmeasured`.

## Acceptance Criteria

1. Each of the four reasoning axes has an explicit, independent control or documented invariant with no accidental coupling to diagnostic trace flags.
2. Child slices `261214-journal-reasoning-retention-and-retrieval` and `261214-model-input-reasoning-roundtrip` close against this contract without breaking KV-cache stability or roundtrip safety defaults.
