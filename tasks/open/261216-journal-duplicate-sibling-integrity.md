Filed as: 261216-journal-duplicate-sibling-integrity
FKA:
AKA: broken journal refusal; duplicate sibling integrity; journal integrity checks
Legacy index:

Related: `260825-successor-binding-and-continuation-probes`

keywords: runtime, graph, parked, inception, correctness, contract

# Broken-Journal Duplicate-Sibling Integrity Refusal

## Intent

Refuse or flag structurally duplicated journal graphs (such as two distinct
message events with identical `(parent, role, content)` under the same parent)
at the **journal/graph integrity boundary** with an actionable repair/rotation
message, rather than trying to disambiguate a broken journal inside
transcript-prefix alignment.

## Context

- Under healthy single-writer TOAS operation, ordinary alignment matches an
  existing `(parent, role, content)` node rather than minting a duplicate
  sibling. Duplicate siblings only arise from broken/corrupted journals,
  manual edits, or past duplicate-import bugs.
- Commit `a924ad9c` added a temporary stopgap in
  `src/toas/runtime/step_context_runtime.py` (`AmbiguousPrefixLineageError`,
  `_predecessor_path_ancestors`, `_resolve_tied_candidates`) that refuses
  unresolved equal-length prefix ties before effects.
- That path-disambiguation machinery is kept for now only as a stopgap until
  proper journal-integrity checks exist; once graph/journal integrity owns
  broken-journal refusal cleanly, simplify or remove the prefix-tie cleverness
  in `step_context_runtime.py` and surface a clear "rotate / repair journal"
  diagnostic.

## Design Decision

- **Single integrity owner (`src/toas/graph_integrity_edges.py`, re-exported from `src/toas/graph.py`)**:
  - Added `JournalIntegrityError(ValueError)` and `ensure_message_graph_integrity(events, source=...)` alongside `fsck_logical_history`.
  - Duplicate siblings are keyed on `(normalized_parent, channel, role, content)` within a single journal source, matching `message_id_for`'s content-addressed sibling identity.
  - Root parent normalization treats `None`, `""`, and `"n0"` identically when no real message has `id == "n0"`, while preserving legacy 0-indexed `n0 -> n1` chains when a real `"n0"` message event exists.
  - Distinct side channels (`metadata.channel`) remain independent namespaces under `"n0"`.
  - Refusal surfaces an actionable `fatal durable-history corruption: duplicate_sibling: ... rotate to a fresh journal or repair the duplicate entries before continuing` diagnostic naming the parent, role, source, and conflicting message IDs (plus line numbers in `fsck_logical_history`).
- **Enforcement boundaries**:
  - `src/toas/cli_session_commands.py:run_step` validates the loaded journal via `ensure_message_graph_integrity` before any transcript/tool/model effects, and `src/toas/cli.py:main` converts `JournalIntegrityError` into a clean `SystemExit`.
  - `src/toas/projection_selection.py:ensure_events_have_source_local_message_integrity` delegates to `ensure_message_graph_integrity`, unifying `duplicate_message_id`, `duplicate_sibling`, and `missing_parent` refusal across graph/transcript/LLM-input projection surfaces.
  - `fsck_logical_history` reports `duplicate_sibling` as a `fatal` `HistoryIntegrityIssue`.
- **Stopgap removal**:
  - Removed `AmbiguousPrefixLineageError`, `_predecessor_path_ancestors`, and `_resolve_tied_candidates` from `src/toas/runtime/step_context_runtime.py`. Prefix ranking now scores positive matches by `(length, boundary_offset is not None)` so longer content alignment always wins and legitimate equal-length successor continuations under a distinct parent still prefer their registered boundary.
  - Removed the now-redundant `require_unique_prefix` / `ambiguous /done lineage` stopgap from `src/toas/runtime/state_step.py:reconcile_state_lineage`.

## Verification

- End-to-end CLI artifact inspection: ran `uv run toas step` against a temporary `.toas/events.jsonl` containing duplicate root siblings `n1` and `n2` (`role="user"`, identical content); confirmed exit code `1`, empty stdout, and actionable stderr diagnostic (`fatal durable-history corruption: duplicate_sibling: duplicate sibling message under parent 'n0' (role='user') within .toas/events.jsonl: 'n1' and 'n2' have identical content; rotate to a fresh journal or repair the duplicate entries before continuing`) with zero side effects.
- Full verification gate: `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` passes (100% coverage, acceptance tests, `ruff`, `mypy`, workboard invariants, and ratcheted Pylint design metrics).
