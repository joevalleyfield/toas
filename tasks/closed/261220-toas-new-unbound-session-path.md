Filed as: 261220-toas-new-unbound-session-path
FKA:
AKA:
Legacy index:

keywords: surface, implementation, active, usability

# `toas new <slug>` leaves bare `toas step` / `toas offline run` failing on missing `.toas/session.md`

## Observation

Running `toas new offline-demo` creates `.toas/session-YYMMDD-HHMM-offline-demo.md` and prints its path, without binding it as the active surface or setting `session.transcript_path`. Running `toas step` or `toas offline run` next without `--session <path>` fails with:

```text
FileNotFoundError: [Errno 2] No such file or directory: '.toas/session.md'
```

## Expected

Either document/hint `--session <path>` clearly when `toas new` creates a non-default dated transcript, or evaluate whether `toas new` / surface selection should bind or fall back more ergonomically when `.toas/session.md` does not exist.

## Acceptance

Exercise the actual CLI, preserve existing transcript selection and stdout contracts, and pass the full check.

## Resolution (verified 2026-12-20)

`toas new` now provides explicit CLI session-selection guidance on stderr,
while stdout remains the single path for command substitution. Help and the
capability reference explain that creation leaves the default session alone.
In an isolated workspace, captured the new path, authored a `$ echo verified`
turn, and ran `toas step --session <printed path>` in a fresh process. The
result contained `verified`, the journal recorded a message/request/result,
and the authored transcript was unchanged. There was no default session file.
A second dated session ran `toas offline run --max-turns 1 --session <path>`
and returned `offline-verified` with successful `turn_limit`; the previous
journal prefix remained byte-identical.

## Release Note

`toas new` explains how to pass the created dated transcript to `step` or
`offline run`, preserving the path-only stdout and explicit session selection.
