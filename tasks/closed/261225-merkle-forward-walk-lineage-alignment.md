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

## Completion — 2026-12-25

The runtime builds one prefix index for the requested candidate scope and path
evidence. It propagates the first and deepest eligible heads to each reachable
ancestor, so a miss needs no descendant search. The forward walk uses
`message_id_for` alongside a parent-local lookup for legacy IDs, channel
ancestors and strip-equivalent siblings. A boundary's offset determines the
first visible turn. Positive matches prefer a bound path on equal length.
Selection retains explicit order, including the latest main turn for `None`.
Opaque resolvers and aliases use the original per-candidate comparison.

Building the index visits the hot messages, sorts default heads and processes
each reachable node and boundary pair once. An ordinary indexed walk costs
one lookup per submitted turn, plus the bytes hashed. Multiple starts and
ambiguous alternatives add work proportional to the matching paths. The CLI
and STATE step build from fresh events. LSP reuses the index, short IDs, calls
and statuses per session and snapshot, realigning whenever the text changes.
`graph_hot_log.py` verifies identity, growth, the prior 256-byte tail and a
complete line boundary before parsing an append. Changed snapshots trigger
fresh projections. The tail check assumes append-only history outside the
sample. Step retains fresh integrity and recovery reads.

## Verification

- Against d0250072, 3,500 generated histories matched all 14,000 results for
  visibility, reconciliation, default and restricted selection. The public
  regression tests cover mixed IDs, whitespace, historical aliases, restored
  text and cache invalidation. A 61-turn query over 1,500 siblings performed
  exactly 61 hashes on both a hit and a miss, and one on a root miss.
- With 180 shared turns and 1,500 leaves, three hover requests took 81.4,
  79.2 and 79.6 ms before and 14.6, 1.5 and 1.5 ms afterward. STATE preview
  took 449 ms before and 187 ms afterward. These are local single runs.
  Ordinary preview preserved the session and journal. Two successive shell
  steps preserved the submitted bytes and journal prefixes, first branching
  from the shared turn and then continuing from the edited turn.
- Live `toas lsp` on two historical successors returned separate IDs for
  identical text. Editing and restoring the final turn recovered its hover.
  Appends, replacement, truncation and a partial JSON tail refreshed or
  suppressed IDs as appropriate. A fresh successor step used its recorded
  parent. Full `./scripts/check.sh` with eight workers passed at 100% coverage.

## Release Note

Branched transcripts now use content-addressed prefix alignment for ordinary
and STATE steps and editor inspection. Hover and inlay hints reuse the hot
journal index and recover IDs when matching text is restored.
