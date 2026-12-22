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

| Axis | Question | Control / shapes | Current state |
| --- | --- | --- | --- |
| **1. Generation** | Should the model deliberate, and how hard? | `generation.thinking_mode`, `thinking_budget_tokens`, `effort` | Scalar slice shipped; dialect mapping & effort measurement tracked in `261213-per-endpoint-generation-knob-mapping` and `261213-effort-behavioral-effect-unmeasured`. |
| **2. Live Display** | Watch thinking arrive live? | `runtime.thinking_stream_mode`, `## TOAS:THINKING` skip region | Works; purely ephemeral (`durable=False`). |
| **3. Journal Retention & Retrieval** | What durable artifact is stored in `events.jsonl`, and how is it read back? | `storage.reasoning_retention` (`none` \| `presence` \| `full`, default `full`) + `toas reasoning [ref]` | Shipped independently of trace depth. Retrieval labels reasoning-only fallback origin. |
| **4. Model-Input Roundtrip** | Hand prior reasoning back on later requests? | `llm.reasoning_roundtrip = "off"` (default) \| `"same_route"` | Explicit same-route plaintext roundtrip shipped for eligible ordinary assistant turns on OpenAI-compatible chat-message transport. Inline `<think>` blocks are stripped. Operator-reviewed handoff reduction is verified; cross-route transfer and opaque items are open in the roundtrip child. |

### Key Invariants

- **Retention and roundtrip are independent.** Model input includes eligible journal reasoning only when the operator opts into roundtrip. The retention setting controls what is available for retrieval and projection.
- **Retention depth is artifact depth, not legibility.** Plaintext `reasoning_content` and future opaque/encrypted provider payloads (`reasoning_items`) must share the same retention axis without assuming human-readable text.
- **Account for `content_origin != "answer"`.** Reasoning-only streams promoted to `content` (`src/toas/llm.py`) must remain distinguishable from ordinary answers in both retrieval and roundtrip.
- **Inline `<think>...</think>` stripping is verified.** `src/toas/graph_message_edges.py` (`project_llm_input_from_messages`) strips inline reasoning blocks via `strip_reasoning_blocks`.

**Verified 2026-12-21.** The Gemini REST ingress now treats `thought: true`
text parts as reasoning rather than assistant answer content in JSON and SSE.
The envelope and actual wire agree on where plaintext reasoning is supported
(OpenAI-compatible `chat_messages`). Retention and retrieval continue to work
independently on Gemini REST and single-user blob transport. See the verified
transport-fidelity slice in the roundtrip child.

## Child Sequence

1. `261214-journal-reasoning-retention-and-retrieval` — Axis 3: independent inline journal retention (default `full`) + `toas reasoning [ref]` retrieval across hot and rotated journals.
2. `261214-model-input-reasoning-roundtrip` — Axis 4: explicit plaintext roundtrip or reduction first, with opaque-item pass-through deferred until an endpoint requires it.
3. Existing Axis 1 follow-ons: `261213-per-endpoint-generation-knob-mapping`, `261213-effort-behavioral-effect-unmeasured`.

## Acceptance Criteria

1. Each of the four reasoning axes has an explicit, independent control or documented invariant with no accidental coupling to diagnostic trace flags.
2. Child slices `261214-journal-reasoning-retention-and-retrieval` and `261214-model-input-reasoning-roundtrip` close against this contract without breaking KV-cache stability or roundtrip safety defaults.
