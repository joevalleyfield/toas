Filed as: 261226-board-bounded-step-visibility
FKA:
AKA: toas step N; board lifecycle; bounded CLI visibility
Legacy index:
Parent: `260626-transcript-parallelism-design-pressures`
Related: `261226-board-journal-live-run-visibility`

keywords: runtime, implementation, follow-on, correctness, concurrency, journal

# Show bounded CLI steps on the board

## Intent

An operator supervising another terminal should see the actual transcript
running and know whether it finished or needs attention. The documented
multi-turn CLI coverage in 0253e190 misses the ordinary command.

## Verified on f1589017

In a disposable workspace with a local chat endpoint returning "Done.",
set TOAS_RPC_MODE=off and write to .toas/session.md

```
## TOAS:USER

$ sleep 2; echo tested
```

Run `toas step 2` and from a second terminal run `toas board --local`
during the sleep and after completion. Both show zero rows, although the
shell and model ran. The journal has no run records. An explicit
`--session chosen.md` behaves the same. With a final `/step 2` in the
transcript and plain `toas step`, the board shows running then ready and
the journal contains started and succeeded for one run.

## Acceptance

- Both budget sources give one lifecycle per actual bounded step on the
  resolved surface. Check local and daemon execution, selected and explicit
  paths, terminal outcomes including failure and an exhausted budget.
- A second process can observe the start and the outcome. Preserve stdout,
  authored text, append-only history and the next step's alignment. Preview
  and single stepping add no lifecycle. Async and offline owners retain
  their own run identities without nested records.

## Delivered

- **`src/toas/cli.py`:** Unified `cli._run_step` through `run_operator_step_once` (`cli_session_commands.run_step`) so explicit `toas step N` budgets and `/step N` directives share the same bounded-step lifecycle without bypassing journal run recording, and without adding nested records for `step --async` or `toas offline run`.
- **`src/toas/cli_session_commands.py`:** Cleared materialized `stdin_mode`, `control`, and `on_submitted` before delegating outer bounded runs into `step_bounded` so multi-turn bounded steps do not re-read stdin or re-inject control turns on turn 0.
- **`src/toas/runtime/control_plane_journal.py` & `src/toas/runtime/control_plane.py`:** Mapped `StepOutcome.stop_reason` (`turn_limit`, `blocked`, `interrupted`, `cancelled`, `error`, `generation_error`, `quiescent`) and lifecycle exceptions (`KeyboardInterrupt`, `SystemExit`, `Exception`) accurately to journal run statuses, and normalized `interrupted`, `error`, and `generation_error` in `project_journal_runs` and `build_control_plane_snapshot` under `attention`.
- **`src/toas/daemon/__init__.py` & `src/toas/runtime/request_ops.py`:** Disabled re-entrant RPC (`TOAS_RPC_MODE=off`) inside `daemon.serve_forever` and `request_workdir` under `process_state_lock` so `toas step N` routed through daemon RPC executes locally on the daemon without recursive RPC deadlock.

## Release Note

Bounded CLI steps (`toas step N`, `--offline`, `--session`, `--surface`, selected surfaces, and daemon RPC) now share the same journal run lifecycle as `/step N` directives and map `turn_limit`, `blocked`, `interrupted`, `failed`, and `succeeded` outcomes accurately onto `toas board`.
