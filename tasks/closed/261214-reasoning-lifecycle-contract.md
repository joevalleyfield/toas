Filed as: 261214-reasoning-lifecycle-contract
FKA:
AKA: reasoning lifecycle contract
Legacy index:

keywords: historical, feature, reasoning, thinking, retention, roundtrip, contract, parent

Related: `261213-per-endpoint-generation-knob-mapping`; `261213-effort-behavioral-effect-unmeasured`

# Reasoning lifecycle contract

## Intent

Anchor the four orthogonal reasoning axes (generation, live display, journal retention/retrieval, and model-input roundtrip) so each intent has its own control without accidental coupling.

## Context & Motivation

Grounded in `docs/notes/2026-12-12-reasoning-retention-state-of-things.md` and `docs/notes/2026-12-12-segmenter-and-retention-handoff.md`. Model reasoning currently spans four distinct concerns that originally shared controls:

| Axis | Question | Control / shapes | Current state |
| --- | --- | --- | --- |
| **1. Generation** | Should the model deliberate, and how hard? | `generation.thinking_mode`, `thinking_budget_tokens`, `effort` | Scalar slice shipped; dialect mapping & effort measurement tracked in `261213-per-endpoint-generation-knob-mapping` and `261213-effort-behavioral-effect-unmeasured`. |
| **2. Live Display** | Watch thinking arrive live? | `runtime.thinking_stream_mode`, `## TOAS:THINKING` skip region | Works; purely ephemeral (`durable=False`). |
| **3. Journal Retention & Retrieval** | What durable artifact is stored in `events.jsonl`, and how is it read back? | `storage.reasoning_retention` (`none` \| `presence` \| `full`, default `full`) + `toas reasoning [ref]` | Shipped independently of trace depth. Retrieval labels reasoning-only fallback origin. |
| **4. Model-Input Roundtrip** | Hand prior reasoning back on later requests? | `llm.reasoning_roundtrip` (`off`, `same_route`, `cross_route`) and `llm.wire.reasoning_roundtrip_destinations` | Shipped for eligible turns on OpenAI Chat Completions `chat_messages`. Cross-route replay requires explicit receiving URL and model consent. Operator-reviewed distillation and opaque Responses tool-batch continuity are verified in the roundtrip child. |

### Key Invariants

- **Retention and roundtrip are independent.** Model input includes eligible journal reasoning only when the operator opts into roundtrip. The retention setting controls what is available for retrieval and projection.
- **Retention depth is artifact depth, not legibility.** Plaintext `reasoning_content` and opaque provider payloads (`reasoning_items`) must share the same retention axis without assuming human-readable text.
- **Account for `content_origin != "answer"`.** Reasoning-only streams promoted to `content` (`src/toas/llm.py`) must remain distinguishable from ordinary answers in both retrieval and roundtrip.
- **Inline `<think>...</think>` stripping is verified.** `src/toas/graph_message_edges.py` (`project_llm_input_from_messages`) strips inline reasoning blocks via `strip_reasoning_blocks`.

**Verified 2026-12-21.** The Gemini REST ingress now treats `thought: true`
text parts as reasoning rather than assistant answer content in JSON and SSE.
The envelope and actual wire agree on where plaintext reasoning is supported
(OpenAI-compatible `chat_messages`). Retention and retrieval continue to work
independently on Gemini REST and single-user blob transport. The transport
checks are exercised in `tests/test_reasoning_roundtrip.py`.

## Child Sequence

1. `261214-journal-reasoning-retention-and-retrieval` — Axis 3: independent inline journal retention (default `full`) + `toas reasoning [ref]` retrieval across hot and rotated journals.
2. `261214-model-input-reasoning-roundtrip` — Axis 4: closed with same-route and authorized cross-route plaintext replay, operator-reviewed handoff distillation, and opaque Responses tool-batch continuity.
3. Closed Axis 1 follow-ons: `261213-per-endpoint-generation-knob-mapping`, `261213-effort-behavioral-effect-unmeasured`.

## Acceptance Criteria

1. Each of the four reasoning axes has an explicit, independent control or documented invariant with no accidental coupling to diagnostic trace flags.
2. Child slices `261214-journal-reasoning-retention-and-retrieval` and `261214-model-input-reasoning-roundtrip` close against this contract without breaking KV-cache stability or roundtrip safety defaults.

## Resolution

Closed with independent generation, live thinking display, journal retention and
retrieval, and outbound replay controls. Verified retention under different trace
settings, ephemeral display via the reasoning callback, and live Qwen
continuation with destination-scoped consent and default-off controls.
Earlier same-route trials verified compatibility and measured KV-cache reuse.

See the [retention and retrieval task](261214-journal-reasoning-retention-and-retrieval.md)
and the [model-input roundtrip task](261214-model-input-reasoning-roundtrip.md)
for the operator evidence.

## Release Note

none
