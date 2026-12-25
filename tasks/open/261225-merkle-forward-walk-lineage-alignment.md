Filed as: 261225-merkle-forward-walk-lineage-alignment
AKA: merkle alignment; content-addressed prefix lookup; rank_prefix_candidates; hot log tail cache

keywords: runtime, graph, performance, lineage, alignment, storage

Related: `closed/261225-vscode-antigravity-ide-lsp-extension.md`

# Merkle Forward-Walk Lineage Alignment & Shared Hot-Log Tail Cache

Leverage TOAS's deterministic content-addressed message IDs
(`m_<sha256(parent, role, content)>`) in `src/toas/runtime/lineage_alignment.py`
instead of scanning every head in the DAG, and move verified tail-append hot-log
caching out of `src/toas/lsp/inspection.py` down to its real owner in
`src/toas/graph.py`.

## Why

1. **Content-addressed IDs are underused in `lineage_alignment.py`:**
   `_rank_prefix_candidates` currently enumerates every leaf via
   `list_heads(events)` and runs a longest-common-prefix tournament across all
   heads (`O(heads × depth)`). Because message IDs are Merkle hashes of
   `(parent, role, content)`, aligning a transcript from a candidate start parent
   (`None` or `evidence.boundaries`) can walk **forward** in `O(turns)` via
   deterministic hash + dict lookup in `by_id`—independent of total head count
   and unique by construction for any fixed start parent.
2. **Ownership boundary (`graph.py` vs `lsp/inspection.py`):**
   Verified tail-append reading of hot `events.jsonl` (inode + size + 256-byte
   tail-window verification with fallback to full `read_log`) currently lives in
   `src/toas/lsp/inspection.py`. That is a storage/journal concern that belongs
   in `src/toas/graph.py` (or a shared hot-log reader) so `src/toas/lsp/` stays
   a thin transport adapter and other long-lived processes (`toas host` / daemon)
   benefit from the same verified incremental read.

## Scope

In scope:
- Implement Merkle forward-walk alignment in `src/toas/runtime/lineage_alignment.py`
  for content-addressed message events (preserving exact semantics and falling
  back cleanly for legacy non-content-addressed IDs or normalized `_lcp` edges).
- Move the verified tail-append hot-log cache from `src/toas/lsp/inspection.py`
  into `src/toas/graph.py` (or a dedicated storage helper) and have
  `inspection.py` consume it directly.
- Maintain 100.00% coverage and parity across all existing lineage, rotation,
  step, and LSP tests.

Out of scope:
- Indexing or decompressing cold `*-events.jsonl.gz` segments during live
  stepping or LSP editing (cold segments remain outside the hot working set).

## Done When

- `aligned_prefix`, `better_reconciled_prefix`, and `select_best_prefix_head_id`
  align content-addressed transcripts in `O(turns)` without scanning unrelated
  heads, with fallback coverage for legacy IDs.
- Verified tail-append hot-log reading is owned by `src/toas/graph.py` (or a
  storage module) and `src/toas/lsp/inspection.py` delegates to it.
- `./scripts/check.sh` passes at 100.00% coverage.
