Filed as: 261213-child-process-provenance-affordances
FKA:
AKA: child-process provenance affordances
Legacy index:

keywords: active, feature, provenance, trailers, env, llm_call, session, head-id

Parent: `260806-assistance-provenance-trailers`
Related: `261208-policy-hook-launch-and-session-context`; `261213-per-endpoint-generation-knob-mapping`

# Child-process provenance affordances

## Intent

Export calling turn coordinates to child shells and record call-time target, endpoint, provider, and effort on llm_call so external provenance tools can verify TOAS turns without guessing from live config.

## Context & Motivation

External provenance tooling (specifically `provenance-trailers`, task `261213-add-toas-harness`) runs inside a TOAS child shell and needs to verify which model, effort, backend, and turn/session produced the calling assistant action.

Two concrete failure modes block reliable verification today (verified against `src/toas/` and `.toas/events.jsonl` on 2026-12-13):

1. **No calling-lineage coordinate reaches child shells.** Subprocesses inherit `TOAS_OWNER_ID` (per-editor-process, e.g. `vim-44533`), `TOAS_OWNER_KIND`, `TOAS_RPC_MODE`, and `TOAS_HOST_STDIO_JSON`, but neither the calling head message ID nor the active transcript path. Because concurrent sessions and branches in one workspace share `.toas/events.jsonl` (118 branch points observed in this repo's journal), scanning for "latest `llm_call`" names whichever turn fired last rather than the caller.
2. **Call-time backend and effort are missing from `llm_call`.** `write_llm_call_record` (`src/toas/graph.py`) records `requested_model` and `response_model`, but not `effort`, resolved `target`, `endpoint` (`id` / `base_url`), or `provider`. Reading `.toas/config.toml` reflects only *current* workspace defaults and drifts whenever the operator switches targets/effort via `/model select`, `/config set`, or later config edits — breaking both live lookup and historical `capture_session` / contributor verification.

### Verified non-gap (do not add unnecessary fields)

During the `provenance-trailers` investigation, a flat scan across `.toas/events.jsonl` and rotated `.toas/segments/*.jsonl` reported non-assistant `llm_call.message_id` targets (`user`, `state`, `control`). Re-checking `src/toas/runtime/session_step_edges.py` (`persist_messages_and_llm_calls`) and splitting by ID format verified that **100% of modern content-addressed `m_*` `llm_call.message_id` records (337/337) point to `assistant` messages**. The non-assistant hits were strictly legacy sequential `n<N>` IDs colliding across rotated segments. No "responding-to vs. produced" split on `llm_call` is needed.

### Open contract boundary (deliberately not forced here)

Whether `provenance-trailers` should emit the head message ID or the transcript path in `LLM-Session` is still open. Exporting **both** the full head message ID and the active transcript path (when file-backed), plus `turn_id` when present, keeps TOAS neutral: `provenance-trailers` always needs the full head message ID to locate the exact `llm_call` on a branchy DAG, regardless of which locator it places in `LLM-Session`.

## In Scope

- [ ] Export calling-turn provenance coordinates into child tool subprocesses through the shared launch/env seam (`src/toas/tools_cluster/shell_ops.py` `prepare_launch`, reusing session context wired for `261208-policy-hook-launch-and-session-context`):
  - Full head message ID (e.g. `TOAS_HEAD_MESSAGE_ID`, exact `m_*` ID — never the shortened `*` display marker).
  - Active transcript/session path when file-backed (e.g. `TOAS_SESSION_PATH`; omitted or empty for ephemeral/`--stdin`-only runs without a backing file).
  - Human-readable `turn_id` when present (e.g. `TOAS_TURN_ID`, e.g. `romeo-2`).
- [ ] Decide and document how these env vars interact with `environment_policy` (especially `replace` mode) and whether direct user `$ ...` shell shorthand exports them differently or marks origin.
- [ ] Extend `write_llm_call_record` (`src/toas/graph.py`) and its callers (`src/toas/runtime/step_generation_runtime.py`, `src/toas/runtime/session_step_edges.py`) to durably record call-time provenance fields when known: effective `effort`, resolved `target`, `endpoint_id` / `endpoint_base_url`, and `provider`.
- [ ] Verify end-to-end from a live CLI/host step that a child shell sees the exact head message ID matching the `llm_call.message_id` recorded in `.toas/events.jsonl` and that `llm_call` carries the effective call-time target/endpoint/provider/effort even under `/config set` or `/model select` overrides.

## Out of Scope

- Choosing the `LLM-Session` value or local serving-backend naming convention inside `provenance-trailers`.
- Splitting `llm_call.message_id` into separate "prompt" vs. "produced" fields (not needed for `m_*` IDs).
- Surfacing `m_<prefix>*<rest>` markers into model-input projection (tracked separately in `261213-model-facing-turn-message-ids`).

## Acceptance Criteria

1. A child tool process spawned during an assistant step receives the full `m_*` head message ID matching the calling assistant message's durable `id` (and `llm_call.message_id`), the active transcript path when file-backed, and `turn_id` when present, without leaking stale values across concurrent sessions or branches.
2. Each new `llm_call` record in `.toas/events.jsonl` durably records call-time `effort` (when set), resolved `target`, `endpoint` metadata, and `provider` alongside `requested_model` and `response_model`, reflecting session overrides rather than only static `.toas/config.toml`.
3. Public-seam tests cover ordinary CLI/host steps, concurrent/branched lineages, and `/config set` overrides; `./scripts/check.sh` passes with 100.00% coverage, Ruff, and mypy.
