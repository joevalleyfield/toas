Filed as: 261208-transcript-shortest-prefix-id-hints
FKA:
AKA: shortest unique prefix id hints; 7-char star prefix; transcript identity hint
Legacy index:

keywords: active, feature, architecture, ux, transcript, graph

Depends on: `261208-content-addressed-message-ids`

# Surface 7-character shortest-unique-prefix ID hints in transcript and CLI views

Surface the tip (or per-turn) content-addressed `m_<crockford-base32>` ID as a 7-character hint with `*` marking the shortest unique prefix among known nodes (e.g., `ab3f*91c`), while keeping transcript content as the sole source of truth.

## Motivation

Content-addressed SHA-256 Crockford Base32 IDs (`m_<52-chars>`) uniquely identify the full root-to-tip lineage of a transcript, just like a git commit SHA. Surfacing a compact 7-character `*`-delimited shortest-unique-prefix hint on materialized turns in `session.md` (and in `toas heads` / `toas graph` / `toas history`) makes it easy to reference, jump, or inspect branches without cluttering the working transcript—while `step` continues to treat the transcript content itself as authoritative via `_lcp`.

## Scope

1. **Shortest-unique-prefix formatter:** Given a target `id` and the known node ID set, format a 7-character Crockford Base32 prefix with `*` placed right after the shortest unique prefix.
2. **Prefix resolution on CLI:** Allow `toas head`, `toas transcript`, `toas history`, `toas graph`, and `toas jump` to resolve unambiguous `m_<prefix>` / `<prefix>` inputs (failing closed on ambiguity).
3. **Transcript hint projection:** Surface the hint on materialized turn markers (or tip marker) in `session.md` as a display-only hint, without altering content-based `_lcp` alignment when the user edits earlier turns.

## Acceptance

- Shortest-unique-prefix formatter produces 7-character hints with `*` at the uniqueness boundary.
- CLI graph/history commands accept unambiguous `m_<prefix>` / `<prefix>` references.
- Projected transcript hints do not interfere with `_lcp` alignment or branching on edits.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.

## Progress

- **2026-12-08:** Implemented 7-character `*`-delimited shortest-unique-prefix ID hints and prefix resolution:
  - Added `format_short_message_id` and `resolve_message_id_matches` in `src/toas/graph.py` and wired unambiguous prefix resolution (with `*` stripping and fail-closed ambiguity errors) into `_lineage` (`src/toas/graph.py`) and `projection_selection` (`src/toas/projection_selection.py`).
  - Wired `node_hint` into `format_turn_telemetry` (`src/toas/runtime/turn_telemetry.py`) and `step_generation_runtime` (`src/toas/runtime/step_generation_runtime.py`) so decorated `## TOAS:ASSISTANT [...]` markers include the 7-char `*` hint.
  - Updated `_event_label` in `src/toas/tools_cluster/event_graph.py` to render `format_short_message_id` hints in `toas graph`.
  - Verified: `4484 passed, 9 skipped, 17 deselected` with `100.00%` statement coverage (`30175` stmts, `0` missed across `188` files); 11 local-HTTP `127.0.0.1` vim/stdio integration tests failed in this environment due to proxy rejecting direct IP `127.0.0.1`.
