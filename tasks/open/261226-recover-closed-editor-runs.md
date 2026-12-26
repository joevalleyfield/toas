Filed as: 261226-recover-closed-editor-runs
FKA:
AKA: reopen completed background steps
Legacy index:

keywords: runtime, implementation, active, correctness, transcript, vim, lsp, recovery

Parent: `260626-transcript-parallelism-design-pressures`

# Recover completed steps after editor closure

## Intent

At 810d16e9, start a background step in A with `$ echo a >> effects`,
close the document during the run, finish a step in B, then reopen A.
The board reports ready while the disk transcript can still execute A
again. A run audit identifies neither the surface nor its completed text.

Recover the submitted step and its exact outcome explicitly from Vim,
LSP and a fresh process. Keep divergent edits safe and offer inspection.
Verify both editor workflows and the next action on A after B, with one
effect per command, preserved history, no implicit writes, and ordinary
step authority intact. Cover active runs, saved markers, already adopted
results, cancellation and older journals.
