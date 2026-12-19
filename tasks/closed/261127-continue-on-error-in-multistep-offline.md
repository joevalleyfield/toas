Filed as: 261127-continue-on-error-in-multistep-offline
FKA:
AKA: continue on error; pass error back to model; no staged retry; model self-correction in the loop
Legacy index:

keywords: runtime, runner, error-handling, retry, model-loop, historical, correctness

Related: `261126-toas-offline-runner` (sibling: block-and-resume across the user boundary vs. Layer-2 error propagation within a running loop); `261010-rolling-tool-failure-memory`

# Continue on error in multi-step / offline runs

One-line intent: in a multi-step or offline TOAS run, a recoverable error
should be passed straight back to the model on the next turn so the model
negotiates its own corrective action, instead of halting the run or staging a
retry for an operator to approve.

Status: CLOSED (2026-12-19); all Layer-2 tool/command recovery cases—including
continued multi-operation, multi-fence, and mixed-candidate plans—are
implemented and verified.

## Scope & Classification Ladder

Promoted from local intake (`tasks/in/`) on 2026-11-27 and scoped to **Layer 2**
of the three-layer classification ladder:

- **Layer 1 — transport-transient:** handled below the turn by `transient`
  retries in `step_generation_runtime.py`.
- **Layer 2 — model-recoverable (this task):** tool/command failures the model
  can see and renegotiate on the next turn. Feed `[ERROR]` results back as
  next-turn input without staging interactive retries. Loop detection and retry
  cutoffs remain explicitly out of scope (owned by `261126-toas-offline-runner`
  / budget caps).
- **Layer 3 — human-block (`261126-toas-offline-runner`):** `authorization` /
  `grant_denial` stop-causes behind operator authority that no model turn can
  clear.

## Landed Slices

1. **Single-command & stopped-plan feedback (`bd908e1d` + Qwen3.8-27B verification):**
   Completed assistant shell commands exiting nonzero adopt their prefix
   results and error verbatim into the working transcript and continue to the
   next model turn under `runtime.command_error_recovery` (`"offline"` default,
   `"enabled"`, `"disabled"`). Verified in real `toas step 8 --offline` runs
   with Qwen3.8-27B-Q8_0 (no prefix replay).
2. **Structured step error classification & fenced `shell_script` recovery:**
   Replaced the brittle `[ERROR]`/`error:` substring scan with structured
   `StepError` (`kind`, `recoverable`, `error_class`) propagated into
   `StepOutcome.error` and `step_bounded`; extended Layer-2 feedback to
   `shell_script` (`bash exec` / `# toas: exec` body-marker fences) and stopped
   multi-fence plans. `GenerationRunner.execute_with_retry` surfaces
   `TerminalGenerationFailure` (`error_class="transient"|"permanent"`) as
   `StepError(kind="generation_error", recoverable=False)` in offline mode.
3. **Broad Layer-2 tool-error recovery (`189f9c7e`):**
   Expanded `feeds_back_tool_errors()` (`step_options.py`) to skip `/heal` and
   `"Retry failed operation"` staging and feed back all non-authorization
   assistant tool failures (`read_file`, `replace_block`, partial `apply_patch`,
   `write_file`, `search`, `find`, `python_script`, `powershell_script`,
   `interpreter_script`, shell launch failures, unknown tools, validation errors,
   malformed YAML near-misses, and `unsupported_exec`). Kept
   `ExecutableGrantDenied` as `failure_kind="authorization"` even when
   `pause_on_grant_denial=False`, preserved `continue_on_error` in `ActionPlan`,
   and fixed multiline `[ERROR]` fence rendering.
4. **Continued multi-operation, multi-fence, & mixed-candidate plans (2026-12-19):**
   - **Recovery classification (`step_result_runtime.py`, `step_runtime.py`):**
     `classify_step_error` and `can_feed_back_command_error` now scan all
     result nodes in the step rather than requiring `results[:-1]` to all be
     `ok=True` and `results[-1]` to be the sole failure. `mark_or_select_plan_failure`
     marks all non-authorization assistant failures in `results` with
     `_completed_command_failure=True` when `feeds_back_tool_errors()` is active.
     Continued YAML plans (`continue_on_error: true` per-call or plan-wide via
     `normalize_tool_plan` on `pending_tools` mappings in `graph.py`),
     multi-fence plans (`bash exec continue_on_error=true`, `python exec`,
     `json exec`), and mixed `unsupported_exec` + valid-candidate turns collect
     all results in textual order and feed them to the next model turn without
     replaying turn-1 side effects or staging interactive retries.
   - **Multi-candidate stop & Layer-3 boundaries:**
     `classify_plan_frontier_failures` and `classify_step_error` give `grant_denial`
     and `failure_kind="authorization"` strict priority over earlier
     recoverable failures inside continued plans or multi-fence turns so
     Layer-3 always halts/blocks (`recoverable=False`). `should_stop_following_candidates`
     stops subsequent candidate blocks whenever any failed operation lacked
     `continue_on_error`, while interactive (`offline=False`) and
     `command_error_recovery="disabled"` paths preserve `"Retry failed operation"`
     staging with `plan[len(results):]` remainders (never replaying already-executed
     suffix operations).

## Decisions

- 2026-11-27 (intake/promoted): scoped to Layer 2 of the classification ladder;
  loop detection / retry cutoff deferred to `261126-toas-offline-runner`.
- 2026-12-18 (operator-confirmed): under `runtime.command_error_recovery` in
  offline/bounded runs, all model-recoverable assistant tool failures feed back
  straight to the model without interactive retry staging; interactive single-step
  retry staging and Layer-3 authorization/grant boundaries remain intact.
- 2026-12-19 (cycle): close out the remaining continued-plan / multi-failure /
  mixed-candidate Layer-2 gap; keep `permanent` model generation/transport
  failures (`kind="generation_error"`) and any future dedicated plan-resume
  affordances separate until a concrete failure motivates a fresh task.

## Verification & Disposition Assessment

- **Tests & gates:** Full `./scripts/check.sh` passed (100.00% statement
  coverage, acceptance scenarios, `ruff`, `mypy`, workboard invariants, and
  `scripts/check_metrics.py`), including public-seam coverage in
  `tests/test_operator_api.py`, `tests/test_offline_runner.py`, and
  `tests/test_graph.py`.
- **Fresh-process CLI artifact inspection:** Verified `toas step 4 --offline`
  (plan-wide `continue_on_error: true` with prefix side-effect -> two failures
  -> suffix side-effect) and `toas offline run --max-turns 4` (mixed
  `unsupported_exec` + `bash exec continue_on_error=true` + `json exec`)
  against a loopback HTTP responder; confirmed exact textual result ordering,
  concatenated outbound `messages` on turn 2, no replayed side effects, and
  append-only `events.jsonl`.
- **Disposition:** **Ready to close.** All Layer-2 tool/command recovery
  requirements in this task are satisfied. Model generation/transport failures
  already surface structured `StepError(kind="generation_error", error_class=...)`
  and are intentionally left outside Layer-2 model-feedback unless a future
  real-world failure justifies opening a dedicated transport-recovery task.

## Release Note

In bounded and offline runs (`toas step N --offline` and `toas offline run`), model-recoverable tool and command failures—including continued multi-operation plans (`continue_on_error: true`), multi-fence turns, and mixed valid/`unsupported_exec` candidates—now feed all results back to the model in textual order without replaying side effects or staging interactive retries, while preserving Layer-3 authorization and grant halts.

## Sources

- `Journal/inbox.md#2026-11-27` — "TOAS Multi-step or offline should continue
  on error"
- Local intake note (retired on promotion):
  `tasks/in/261127-continue-on-error-in-multistep-offline.md`
