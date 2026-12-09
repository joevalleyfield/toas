Filed as: 261208-raise-default-spill-thresholds
FKA:
AKA: spill.threshold_lines default; bump default spill thresholds
Legacy index:

keywords: historical, ux, spill, config

Related: `261208-disable-default-line-width-truncation`; `261111-spill-threshold-tuning`

# Raise default spill line and preview thresholds

Increase default `spill.threshold_lines` (and related preview defaults in `SpillPolicy`) so small 50–80 line outputs (like environment probes) are not spilled to `.toas/scratch/` just to omit ~20 lines.

## Context

Observed in `.toas/session-261208-1851-create-a-scratch-workspace.md`: a 50-line, 3 KB `python_script` probe crossed `threshold_lines = 40`, spilling 20 lines and forcing an extra `read_file` turn.

## Scope

1. Raise `SpillPolicy.threshold_lines` (e.g. from `40` to `80` or `100`) and review `preview_lines` / `threshold_bytes` / `max_preview_bytes` defaults in `src/toas/config.py`.
2. Update any tests/docs asserting the previous default `40`.

## Acceptance

- Small ~50-line outputs stay inline without spilling.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.

## Implementation and verification

The workspace policy now allows 80 lines within its 4,000-byte limit. A spill
can preview up to 40 output lines. The default shell-stream layout uses 10
head lines and 30 tail lines. The 4,000-byte preview cap, named profiles,
explicit overrides, and the compound shell scaling rule still apply.

To reproduce, put this in a disposable workspace's `.toas/session.md` and run
`TOAS_RPC_MODE=off toas step` with the default spill configuration.

````markdown
## TOAS:USER

Probe output

## TOAS:ASSISTANT

```python exec
for i in range(50):
    print(f'{i:03d} ' + 'p' * 54)
```
````

On baseline `6e10cdd1`, the projected RESULT omitted the middle of the 50-line,
2,949-byte output and created a spill file. On the candidate, the RESULT
contains all 50 lines and creates no spill file. Fresh CLI processes also kept
80 short lines inline and spilled 81 short lines, 24 lines totaling 4,439
bytes, and the same 50-line probe with `spill.threshold_lines = 40` in the
workspace config. Each run preserved the authored transcript, paired its tool
facts with the assistant turn, and recorded the actual spill decision. The
spill artifacts matched the durable result payload exactly. A fresh step with
a `read_file` call restored the omitted middle line of the 81-line artifact
and preserved the original journal bytes as a prefix.

The full `./scripts/check.sh` gate passed on the candidate based on
`f0ff0fdd`: 4,506 unit tests passed, nine skipped, 100.00% statement
coverage, 17 acceptance scenarios, Ruff, and mypy. The test suite
also exercises the default Python result at both budgets and compound
shell scaling and explicit overrides.
