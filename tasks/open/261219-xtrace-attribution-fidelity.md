Filed as: 261219-xtrace-attribution-fidelity
FKA:
AKA: xtrace inline env prefix; xtrace live stream markers
Legacy index:

keywords: projection, implementation, active, correctness, shell, stream

Related: `261217-attributed-multi-command-shell-output`; `260813-transcript-highlighting-design`

# Preserve assignment context and readable live xtrace

## Intent

The operator can audit attributed shell output and follow commands as they run.
Two local intake notes dated 2026-12-19 report missing preceding assignment
traces (`xtrace-inline-env-prefix`) and raw live protocol markers
(`xtrace-live-stream-markers`). Baseline f70da703.

Both `/bin/sh -xc 'A=a; echo hi'` and `/bin/sh -xc 'A=a echo hi'`
produce the same two trace lines on the local shell; bash does too. Preserve
observed assignment context without claiming an executable inline prefix was
reconstructed. Format live trace markers for human progress while leaving
captured output and ordinary stream semantics intact.

## Acceptance

Use ordinary `toas step` and durable transcript readback to verify assignment
context, file reader enrichment, and genuine stderr. Check live CLI progress
and split marker chunks. Keep ordinary and nested trace behavior explicit.
