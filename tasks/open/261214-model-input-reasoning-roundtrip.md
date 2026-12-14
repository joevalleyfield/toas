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

Define an explicit model-input reasoning roundtrip policy (strip default, preserve_opaque for verbatim encrypted/signed provider items, explicit include) built on durable journal artifacts.

## Context & Motivation

Today model-input projection hardcodes stripping reasoning (`project_llm_input_from_messages` strips inline `<think>...</think>` blocks and provider `reasoning_content` never enters `messages`). That is the right default for plaintext thinking, but commercial endpoints (such as OpenAI's Responses API or signed thinking blocks) increasingly return opaque/encrypted reasoning artifacts that must be returned verbatim on subsequent turns rather than re-rendered as prose or discarded.

This slice is intentionally sequenced after `261214-journal-reasoning-retention-and-retrieval` and should only be implemented once a live endpoint requires opaque reasoning pass-through or explicit roundtrip control.

## In Scope

- [ ] Define an explicit roundtrip policy axis (e.g. `generation.reasoning_roundtrip = "strip" | "preserve_opaque" | "include"`, default `"strip"`).
- [ ] Extend `llm_call.payload.response` to retain opaque/signed provider payloads verbatim (e.g. `reasoning_items`) under `storage.reasoning_retention = "full"`, without assuming human-readable text.
- [ ] Wire `preserve_opaque` into model-input projection / transport adapters so opaque items are returned unchanged on subsequent requests while plaintext thinking remains stripped by default.
- [ ] Account for `content_origin != "answer"` reasoning-only fallback turns so they are not silently roundtripped as ordinary answers under `"strip"`.

## Out of Scope

- Decoupling journal retention from `llm.trace` or CLI retrieval (owned by `261214-journal-reasoning-retention-and-retrieval`).
- Live streaming display of thinking (`runtime.thinking_stream_mode`).

## Acceptance Criteria

1. Default `"strip"` preserves current behavior (neither plaintext `reasoning_content` nor inline `<think>` blocks enter subsequent model requests).
2. Under `"preserve_opaque"`, verbatim opaque/encrypted reasoning items captured on `llm_call` survive journal reload and are passed back unchanged on the next request for supporting endpoints.
3. Public-seam tests and `./scripts/check.sh` pass with 100.00% coverage, Ruff, and mypy.
