Filed as: 261214-journal-reasoning-retention-and-retrieval
FKA:
AKA: journal reasoning retention and retrieval
Legacy index:

keywords: active, feature, reasoning, retention, journal, storage, retrieval, cli

Parent: `261214-reasoning-lifecycle-contract`

# Journal reasoning retention and retrieval

## Intent

Decouple inline llm_call reasoning retention from llm.trace via storage.reasoning_retention (default full) and add a toas reasoning retrieval surface across hot and rotated journals.

## Context & Motivation

Today `write_llm_call_record` (`src/toas/graph.py`) persists `llm_call.payload.response.reasoning_content` only when `TOAS_LLM_TRACE=full`, which is env-var-only and also dumps the entire `request_messages` array on every call (quadratic journal growth) plus verbose error diagnostics. Meanwhile, nothing in-tree reads `response.reasoning_content` back — retained thinking is write-only except via `jq`.

## Settled Design Decisions (2026-12-13)

- **Default retention depth:** `storage.reasoning_retention` accepts `("none", "presence", "full")` and defaults to `"full"` (decoupled from `request_messages`, linear cost bounded by existing hot-journal rotation).
- **Storage shape:** Keep retained reasoning inline on `llm_call.payload.response` (`reasoning_content`, leaving room for future `reasoning_items` for opaque/encrypted payloads) rather than adding a sidecar blob store.
- **Trace compatibility:** `TOAS_LLM_TRACE=full` continues to dump `request_messages` and verbose error diagnostics; `storage.reasoning_retention` governs reasoning artifact retention independently (with `none` omitting both text and presence flag, `presence` keeping `response_has_reasoning_content` only, and `full` keeping the artifact).

## In Scope

- [ ] Add `reasoning_retention: str = "full"` to `StoragePolicy` (`src/toas/config.py`) and register `"storage.reasoning_retention": ("none", "presence", "full")` in `CONFIG_VALUE_CHOICES` (`src/toas/config_parsing.py`) so it works in `.toas/config.toml` and `/config set`.
- [ ] Thread `storage.reasoning_retention` into `write_llm_call_record` (`src/toas/graph.py`) via `step_generation_runtime.py` so `reasoning_content` is retained independently of `trace_mode`.
- [ ] Add a thin operator/CLI retrieval surface (`toas reasoning [message_ref]`, defaulting to the latest assistant turn and resolving `m_...*...` prefixes via `resolve_message_id_matches` across `.toas/events.jsonl` and rotated `.toas/segments/*-events.jsonl`).
- [ ] Surface `content_origin` explicitly in retrieval output when a turn came from the reasoning-only fallback (`content_origin != "answer"`), and report clearly when a turn has `presence`-only or no retained reasoning.
- [ ] Inspect live `toas reasoning` output end-to-end from an operator's perspective.

## Out of Scope

- Re-injecting reasoning into subsequent model requests or opaque provider item roundtrip (tracked in `261214-model-input-reasoning-roundtrip`).
- Per-target retention overrides or sidecar blob spilling (add only if real sessions demonstrate a need).

## Acceptance Criteria

1. With default config (`storage.reasoning_retention = "full"`, `TOAS_LLM_TRACE=minimal`), `llm_call` records persist `response.reasoning_content` without persisting `payload["messages"]`.
2. Setting `storage.reasoning_retention` to `"presence"` or `"none"` (via config file or `/config set`) suppresses `response.reasoning_content` cleanly while honoring presence semantics.
3. `toas reasoning [ref]` retrieves retained reasoning for the latest assistant turn or a specified `m_...*...` prefix across both hot and rotated journals, and flags `content_origin != "answer"` fallbacks.
4. Public-seam tests and `./scripts/check.sh` pass with 100.00% coverage, Ruff, and mypy.
