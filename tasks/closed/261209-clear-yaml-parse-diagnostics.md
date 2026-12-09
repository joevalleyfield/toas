Filed as: 261209-clear-yaml-parse-diagnostics
FKA:
AKA: clear YAML parse error diagnostics for /state and state turns
Legacy index:

keywords: active, bugfix, state-step, diagnostics, ux

# Surface clear line/snippet diagnostics on YAML parse failures

Format `yaml.YAMLError` failures in `/state` seed generation (`src/toas/runtime/operator_command_transcript.py`) and state-turn parsing (`src/toas/runtime/state_step.py`) into a concise diagnostic string that keeps the actual problem, line/column, and offending line snippet on the first line—similar to the recent `JSONDecodeError` diagnostic fix—so `[run failed]` summaries never collapse to `while scanning for the next token`.

## Observed Failure

In `.toas/session-261208-1851-create-a-scratch-workspace.md`, `/state create a jj scratch workspace` failed with:

`[run failed] while scanning for the next token`

Because PyYAML puts `while scanning for the next token` on line 1 of `str(YAMLError)` and puts `found character '\`' that cannot start any token` + `line N, column M` + the offending line on subsequent lines, single-line run summaries hid the actual cause.

## Scope

1. Add a shared `format_yaml_error(exc, text, *, context=...)` helper that extracts `problem`, `problem_mark` (`line`, `column`), and a bounded snippet of the offending line into a clear single-line diagnostic.
2. Use it in `handle_state_command` (`src/toas/runtime/operator_command_transcript.py`) and `parse_state_turn` (`src/toas/runtime/state_step.py`).
3. Add regression tests for `YAMLError` diagnostics in both `/state` seed parsing and `parse_state_turn`.

## Acceptance

- A `YAMLError` (such as an unquoted leading backtick `` ` ``) surfaces the underlying problem, 1-based line/column, and offending line snippet on the primary error line.
- Targeted tests, `ruff`, and `mypy` pass.

## Resolution

- Added `format_yaml_error` in `src/toas/runtime/yaml_healing.py` to format `yaml.YAMLError` into a single-line diagnostic containing `problem`, `context`, 1-based `line`/`col`, and a bounded snippet of the offending line.
- Wired `handle_state_command` (`src/toas/runtime/operator_command_transcript.py`) and `parse_state_turn` (`src/toas/runtime/state_step.py`) to raise `ValueError(format_yaml_error(...))` on `yaml.YAMLError`.
- Added regression tests in `tests/test_runtime_yaml_healing.py` and `tests/test_state_episode_fluidity.py`.

## Authored STATE CLI follow-up — 2026-12-09

Rechecked at `dc768e94`. An authored `TOAS:STATE/1` turn with
`state:` and the indented value `goal: @broken`, followed by a USER
turn with `Continue.`, made `toas step` exit 1 with a Python traceback.
The concise error appeared at the end, after PyYAML and application
stack frames. The follow-up owns displaying that diagnostic as the
primary CLI error, with a failing exit and no state adoption.

To reproduce, write the following to `.toas/session.md` in a temporary
workspace and run `TOAS_RPC_MODE=off toas step`.

```markdown
## TOAS:STATE/1

state:
  goal: @broken

## TOAS:USER

Continue.
```

- State-turn YAML parsing raises a dedicated `ValueError` subtype. The CLI
  prints only its diagnostic on stderr and exits 1. The diagnostic names
  the invalid `@`, line 2 and column 9 within the YAML body, and the source
  snippet. File, stdin, and stdin request-preview submissions agreed.
- Actual steps against a localhost fixture verified that the authored
  refusal left the existing transcript and journal bytes unchanged and made
  no provider request. Quoting `'@broken'` and stepping in a fresh process
  produced `STATE/2`. The transition recorded the corrected goal and
  preserved the prior journal bytes.
- A synthetic provider reply of `@goal: rejected` to `/state Check rejected
  seed` continued to produce the line 1, column 1 diagnostic in a USER
  RESULT. The rejected source stayed inert, with no state turn or snapshot.
- The CLI regression failed at baseline and passed after the fix. The
  macOS full check passed 4,517 tests with nine skips and 100.00% statement
  coverage, 17 acceptance scenarios, Ruff, and mypy.
