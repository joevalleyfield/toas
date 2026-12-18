Filed as: 261127-continue-on-error-in-multistep-offline
FKA:
AKA: continue on error; pass error back to model; no staged retry; model self-correction in the loop
Legacy index:

keywords: runtime, runner, error-handling, retry, model-loop, inception, active, correctness

Related: `261126-toas-offline-runner` (sibling: that task is block-and-resume across the user boundary; this one is error propagation *within* a running multi-step loop); `261010-rolling-tool-failure-memory`

# Continue on error in multi-step / offline runs

One-line intent: in a multi-step or offline TOAS run, a recoverable error
should be passed straight back to the model on the next turn so the model
negotiates its own corrective action, instead of halting the run or staging a
retry for an operator to approve.

Status: OPEN; evaluate further offline error cases from observed failures.
Promoted from local intake (`tasks/in/`) on 2026-11-27. The bounded
single-command slice landed in `bd908e1d`.

## Single-command slice

Claimed 2026-11-29. Refine the existing bounded loop first. For a single
assistant shell command that runs and exits nonzero, adopt the ordinary
result into the working transcript. With budget remaining, run the next
normal step so the model receives the command and failure and can choose
what to do. A plain assistant response stays quiescent. The offline flag
enables this policy by default, and `runtime.command_error_recovery`
supports explicit enable and disable. Leave permission replies, generation
failures, and mid-plan resumption for separate work.

The CLI comparison used a missing-file `ls` in two scratch sessions.
Both runs printed a result with exit status and stderr and journaled
one tool attempt. Only the offline run called the model endpoint. Its
request contained the original assistant command followed by the adopted
failure. The fixture returned plain prose and the run ended. Tests also
exercise explicit config overrides, the one-step budget, and a failure
at the start of a larger plan. The full `scripts/check.sh` passed with
4,293 tests, 9 skips, 100% statement coverage, plus 17 acceptance scenarios,
Ruff, and mypy.

## Real-model verification

Used local llama.cpp Qwen3.8-27B-Q8_0 in separate scratch sessions.

- A single `cat recovery-target.txt` failed. In the same offline run the
  model listed the directory, read `recovery_target.txt`, and reported
  the exact fixture contents in its final prose. The journal had three
  tool results and three model calls.
- A three-operation plan created the prefix marker, failed at the read,
  and stopped before creating the suffix marker. The offline run
  recorded two results and made zero model calls. After adopting the
  emitted output verbatim, plain counted step sent the prefix success
  and the read error to the model. It listed the directory, read the
  correct file, and authored a fresh plan that created the suffix. The
  prefix modification time and journal both confirmed that it did not
  rerun. Four further model calls ended with the correct fixture
  contents in prose.

The existing result projection carried enough context in these cases.
The next slice can feed back the stopped plan's results without first
adding an operation-indexed resume affordance.

## Stopped-plan feedback

Offline bounded stepping now continues after a completed shell command
exits nonzero at the end of the emitted results. Earlier results must
show success, and the failed result must be the last visible consequence.
The next step receives the adopted prefix results and the error when
budget remains. The halted plan leaves its unexecuted operations alone.

Verified in one real `toas step 8 --offline` invocation with local
llama.cpp Qwen3.8-27B-Q8_0. The initial plan created a prefix directory
and failed to read the misspelled path. Before the first model call the
journal contained those two results. Its request contained both the
successful prefix and the exit status and stderr from the failure. Qwen
listed the directory, read the correct file, created the suffix through
a fresh plan, and returned the exact file contents in prose. The
journal showed no second prefix request. Public API tests cover default
plain stepping, disabled recovery, budget exhaustion, and which plan
results enter the next model call. The full `scripts/check.sh` passed
with 4,296 tests, 9 skips, 100% statement coverage, 17 acceptance
scenarios, Ruff, and mypy.

## Structured step error classification

Replaced the substring error scan (`[ERROR]` / `error:` across rendered node
content in `cli_session_commands.py`) with a string-compatible structured
`StepError` signal (`kind`, `recoverable`, `error_class`) propagated into
`StepOutcome.error` and `step_bounded`:

- **Structured classification (`_classify_step_error`)**: only `role="result"`
  nodes can signal step errors. Ordinary assistant prose and successful tool
  results (`payload.ok != False`) containing literal `[ERROR]` or `error:` text
  no longer halt bounded runs.
- **Layer separation**: Layer-3 human blocks (`grant_denial`,
  `failure_kind="authorization"`) and non-recoverable tool/slash errors produce
  `recoverable=False`; Layer-2 completed assistant shell failures produce
  `kind="command_error", recoverable=True` and continue to feed back in
  bounded/offline runs under `runtime.command_error_recovery`.
- **Generation failure seam (`StructuredGenerationFailure`)**:
  `GenerationRunner.execute_with_retry` attaches `error_class`
  (`"transient"` vs `"permanent"`), `attempt`, and `max_attempts` to its
  `TerminalGenerationFailure` (`SystemExit` subclass). In offline mode,
  `step_once` / `step_bounded` surface this as a structured
  `StepError(kind="generation_error", error_class=...)` without collapsing
  Layer-1 transport retries or adding loop-detection/retry-cutoff.

Verified with public-seam tests in `tests/test_bounded_step.py` and
`tests/test_operator_api.py`, targeted 100.00% statement coverage across
`toas.operator_api`, `toas.cli_session_commands`, and
`toas.runtime.step_generation_runtime` (5,100 passed, 9 skipped), `ruff`,
`mypy`, `scripts/check_metrics.py` (0 violations, 7 metrics improved), and an
end-to-end `python -m toas step 1 --offline` scratch run with literal `[ERROR]`
in successful tool output.

## Fenced `shell_script` recovery

Extended Layer-2 completed command failure feedback in
`src/toas/runtime/step_runtime.py` (`_append_plan_recovery_consequence`) to
mark any `_is_completed_shell_result` with nonzero `exit_code` (adding
`shell_script` alongside `exec` and `shell`) with
`_completed_command_failure = True`:

- **Assistant shell fences**: `bash exec` and `# toas: exec` body-marker fences
  exiting nonzero now feed `[ERROR] shell_script: exit=...` back to the model
  under `runtime.command_error_recovery` in `step_bounded`, `toas step N --offline`,
  and `toas offline run`.
- **Stopped multi-fence plans & boundaries**: Stopped multi-candidate fence
  turns carry prior successful results plus the terminal `shell_script` failure
  without running later fences; `command_error_recovery = "disabled"`, budget
  exhaustion (`max_turns=1`), `continue_on_error=true` multi-fence plans,
  Layer-3 authorization denials, and non-shell `tool_error`s remain unchanged.

Verified with public-seam tests in `tests/test_operator_api.py`,
`tests/test_bounded_step.py`, and `tests/test_offline_runner.py`, fresh-process
CLI runs (`toas step 4 --offline` and `toas offline run --max-turns 4`) against
a loopback responder, and full `./scripts/check.sh` (100.00% statement coverage,
`ruff`, `mypy`, workboard invariants, and `scripts/check_metrics.py`).

## Broad Layer-2 tool-error recovery

Expanded Layer-2 model-recoverable failure feedback in offline/bounded runs
under `runtime.command_error_recovery` (`"offline"` default and `"enabled"`)
beyond shell nonzero exits to all model-recoverable assistant tool failures:

- **Recovery scope (`step_options.py`, `operator_api.py`, `cli_session_commands.py`, `step_runtime.py`)**:
  `bounded_turn_feedback` and `resolve_command_error_recovery_state` activate
  `tool_error_feedback_scope` for offline runs and `"enabled"` bounded runs while
  leaving interactive single-step retry staging (`toas step`, `offline=False`)
  unchanged. When active, `_append_plan_recovery_consequence` skips staging
  `"Retry failed operation"` and marks assistant non-authorization failures
  (including `read_file`, `replace_block`, partial `apply_patch`, `write_file`,
  `search`, `find`, `python_script`, `powershell_script`, `interpreter_script`,
  shell launch failures, unknown tools, validation errors, assistant malformed
  YAML near-misses, and unsupported executable fences) for model feedback;
  `_handle_plan_frontier` suppresses `/heal` frontier staging and stops
  subsequent `following_candidates` on uncontinued failures.
- **Boundary & rendering fixes (`execution.py`, `action_plan.py`, `rendering.py`)**:
  `ExecutableGrantDenied` classifies as `failure_kind="authorization"` even when
  `pause_on_grant_denial=False` so policy denials remain Layer-3 halts;
  `ActionPlan.from_normalized_plan` preserves `continue_on_error`; and
  `render_default_error` / `render_default_success` separate header lines from
  fenced blocks with `\n` so multiline `[ERROR]` results no longer mis-open
  fences across subsequent `## TOAS:ASSISTANT` turns in `parse_transcript`.
- **Docs & tests**: Updated `src/toas/assets/help/config.yaml`,
  `src/toas/cli_usage.py`, and `README.md`; replaced `read_file`
  `recoverable=False` assertions in `tests/test_bounded_step.py` and
  `tests/test_operator_api.py`; and added coverage across all tool failure
  classes, multi-op/multi-fence boundaries, config/interactive matrices,
  multiline error round-trips, `run_offline`, and `ExecutableGrantDenied`.

Verified with full `./scripts/check.sh` (100.00% statement coverage, `ruff`,
`mypy`, acceptance tests, workboard invariants, timing ratchet, and
`scripts/check_metrics.py`) plus fresh-process `toas step 4 --offline` and
`toas offline run --max-turns 4` CLI runs against a loopback responder.

## Original Behavior

In the bounded multi-step loop (`operator_api.step_bounded`), an error ends
the whole run: the loop returns `stop_reason="error"` and stops
(`operator_api.py` error branch). Error detection in a step is a brittle
string scan for `[ERROR]` / `error:` in rendered node content
(`cli_session_commands.py:350-355`). At the model-invocation layer, exhausting
`plan.attempts` or hitting a permanent error raises `SystemExit`
(`step_generation_runtime.py:301`), tearing the process down. All three make
sense when an operator is watching and will re-run; none lets the *model* see
the error and try again on its own.

## Desired Reality

When a step produces a recoverable error during a multi-step/offline run, the
error text is projected back into the transcript as the next turn's input, and
the loop continues so the model can self-correct. No run-ending halt, no
user-facing staged retry. Only errors that are genuinely *not* model-
recoverable leave this lane (they belong to the offline-runner task's block /
hard-stop paths).

## Scope Boundary (with the offline-runner task)

The offline-runner elaboration framed a three-layer classification ladder;
this task owns exactly **Layer 2**:

- **Layer 1 — transport-transient:** already handled below the turn by the
  `transient` retry in `step_generation_runtime.py:275` (not this task).
- **Layer 2 — model-recoverable (this task):** a `permanent` generation
  failure or a `tool_result`/step error the model can see and renegotiate on
  the next turn. Feed it back; keep looping.
- **Layer 3 — human-block (offline-runner task):** a stop-cause behind
  operator authority (e.g. a denied grant) that no model turn can clear.

Explicitly deferred by the source: **loop detection and a retry cutoff are
out of scope here.** The model drives recovery; the safety floor (repeated
identical failure, budget/cap exhaustion) is the offline-runner task's
"hard-stop" block predicate, not this task's concern.

## Gap Analysis

- A "recoverable error" predicate: which step/generation failures feed back
  to the model vs. escalate (to Layer 3) or abort.
- The feedback shape: how the error becomes the next turn's model input
  (a transcript node? a projected result? what role/metadata?).
- Replacing the string-scan error detector with a structured signal so the
  loop acts on a fact, not a substring.
- Converting the `SystemExit` give-up into a durable, loop-visible outcome so
  "the model ran out of attempts" is a record the loop can act on, not a dead
  process.
- The loop policy inside `step_bounded`: on a Layer-2 error, re-invoke vs.
  stop — the operational half of the offline-runner / continue-on-error
  contract.

## Known Facts / Assumptions / Unknowns

Facts:
- The source explicitly wants error-fed-back-to-model, not operator-staged
  retry, and explicitly defers loop detection / retry cutoff.
- The three stop points above are real and code-anchored (Original Behavior).

Assumptions:
- This composes with the offline-runner task: self-correctable errors stay in
  this loop; only true blocks reach the human there. The two must not
  double-handle one event (the ladder keeps them disjoint).

Unknowns:
- The exact recoverable predicate, and whether it keys off `error_class`
  (`transient`/`permanent`), tool-vs-generation origin, or a new structured
  error record.
- How many consecutive feed-backs are sane before this hands off to the
  deferred hard-stop (owned elsewhere).

## Investigations

- Trace `step_bounded`'s `error` branch and `cli_session_commands` error
  detection; decide the structured signal that replaces the string scan.
- Decide the feedback node shape against the existing projection/record model
  (`RESULT` projections vs. a durable node) so the model sees the error as
  ordinary next-turn input.

## Evidence

Inception exit criteria (not completion criteria):
- A named recoverable-error predicate distinct from a human block.
- A chosen feedback shape (how the error re-enters as model input).
- A first implementation slice: one error class fed back through
  `step_bounded` with the loop continuing, under test.

## Decisions

- 2026-11-27 (intake): filed as a local intake note; disposition "track,
  promote at PM pass." Loop detection / retry cutoff deferred by the source.
- 2026-11-27 (promoted): moved to `tasks/open/` and grounded against the code
  during the offline-runner elaboration. Scoped to Layer 2 of the shared
  classification ladder; the deferred hard-stop safety floor is the
  offline-runner task's, not this one.
- 2026-12-18 (operator-confirmed): In offline/bounded runs under
  `runtime.command_error_recovery`, **all** model-recoverable tool failures—not
  just shell (`exec`/`shell`/`shell_script`), but also `read_file`,
  `replace_block`, `apply_patch`, `write_file`, `search`, `find`,
  `python_script`, `powershell_script`, `interpreter_script`, unknown tools,
  and argument/validation errors—must skip staging an interactive operator retry
  block and feed the `[ERROR]` result straight back to the model on the next
  turn. Keep interactive single-step retry staging unchanged. Only Layer-3 human
  blocks (`authorization` / `grant_denial`), fatal/corrupt state, and
  turn/budget cutoffs should halt an offline run. (Replace the current
  `recoverable=False` assertion on `read_file` in `tests/test_bounded_step.py`
  as part of this slice.)

## Open Fronts

- Explicitly continued plans with more than one failure need a concrete
  model workflow before expanding feedback eligibility.
- Additional command failure classes and model transport failures are
  separate cases. Use a real failure to decide the next slice.
- A dedicated plan continuation affordance should follow evidence that
  models need it.

## Sources

- `Journal/inbox.md#2026-11-27` — "TOAS Multi-step or offline should continue
  on error"
- Local intake note (retired on promotion):
  `tasks/in/261127-continue-on-error-in-multistep-offline.md`
