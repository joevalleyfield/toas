Filed as: 261221-state-request-reference-fidelity
FKA:
AKA: state reference indexing; state request projection debt
Legacy index:

keywords: projection, implementation, active, correctness, state-step, decomposition
Parent: `260614-architecture-follow-through-coordination`

# State request reference fidelity

## Intent

An operator can edit a state transcript containing a complete inert block and
request its referenced contents. Ordinary state packets and explicit sequence
inference should resolve the same authored block, including its header, ahead
of the older durable copy. Sequence inference must use the selected state
lineage when resolving durable reference contents, so a copied and edited
block on a sibling branch cannot replace the selected branch’s evidence. Projection must preserve transcript and journal
bytes. Reduce the maintenance cost of the repeated reference preparation and
resolution paths that currently allow their behavior to diverge.

## Acceptance

- Verify ordinary and sequence projections with an authored replacement for a
  previously durable block, including whole-block and range references.
- Consolidate state request and report reference preparation; preserve existing
  fallback, spill and recursion behavior; scope sequence references to the
  selected state lineage.
- Verify the actual operator preview, run the full check and lock in reduced
  design metrics.

## Result

Verified ordinary projection previously combined an authored replacement body
with the durable header/full block, thereby sending stale whole references and
incorrect language metadata for ranges. Both request paths and reports now
prepare one shared reference catalog, indexing body and full block together
in one scan; whole/ranged workspace and scratch source loading share one path.
The existing unresolved range behavior and spill policy remain intact.

Verified a second reachable defect with actual CLI commands. A state pending
`read_file` obtained `Old first` / `Old second`. A sibling copied its stable
block ID into a manually edited `python` fence, then performed a read after
the file changed. Returning to the original state, adopting its condensed
result and invoking `/infer-from 1` formerly projected `Sibling edited first`
under the original result heading. Sequence inference now scopes its durable
reference index to the reconciled state lineage. The same CLI request contains
`Old first` / `Old second` again. Both branches' stored records remain intact.

Ordinary CLI preview of an authored same-ID edit showed `New first` / `New
second` and a `python` range containing only line 2; `/infer-from 1` projected
the new whole block from a standalone reference. Before/after SHA-1 hashes
matched for the transcript and journal in all preview trials. Public packet
regressions and CLI branch regression passed. Debt dropped from 371.36 to
368.95, with state-step debt 30.51 to 28.10; ratchet updated.
The final loopback-enabled full `scripts/check.sh` passed 5,524 tests
(9 skipped), 100% coverage of 36,065 statements, 17 acceptance scenarios,
timing, Ruff, mypy (227 source files), workboard invariants and metric gate.

## Release Note

State request references now preserve edited block content and header together,
and `/infer-from` resolves durable blocks from the selected state lineage so
sibling edits cannot substitute another branch’s evidence.
