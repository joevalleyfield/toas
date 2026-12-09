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
