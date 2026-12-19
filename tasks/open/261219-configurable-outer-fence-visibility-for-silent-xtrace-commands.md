Filed as: 261219-configurable-outer-fence-visibility-for-silent-xtrace-commands
FKA:
AKA: configurable outer-fence visibility for silent xtrace commands
Legacy index:

keywords: active, feature, projection, usability, shell, stream

Related: `261219-xtrace-pipeline-attribution`; `261217-attributed-multi-command-shell-output`

# Configurable outer-fence visibility for silent xtrace commands

## Intent

Allow opting into showing zero-output orienting commands (e.g. mkdir, cd) in the outer sections=xtrace output fence via a compact key=value control and config option, without leaking them into inner structured fences.

## Context & Motivation

Follow-on from `261219-xtrace-pipeline-attribution`. Currently `sections=xtrace` drops all zero-output non-pipeline commands (except `cd` cwd tracking and bare `VAR=val` preceding assignment traces). When a multi-command script interleaves silent orienting steps (such as `mkdir there; ls here` or `cd go && cat b.py`) between commands with structured outputs (`kind=file` blocks), hiding those steps loses orienting context in the transcript.

## In Scope

- [ ] Design a concise `key=value` fence attribute and matching config option (two-word semantic shape for "show commands with no output") with a clear default.
- [ ] Render silent orienting commands in the outer `sections=xtrace` fence (close to source/expanded trace order, preserving real operators rather than mislabeling `;` / `&&` as `|`), never inside inner structured-output fences (`kind=file`).
- [ ] Decide filtering rules for shell control-flow noise (e.g. bash `for x in ...` loop headers or `[ ... ]` tests) versus meaningful silent commands.

## Out of Scope

- Changing default `sections=xtrace` behavior without opting in (unless decided explicitly during design).
- Compound file-slice reader enrichment (e.g. promoting `cat file.py | head -20` to `kind=file`).

## Acceptance Criteria

1. Opting in via the fence attribute or config surfaces silent orienting commands in the outer fence without contaminating inner `kind=file` blocks or fabricating pipe operators.
2. Default behavior remains unchanged when not enabled, and durable `toas transcript` reprojection preserves the chosen setting.
