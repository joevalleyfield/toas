Filed as: 261226-recover-closed-editor-runs
FKA:
AKA: reopen completed background steps
Legacy index:

keywords: runtime, implementation, historical, correctness, transcript, vim, lsp, recovery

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

## Delivered

A successful async run records the actual submitted surface and its
redacted input plus the exact completed projection. Ordinary step still
uses the submitted transcript. A saved empty RUN region or unchanged input
can be recovered in Vim or LSP. Divergent edits and partially streamed
markers use read-only `toas recover <run_id>` export. Editor lookups use the
hot journal. CLI export also reads sealed segments. See
[capabilities](../../docs/capabilities.md#background-step-recovery).

## Verification

The [shell and unsaved model tests](../../tests/test_run_recovery.py),
[LSP adapter](../../tests/test_lsp_adapter.py) and
[Vim board](../../tests/vim/board_vsplit.vim) cover export, adoption,
version conflicts, repeated recovery, stale stepping and saved markers.

Real stdio `toas lsp` and headless Vim ran A and B on separate paths with
`$ sleep 0.4 && echo a >> effects && echo output-a` and its B counterpart.
Closed A after RUN, finished B and reopened A. The board and direct editor
step deferred on the stale input. Recovery twice produced one A result.
The file and prior journal bytes survived recovery. A new `$ echo next`
followed the A result and the side-effect file contained only `a` and `b`.
A separate Vim run saved the running marker before `:bd!` and preserved a
subsequent divergent edit.

## Release Note

Reopen a transcript and use `:ToasRecover` or **TOAS: Recover completed step**
to restore a background result without rerunning it. Use
`toas recover <run_id>` to inspect or export a run when the text differs.
