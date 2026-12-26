# Inspect a completed LSP answer after editing its prompt

Filed as: 261226-inspect-edited-run-provenance
FKA:
AKA: mid-run prompt edits; LSP hover and inlay hints
Legacy index:
Parent: `260626-transcript-parallelism-design-pressures`
keywords: surface, implementation, active, correctness, provenance, transcript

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
