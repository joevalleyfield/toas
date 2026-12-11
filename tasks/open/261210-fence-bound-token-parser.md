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

## Progress and Evidence

### Refactor slice (curated commit 2): table-driven lane specs

Behavior-preserving; the new bound tokens (`max_lines`, `max_bytes`,
`max_line_length`), warnings, diagnostics, and structured-fence header
rejection are **not** in this slice and remain open.

- `executable_fence_lanes.py`: the per-lane info-token loops (bash, python,
  powershell, interpreter, and the composite write+exec path) are one
  `_collect_args` driven by `_Lane` specs (`_LANES`, `_INTERPRETER_LANE`)
  with standalone and composite token→arg maps; one `_build_exec_call` handles
  stdin and I/O channels; one `extract_fence_plans(content, lane)` replaces
  the six `extract_*_plans` loops. The four `parse_*_exec_fence` wrappers are
  replaced by `parse_script_exec_fence(fence, content, *, lane=None)`; tests
  and `intent_arbitration_edges.py` were renamed mechanically.
- Normalized inconsistencies: none observable. (Interpreter lanes now take the
  last of repeated `runtime=` tokens instead of the first, but activation
  already rejects repeated attributes, so this is unreachable.) Added
  `test_write_fence_lenient_flags_skip_invalid_values` to pin the lenient
  write-flag quirk through the shared parser.
- Preserved quirks (pinned by existing tests): bash uses `shlex` for
  `runtime`, others split; standalone lanes reject bad values, composite
  write+exec skips bad non-runtime values but still rejects a bad `runtime`.
- Remaining for this task: shared bound vocabulary, bad-bound warning,
  bad-instruction diagnostic, structured-fence header rejection.
