Filed as: 261210-fence-bound-token-parser
FKA:
AKA: fence info-string bounds; shared fence token parser
Legacy index:

keywords: runtime, implementation, contract, usability, follow-on, tooling
Parent: `261210-declared-output-bounds-parent`
Depends on: `261210-spill-control-args-on-tools`

# Fence info-string bound tokens through one shared parser

Status: OPEN; follow-on, highest priority slice, not started

`src/toas/runtime/executable_fence_lanes.py` parses `timeout_s` and other
info-string tokens in a separate loop per lane (bash, python, powershell,
interpreter, write). Replace those loops with one shared token parser that
also accepts `max_lines`, `max_bytes`, `max_line_length`, and maps them to the
same tool args used by YAML/JSON. Start with `bash exec`; other lanes follow
through the same parser.

Invalid tokens follow the parent's rule: a bad bound (`max_*`, `timeout_s`)
runs with the default and a visible warning; a bad instruction (`runtime`,
`cwd`, `path`, `persist`, `overwrite`) refuses with a diagnostic.

## Acceptance

- A `bash exec max_lines=200` fence produces a `shell_script` call carrying
  the bound and renders with the effective-limits banner.
- All lanes accept the same tokens through the shared parser; the repeated
  per-lane `timeout_s` loops are gone.
- Proven end to end by running `toas step` and inspecting the rendered result.
