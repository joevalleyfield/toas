Filed as: 261213-model-facing-turn-message-ids
FKA:
AKA: model-facing turn message ids
Legacy index:

keywords: active, feature, transcript, projection, markers, turn-ids, model-input

Parent: `260825-visible-transcript-turn-ids`
Related: `261213-child-process-provenance-affordances`; `261205-help-and-meta-subchannel-projection-profiles`

# Model-facing turn message IDs

## Intent

Surface short unambiguous m_<prefix>*<rest> message IDs to the model under an explicit model-input projection contract.

## Context & Motivation

Human-facing transcripts already render short, uniquely-bounded content-addressed message IDs (`m_<unique_prefix>*<rest>`, produced by `format_short_message_id` in `src/toas/graph.py` and resolvable via `resolve_message_id_matches`) in turn headers such as `## TOAS:USER [papa-2 20:24:19 ... m_4q*zks61]`.

Today, `project_llm_input_from_messages` (`src/toas/graph_message_edges.py`) strips turn headers and sends only raw message `content`, so the model never sees `m_<prefix>*<rest>` coordinates (observed live in a TOAS session on 2026-12-13). As a result, when the operator refers to a turn or branch by its visible `m_...*...` marker — or when the model needs to cite a prior turn cleanly without guessing from `### RESULT [turn.p1.o1 ...]` — the model has no matching coordinate in its context.

Keeping this separate from `261213-child-process-provenance-affordances` avoids coupling prompt/model-input changes (and prompt-cache stability) to subprocess environment exports.

## In Scope

- [x] Define the explicit model-input projection contract for surfacing short `m_<prefix>*<rest>` message IDs (and optionally `turn_id`) to the model, honoring `260825-visible-transcript-turn-ids`'s rule that model-facing identification is an explicit packet policy rather than an accidental copy of human decoration.
- [x] Address prompt-cache stability: `format_short_message_id` recomputes the `*` uniqueness boundary against `known_ids`, so growing the journal can shift the `*` position on older turns if recomputed naively on every step. Decide whether model-facing IDs use a fixed prefix length, cached/frozen per-message presentation, or frontier-only / stable formatting so KV-cache prefixes are not invalidated mid-session.
- [x] Decide how concatenated adjacent `user` messages in `project_llm_input_from_messages` carry their message IDs without distorting plain prose or tool `### RESULT` blocks.
- [x] Wire the chosen policy into `project_llm_input_from_messages` / `toas llm-input` and inspect concrete rendered output from an operator's perspective.

## Decisions & Evidence (2026-12-13)

- **Explicit opt-in knob (decided (cycle)):** Added `session.model_turn_ids` (`"off"` | `"short"`, default `"off"`) in `SessionPolicy` (`src/toas/config.py`) and `CONFIG_VALUE_CHOICES` (`src/toas/config_parsing.py`), wired into both live generation (`resolve_model_invocation`) and `toas llm-input --envelope` (`llm_input_messages`).
- **KV-cache stability (decided (cycle)):** `_format_model_turn_prefix` (`src/toas/graph_message_edges.py`) reuses a valid `m_...*...` token from `metadata.marker` when it prefixes `message["id"]`, and otherwise computes `format_short_message_id` against only the chronological lineage prefix `seen_ids` up to that turn — so appending later turns never invalidates historical prefixes.
- **Format & adjacent user turns (decided (cycle)):** Prepends `[turn_id m_...*...]\n` (or `[m_...*...]\n` when `turn_id` is absent) per message before concatenating adjacent `user` turns with `\n\n`, leaving legacy `n<N>` / unpersisted messages unadorned.
- **Verification:** `tests/test_model_facing_turn_ids.py`, live `toas llm-input --envelope` inspection (`[alpha m_6*05s5n7]`, `[m_4*4bm0qd]`, `[bravo m_2*q55ket]`), and full gate (4,884 passed, 9 skipped, 100.00% coverage, 17 acceptance tests, Ruff, mypy).

## Out of Scope

- Exporting full message IDs to child shell processes (tracked in `261213-child-process-provenance-affordances`).
- Changing the canonical content-addressed `m_*` ID format or `resolve_message_id_matches` semantics.

## Acceptance Criteria

1. The model-facing message ID format, placement, and cache-stability rule are explicitly specified and configurable/profile-bound (not silently inherited from human transcript decorators).
2. `toas llm-input` and live model requests reflect the contract cleanly, including across adjacent concatenated `user` turns and branched lineages.
3. Public-seam tests and `./scripts/check.sh` pass with 100.00% coverage, Ruff, and mypy.
