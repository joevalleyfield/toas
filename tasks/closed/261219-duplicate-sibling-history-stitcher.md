Filed as: 261219-duplicate-sibling-history-stitcher
FKA:
AKA: history stitcher; duplicate sibling repair; toas stitch
Legacy index:

Related: `261216-journal-duplicate-sibling-integrity`

keywords: runtime, historical, graph, integrity, repair, cli

# Duplicate-Sibling History Stitcher (`toas stitch`)

## Intent

Provide a first-class, schema-current history stitcher (`toas stitch`) that
repairs `duplicate_sibling` (and exact duplicate replay) journal integrity
failures across both legacy `n#` and modern `m_*` event logs, without dropping
non-message records or detaching valid roots.

## Context

- `261216-journal-duplicate-sibling-integrity` introduced hard refusal on
  `duplicate_sibling` journals at `ensure_message_graph_integrity`, advising
  operators to rotate or repair the duplicate entries before continuing.
- Older one-off salvage helpers (`scripts/canonical_prefix_collapse.py` and
  `src/toas/history_salvage.py`) do not solve general duplicate-sibling repair:
  - `canonical_prefix_collapse.py` is read-only and mints synthetic `c#` IDs.
  - `history_salvage.py` only targets a specific legacy root-divergence shape,
    promotes one duplicate child to `n0`, drops non-message records without
    preserved refs, ignores `metadata.channel`, and only remaps three legacy
    sidecar reference fields.
- Real journals (such as `transcript-tree/.toas/events.jsonl` using legacy `n#`
  IDs) hit `duplicate_sibling` refusals where two identical sibling messages
  under a shared parent have distinct descendant turns that must be preserved
  by reparenting onto the surviving canonical node.

## Design

- **Core stitcher (`src/toas/history_stitch.py`)**:
  - Walks events in append order, normalizing root parents identically to
    `graph_integrity_edges.py` (preserving real `n0` roots when present) and
    isolating channels via `message_channel`.
  - Folds duplicate sibling messages matching `(normalized_canonical_parent, channel, role, content)` onto the first-seen canonical message ID, cascading across descendant levels when children also match.
  - Preserves original message IDs (both `n#` and `m_*`), reparents distinct
    children of collapsed nodes onto the surviving canonical parent, and keeps
    every non-message record intact.
  - Remaps all current TOAS message-ID reference fields on non-message records
    (`related_to`, `source_message_id`, `message_id`, and payload fields
    `message_id`, `node_id`, `from_head_id`, `to_head_id`,
    `candidate_parent_id`, `continuation_parent_id`, `target_head_id`,
    `projection_message_id`, `source_head_id`, `source_message_ids`).
  - Verifies the stitched journal with `ensure_message_graph_integrity` before
    returning or writing.
- **CLI surface (`toas stitch`)**:
  - `toas stitch [events_path] [--output <path> | --in-place] [--no-backup]`
  - Dry-run by default: reports collapsed duplicates, reparented children, and
    remapped non-message records without mutating files.
  - `--in-place`: writes a timestamped backup (unless `--no-backup`), replaces
    the journal atomically with LF line endings, and rebuilds `events.idx` when
    present.
  - Update the `duplicate_sibling` integrity hint to point directly to
    `toas stitch --in-place`.

## Progress

- [x] Opened task and designed stitcher contract.
- [x] Implemented `src/toas/history_stitch.py`, `src/toas/cli_stitch_commands.py`, and `toas stitch` CLI dispatch + usage.
- [x] Updated `duplicate_sibling` integrity hint to point to `toas stitch --in-place`.
- [x] Verified end-to-end against `transcript-tree/.toas/events.jsonl` (collapsed `n504 -> n348` and `n508 -> n352`, reparented `n505` and `n509`, rebuilt `events.idx`, `fsck_logical_history` clean with 0 issues).
- [x] Full `./scripts/check.sh` verification pass (5,398 tests, 100.00% coverage, acceptance tests, `ruff`, `mypy`, workboard invariants, design metrics).

## Release Note

Added `toas stitch` to repair duplicate-sibling journal integrity failures across legacy `n#` and modern `m_*` logs while preserving non-message records, remapping references, and rebuilding `events.idx` on `--in-place` runs.
