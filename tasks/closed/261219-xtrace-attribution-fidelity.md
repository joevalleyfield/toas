Filed as: 261219-xtrace-attribution-fidelity
FKA:
AKA: xtrace inline env prefix; xtrace live stream markers
Legacy index:

keywords: projection, implementation, historical, correctness, shell, stream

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

## Completion evidence

The combined stream is retained unchanged in `tool_result`. Live progress maps
trace prefixes to `$ `, indents nested traces, and preserves ordinary output,
including text containing marker lookalikes and an unterminated partial prefix.
Projection retains consecutive preceding assignment traces as explicit context,
including beside recognized file readers. The CLI regression tests inline and
standalone assignments, nested substitutions, stderr, and history reprojection.
Verified actual CLI `step` and fresh-process `transcript` in a temporary workspace:
`$ cat code.py` streamed before completion, `warning` was retained, both
assignment context lines appeared before the `kind=file` Python block, and the
raw journal still held the marker sequence. Headless Vim on that readback
identified the nested body as `pythonStatement` and the shell continuation
as `toasSectionOutput`. Full `scripts/check.sh` passed (5392 tests, 100%
coverage, 17 acceptance tests, Ruff, mypy, workboard and metrics).

## Release Note

Shell xtrace output now retains preceding assignment context for auditing and
shows readable live command progress. Vim highlights nested attributed Python,
YAML and TOML file fences inside sectioned output.
