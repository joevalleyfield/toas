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
