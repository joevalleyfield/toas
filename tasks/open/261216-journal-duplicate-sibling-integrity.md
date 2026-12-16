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
