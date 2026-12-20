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

- [x] Design a concise `key=value` fence attribute and matching config option (two-word semantic shape for "show commands with no output") with a clear default.
- [x] Render silent orienting commands in the outer `sections=xtrace` fence (close to source/expanded trace order, preserving real operators rather than mislabeling `;` / `&&` as `|`), never inside inner structured-output fences (`kind=file`).
- [x] Decide filtering rules for shell control-flow noise (e.g. bash `for x in ...` loop headers or `[ ... ]` tests) versus meaningful silent commands.

## Out of Scope

- Changing default `sections=xtrace` behavior without opting in (unless decided explicitly during design).
- Compound file-slice reader enrichment (e.g. promoting `cat file.py | head -20` to `kind=file`).

## Acceptance Criteria

1. Opting in via the fence attribute or config surfaces silent orienting commands in the outer fence without contaminating inner `kind=file` blocks or fabricating pipe operators.
2. Default behavior remains unchanged when not enabled, and durable `toas transcript` reprojection preserves the chosen setting.

## Resolution (2026-12-20)

- **Aligned option & config**: Added boolean `show_silent` (`true`/`false`, default `false`) on `bash exec` fences, `shell_script` tool calls, and `shell.show_silent` in config (`defaults.toml`, `/config`, and `/help config shell`), preserving default behavior when omitted.
- **Validation & boundaries**: Rejected non-bool values, non-`bash`/`shell_script` targets, and explicit `show_silent` when resolved `sections != "xtrace"`, while letting config-default `shell.show_silent = true` stay inactive on non-xtrace runs (`sections=auto`/`off`, `out=` suppression, `python_script`).
- **Outer-fence rendering & filtering**: Updated `src/toas/tools_cluster/output_sections.py` to emit meaningful zero-output commands (`$ <cmd>`) and silent multi-stage pipelines in trace order in the outer `sections=xtrace` fence (preserving silent `cd` cwd tracking, preceding assignment traces, and silent-only scripts, and never placing silent commands inside `kind=file` or `::toas:section` inner blocks), while filtering shell control-flow/test noise (`for`/`select`/`case` headers, `[`/`[[`/`test`/`((...))`, `true`/`false`/`:`, `break`/`continue`/`return`).
- **Durability**: Recorded `show_silent` in `tool_result` via `record_script_output_settings` when active/explicit so `toas transcript` and `render_shell_result` reproject durably independent of live config.

## Release Note

Added opt-in `show_silent=true` (and `shell.show_silent = true` config) for `bash exec` / `shell_script` with `sections=xtrace` so zero-output orienting commands render inline as `$ <command>` in the outer fence—without leaking into inner `kind=file` or `::toas:section` blocks—while filtering shell control-flow noise and preserving durable transcript reprojection.
