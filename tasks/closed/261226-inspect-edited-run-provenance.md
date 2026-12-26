# Inspect a completed LSP answer after editing its prompt

Filed as: 261226-inspect-edited-run-provenance
FKA:
AKA: mid-run prompt edits; LSP hover and inlay hints
Legacy index:
Parent: `260626-transcript-parallelism-design-pressures`
keywords: surface, implementation, historical, correctness, provenance, transcript

## Intent

Keep the edited prompt and inspect the recorded answer to the earlier
submission. In a real stdio LSP step, replace the submitted user text above
RUN while a delayed model returns an answer. The answer arrives, but both
hint and hover disappear until the submitted text is restored.

## Acceptance

- Inspect the answer live and after reopening. Identify a unique same-surface
  recorded candidate explicitly, separate from ordinary prefix alignment.
- Preserve pending and aligned inspection, reasoning retention and clean
  headings. Withhold attribution for edited or ambiguous answers, including
  repeats on one surface. Distinguish identical answers on different surfaces.
- Exercise stepHere with an old tail and ordinary continuation from the edited
  transcript. Inspection leaves history untouched and stepping appends only.
- Verify through stdio and automated tests. Document scope and limitations.

## Verification

A delayed stdio model returned the same answer on A and B with different
reasoning. After editing A above RUN, only its assistant turn showed
`candidate · earlier submission`. Hover identified A's recorded response
and recovery command live and after reopening. Restoring A's prompt
restored both ordinary hints. Editing the answer removed the candidate.
Two runs with the same answer on one path, or a duplicate in the buffer,
gave only recovery commands. Each listed run exported its exact transcript.

The LSP inspection regression in `tests/test_run_recovery.py` also covers
CRLF, copied answers, old tails, multiple calls and unavailable lineage.
The hot snapshot indexes exact appended blocks by surface and parses the
matching submission only. A copied block can still look identical, so
the candidate is explicitly a text match. Runs without a single appended
assistant block or a unique recorded prefix cannot supply attribution.

A stdio stepHere trial preserved the old tail. Inspection left the journal
byte-identical. Ordinary continuation appended a branch with edited A,
the retained answer as assistant_restep, then the next user turn. Neither
the model input nor this branch included B.

## Release Note

LSP hints and hover can identify a possible earlier submission after you
edit a prompt during a run. Ambiguous answers offer exact recovery commands
without guessing the message or reasoning.
