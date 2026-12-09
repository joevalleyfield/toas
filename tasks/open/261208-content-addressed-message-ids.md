Filed as: 261208-content-addressed-message-ids
FKA:
AKA: git-style message hashes; Merkle message IDs; parent-role-content hash IDs
Legacy index:

keywords: active, feature, architecture, storage, graph, policy, provenance

Related: `261208-carry-active-policy-on-journal-rollover`; `260804-automatic-hot-journal-rollover`

# Content-addressed message IDs from (parent, role, content)

Replace sequential file-local message IDs (`n1`, `n2`, ...) in `events.jsonl` with deterministic git-style content+parent hashes derived from `(parent, role, content[, channel])`.

## Motivation

TOAS already aligns transcript turns to graph nodes by walking `(parent, role, content)` from the root (`reconcile_state_lineage`, `_lcp`). However, `_next_message_id` in `src/toas/graph.py` assigns sequential file-local `n<int>` IDs that reset to `n1` after hot-journal rollover. This causes:
- Cross-segment ID collisions (`n1` in `000001-events.jsonl` vs. `n1` in `events.jsonl`).
- Divergent IDs when re-materializing a transcript into a fresh hot journal, requiring pseudonym stitching (`prove_root_prefix_stitch` / `selected_scope_lcp_stitch`).
- Duplicate parallel prefixes when two branches materialize the same root turns.

## Design Questions / Scope

1. **Hash input & canonicalization:** Exact fields included in the hash (`parent`, `role`, `content`, and optional `channel` when non-`None`), excluding volatile fields (`timestamp`, `duration_ms`, `tokens`, `marker`).
2. **ID format:** Prefix and digest length (e.g. `m_<hex>` / `h_<hex>` vs. full SHA-256) and collision/readability trade-offs.
3. **Backward compatibility:** Treating legacy `n<int>` IDs in existing sealed segments and `events.jsonl` as opaque strings while minting content hashes for all new nodes.
4. **Graph & provenance surfaces:** Impact on `write_message_events`, `related_to` links (`policy_override`, `tool_request`, `tool_result`, `llm_call`), `toas head` / `toas jump`, and `graph_stitch_edges.py`.
5. **Test suite:** Updating or decoupling tests that currently assert sequential `n1`/`n2` IDs.

## Acceptance

- New message events receive deterministic content+parent hash IDs.
- Re-materializing the same `(parent, role, content)` prefix into a fresh `events.jsonl` yields identical IDs.
- Existing journals with `n<int>` IDs remain readable and traversable.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.

## Progress

- **2026-12-08:** Implemented SHA-256 content-addressed message IDs and idempotent writes:
  - Added `message_id_for(*, parent, role, content, channel=None)` in `src/toas/graph.py` returning `m_<52-char lowercase Crockford Base32 SHA-256>` over canonical JSON `(parent, role, content[, channel])` (normalizing `parent=None` to `_VIRTUAL_ROOT_SENTINEL_ID`).
  - Updated `write_message_events` in `src/toas/graph.py` to mint `message_id_for(...)` and reuse existing events when `node_id` is already present in `events.jsonl`.
  - Widened `INDEX_ID_BYTES` to `72` (`INDEX_RECORD_SIZE = 84`) in `src/toas/graph_index_edges.py` and added `record_size` to index meta fingerprints so stale 44-byte `.idx` files rebuild automatically.
  - Replaced pre-minted `inferred_message_id` in `src/toas/cli_session_commands.py` with `resolve_infer_message_id` in `src/toas/runtime/state_step.py` so `state_transition` and `state_snapshot` receive the post-content hash ID.
  - Abbreviated `m_<hex>` labels to `m_<8-hex>` in `src/toas/tools_cluster/event_graph.py` (`_event_label`) so `toas graph` preserves role and content previews.
  - Verified: `4479 passed, 9 skipped, 17 deselected` with `100.00%` statement coverage (`30066` stmts, `0` missed across `188` files), `ruff check src tests` clean, `mypy src` clean (`192` files). (11 local-HTTP `127.0.0.1` vim/stdio integration tests failed in this environment due to proxy rejecting direct IP `127.0.0.1`.)
